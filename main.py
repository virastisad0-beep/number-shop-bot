import asyncio
import logging
import os
import re
import sqlite3
import sys
import time

from aiogram import Bot, Dispatcher, F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import CommandStart, Command, CommandObject
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    Message, CallbackQuery, InlineKeyboardMarkup,
    InlineKeyboardButton, LabeledPrice, PreCheckoutQuery
)
from telethon import TelegramClient, events
from telethon.sessions import StringSession

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

# ---------- НАСТРОЙКИ (переменные окружения на хостинге или .env) ----------
TOKEN = os.getenv("BOT_TOKEN") or os.getenv("TELEGRAM_BOT_TOKEN")
API_ID = int(os.getenv("30348473", "0"))          # с my.telegram.org
API_HASH = os.getenv("1d45de93c6e7450fed19dfb7f98fdcce", "")            # с my.telegram.org
ADMINS = {int(x) for x in (os.getenv("ADMINS") or os.getenv("ADMIN_ID") or "7021717575").split(",") if x.strip()}
SUPPORT = os.getenv("SUPPORT", "gempip")

CODE_WAIT = 120          # сколько секунд ждём код
MAX_CODE_REQUESTS = 10   # лимит нажатий «Получить код» на заказ
RESERVE_MINUTES = 10     # через сколько минут снимаем бронь номера

if not TOKEN:
    raise RuntimeError("Укажи BOT_TOKEN в переменных хостинга")
if not API_ID or not API_HASH:
    raise RuntimeError("Укажи 30348473 и 1d45de93c6e7450fed19dfb7f98fdcce (my.telegram.org) в переменных хостинга")

logging.basicConfig(level=logging.INFO)

bot = Bot(TOKEN)
dp = Dispatcher()
admin_router = Router()
admin_router.message.filter(F.from_user.id.in_(ADMINS))
admin_router.callback_query.filter(F.from_user.id.in_(ADMINS))

db = sqlite3.connect("shop.db")
db.row_factory = sqlite3.Row

CODE_RE = re.compile(r"\b(\d{5,6})\b")
active_code_requests = set()


class Flow(StatesGroup):
    ticket = State()
    reply = State()
    broadcast = State()
    prod = State()
    num_phone = State()
    num_session = State()


# ---------- БАЗА ----------
def init_db():
    db.executescript("""
    CREATE TABLE IF NOT EXISTS products (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL,
        description TEXT DEFAULT '',
        price INTEGER NOT NULL,
        stock INTEGER DEFAULT 0,
        active INTEGER DEFAULT 1
    );
    CREATE TABLE IF NOT EXISTS orders (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        product_id INTEGER NOT NULL,
        product_name TEXT NOT NULL,
        price INTEGER NOT NULL,
        status TEXT DEFAULT 'pending',
        charge_id TEXT,
        created_at TEXT DEFAULT CURRENT_TIMESTAMP
    );
    CREATE TABLE IF NOT EXISTS numbers (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        product_id INTEGER NOT NULL,
        phone TEXT NOT NULL UNIQUE,
        session TEXT NOT NULL,
        status TEXT DEFAULT 'free',
        order_id INTEGER,
        reserved_at REAL
    );
    CREATE TABLE IF NOT EXISTS users (
        id INTEGER PRIMARY KEY,
        username TEXT,
        joined TEXT DEFAULT CURRENT_TIMESTAMP
    );
    CREATE TABLE IF NOT EXISTS tickets (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        text TEXT NOT NULL,
        status TEXT DEFAULT 'open',
        created_at TEXT DEFAULT CURRENT_TIMESTAMP
    );
    """)
    try:
        db.execute("ALTER TABLE orders ADD COLUMN code_requests INTEGER DEFAULT 0")
    except sqlite3.OperationalError:
        pass
    db.commit()


def stock(product_id):
    return db.execute(
        "SELECT COUNT(*) FROM numbers WHERE product_id=? AND status='free'",
        (product_id,)
    ).fetchone()[0]


def take_number(order_id, product_id):
    """Бронирует номер под заказ (или возвращает уже забронированный)."""
    n = db.execute(
        "SELECT * FROM numbers WHERE order_id=? AND status='reserved'",
        (order_id,)
    ).fetchone()
    if n:
        return n
    cur = db.execute(
        """UPDATE numbers SET status='reserved', order_id=?, reserved_at=?
        WHERE id=(SELECT id FROM numbers
                  WHERE product_id=? AND status='free' ORDER BY id LIMIT 1)""",
        (order_id, time.time(), product_id)
    )
    db.commit()
    if not cur.rowcount:
        return None
    return db.execute(
        "SELECT * FROM numbers WHERE order_id=? AND status='reserved'",
        (order_id,)
    ).fetchone()


async def release_loop():
    while True:
        db.execute(
            """UPDATE numbers SET status='free', order_id=NULL, reserved_at=NULL
            WHERE status='reserved' AND reserved_at<?""",
            (time.time() - RESERVE_MINUTES * 60,)
        )
        db.commit()
        await asyncio.sleep(60)


# ---------- ХЕЛПЕРЫ ----------
def keyboard(rows):
    def btn(t, d):
        if d.startswith(("http://", "https://")):
            return InlineKeyboardButton(text=t, url=d)
        return InlineKeyboardButton(text=t, callback_data=d)
    return InlineKeyboardMarkup(
        inline_keyboard=[[btn(t, d) for t, d in row] for row in rows]
    )


def is_admin(user_id):
    return user_id in ADMINS


def menu(user_id):
    rows = [
        [("🛍 Каталог", "catalog")],
        [("📦 Мои заказы", "orders")],
        [("💬 Поддержка", "support")],
    ]
    if is_admin(user_id):
        rows.append([("⚙️ Админ-панель", "admin")])
    return keyboard(rows)


async def show(call: CallbackQuery, text, markup=None):
    """Редактирует сообщение, а если нельзя — отправляет новое."""
    try:
        await call.message.edit_text(text, reply_markup=markup)
    except TelegramBadRequest as e:
        if "not modified" in str(e):
            return
        await call.message.answer(text, reply_markup=markup)


async def notify_admins(text, markup=None):
    for a in ADMINS:
        try:
            await bot.send_message(a, text, reply_markup=markup)
        except Exception:
            logging.exception("NOTIFY ADMIN ERROR")


async def refund_order(order):
    await bot.refund_star_payment(
        user_id=order["user_id"],
        telegram_payment_charge_id=order["charge_id"]
    )
    db.execute("UPDATE orders SET status='refunded' WHERE id=?", (order["id"],))
    if (order["code_requests"] or 0) == 0:
        db.execute(
            """UPDATE numbers SET status='free', order_id=NULL, reserved_at=NULL
            WHERE order_id=?""", (order["id"],)
        )
    else:
        # код уже запрашивали — номер мог быть использован, в продажу не возвращаем
        db.execute("UPDATE numbers SET status='burned' WHERE order_id=?", (order["id"],))
    db.commit()


# ---------- TELETHON: ЧТЕНИЕ КОДА ----------
async def wait_for_code(session):
    """Слушаем служебный чат Telegram (777000) и ловим код входа."""
    client = TelegramClient(StringSession(session), API_ID, API_HASH)
    await client.connect()
    try:
        if not await client.is_user_authorized():
            return "dead"

        loop = asyncio.get_running_loop()
        fut = loop.create_future()

        @client.on(events.NewMessage(from_users=777000))
        async def handler(event):
            m = CODE_RE.search(event.raw_text or "")
            if m and not fut.done():
                fut.set_result(m.group(1))

        # вдруг код уже пришёл до нажатия кнопки
        async for msg in client.iter_messages(777000, limit=1):
            m = CODE_RE.search(msg.raw_text or "")
            if m and time.time() - msg.date.timestamp() < 120 and not fut.done():
                fut.set_result(m.group(1))

        try:
            return await asyncio.wait_for(fut, CODE_WAIT)
        except asyncio.TimeoutError:
            return None
    finally:
        await client.disconnect()


async def finish_order(order_id):
    """Выход нашей сессии из аккаунта + закрытие заказа."""
    num = db.execute(
        "SELECT * FROM numbers WHERE order_id=? AND status='sold'", (order_id,)
    ).fetchone()
    if num:
        try:
            client = TelegramClient(StringSession(num["session"]), API_ID, API_HASH)
            await client.connect()
            try:
                if await client.is_user_authorized():
                    await client.log_out()
            finally:
                await client.disconnect()
        except Exception:
            logging.exception("LOGOUT ERROR")
        db.execute("UPDATE numbers SET status='done', session='' WHERE id=?", (num["id"],))
    db.execute("UPDATE orders SET status='done' WHERE id=?", (order_id,))
    db.commit()


# ---------- ПОКУПАТЕЛЬ ----------
@dp.message(CommandStart())
async def start(message: Message, state: FSMContext):
    await state.clear()
    db.execute(
        "INSERT OR IGNORE INTO users(id, username) VALUES(?,?)",
        (message.from_user.id, message.from_user.username)
    )
    db.commit()
    await message.answer(
        "Добро пожаловать в NUMBER SHOP!",
        reply_markup=menu(message.from_user.id)
    )


@dp.callback_query(F.data == "home")
async def home(call: CallbackQuery, state: FSMContext):
    await state.clear()
    await call.answer()
    await show(call, "Главное меню:", menu(call.from_user.id))


@dp.callback_query(F.data == "catalog")
async def catalog(call: CallbackQuery):
    await call.answer()
    products = db.execute("SELECT * FROM products WHERE active=1").fetchall()

    text, rows = "🛍 Каталог\n\n", []
    for p in products:
        s = stock(p["id"])
        if s > 0:
            text += (
                f"📦 {p['name']}\n{p['description']}\n"
                f"⭐ {p['price']} Stars | В наличии: {s}\n\n"
            )
            rows.append([(f"Купить {p['name']} ⭐{p['price']}", f"buy:{p['id']}")])

    if not rows:
        await show(call, "Сейчас номеров нет. Загляни позже.",
                   keyboard([[("⬅️ Назад", "home")]]))
        return
    rows.append([("⬅️ Назад", "home")])
    await show(call, text, keyboard(rows))


@dp.callback_query(F.data.startswith("buy:"))
async def buy(call: CallbackQuery):
    await call.answer()
    try:
        product_id = int(call.data.split(":")[1])
        p = db.execute(
            "SELECT * FROM products WHERE id=? AND active=1", (product_id,)
        ).fetchone()

        if not p or stock(p["id"]) <= 0:
            await call.message.answer("Номера закончились.")
            return

        cursor = db.execute(
            """INSERT INTO orders (user_id, product_id, product_name, price)
            VALUES (?, ?, ?, ?)""",
            (call.from_user.id, p["id"], p["name"], p["price"])
        )
        order_id = cursor.lastrowid
        db.commit()

        await bot.send_invoice(
            chat_id=call.from_user.id,
            title=p["name"][:32],
            description=(p["description"] or "Цифровой товар")[:255],
            payload=f"order:{order_id}",
            provider_token="",
            currency="XTR",
            prices=[LabeledPrice(label=p["name"][:32], amount=p["price"])]
        )
    except Exception:
        logging.exception("INVOICE ERROR")
        await call.message.answer("Ошибка создания счёта. Обратись в поддержку.")


@dp.pre_checkout_query()
async def pre_checkout(query: PreCheckoutQuery):
    try:
        order_id = int(query.invoice_payload.split(":")[1])
        order = db.execute(
            """SELECT * FROM orders
            WHERE id=? AND user_id=? AND status='pending'""",
            (order_id, query.from_user.id)
        ).fetchone()

        if not order:
            await query.answer(ok=False, error_message="Заказ отменён или не найден.")
            return

        if not take_number(order_id, order["product_id"]):
            await query.answer(ok=False, error_message="Номера закончились.")
            return

        await query.answer(ok=True)
    except Exception:
        logging.exception("PRECHECKOUT ERROR")
        await query.answer(ok=False, error_message="Ошибка проверки заказа.")


@dp.message(F.successful_payment)
async def payment(message: Message):
    pay = message.successful_payment
    order_id = int(pay.invoice_payload.split(":")[1])

    try:
        order = db.execute(
            """SELECT * FROM orders
            WHERE id=? AND user_id=? AND status='pending'""",
            (order_id, message.from_user.id)
        ).fetchone()

        if not order:
            await message.answer("Платёж получен. Заказ требует проверки администратором.")
            await notify_admins(
                f"⚠️ Оплата по заказу #{order_id}, но заказ не в статусе pending.\n"
                f"Покупатель: {message.from_user.id}\n"
                f"charge_id: {pay.telegram_payment_charge_id}"
            )
            return

        db.execute(
            "UPDATE orders SET charge_id=? WHERE id=?",
            (pay.telegram_payment_charge_id, order_id)
        )
        db.commit()

        num = take_number(order_id, order["product_id"])
        if not num:
            # номера закончились между оплатой и выдачей — возвращаем звёзды
            order = db.execute("SELECT * FROM orders WHERE id=?", (order_id,)).fetchone()
            try:
                await refund_order(order)
                await message.answer("Номера закончились, звёзды возвращены.")
            except Exception:
                logging.exception("AUTO REFUND ERROR")
                await message.answer("Номера закончились. Обратись в поддержку за возвратом.")
                await notify_admins(f"⚠️ Заказ #{order_id}: нет номера и не удалось вернуть звёзды.")
            return

        db.execute("UPDATE numbers SET status='sold' WHERE id=?", (num["id"],))
        db.execute("UPDATE orders SET status='paid' WHERE id=?", (order_id,))
        db.commit()

        await message.answer(
            f"✅ Оплата получена! Заказ #{order_id}\n\n"
            f"📱 Твой номер: {num['phone']}\n\n"
            "1. Введи номер в Telegram на своём устройстве и запроси код.\n"
            "2. Нажми «Получить код».\n"
            "3. После входа нажми «Я вошёл» и сразу включи облачный пароль (2FA).",
            reply_markup=keyboard([
                [("📩 Получить код", f"code:{order_id}")],
                [("✅ Я вошёл", f"entered:{order_id}")],
            ])
        )
        await notify_admins(
            f"💰 Новая оплата! Заказ #{order_id}\n"
            f"Товар: {order['product_name']} ({order['price']} ⭐)\n"
            f"Покупатель: {message.from_user.id}"
        )
    except Exception:
        logging.exception("PAYMENT ERROR")
        await message.answer("Платёж получен, администратор проверит заказ.")
        await notify_admins(f"⚠️ Ошибка обработки оплаты по заказу #{order_id}.")


@dp.callback_query(F.data.startswith("code:"))
async def get_code(call: CallbackQuery):
    order_id = int(call.data.split(":")[1])
    order = db.execute(
        "SELECT * FROM orders WHERE id=? AND user_id=? AND status='paid'",
        (order_id, call.from_user.id)
    ).fetchone()

    if not order:
        await call.answer("Заказ не найден или уже завершён.", show_alert=True)
        return
    if (order["code_requests"] or 0) >= MAX_CODE_REQUESTS:
        await call.answer("Лимит запросов кода исчерпан. Напиши в поддержку.", show_alert=True)
        return
    if order_id in active_code_requests:
        await call.answer("Уже жду код…", show_alert=True)
        return

    num = db.execute(
        "SELECT * FROM numbers WHERE order_id=? AND status='sold'", (order_id,)
    ).fetchone()
    if not num:
        await call.answer("Номер не найден. Напиши в поддержку.", show_alert=True)
        return

    await call.answer()
    active_code_requests.add(order_id)
    db.execute(
        "UPDATE orders SET code_requests=COALESCE(code_requests,0)+1 WHERE id=?",
        (order_id,)
    )
    db.commit()

    await call.message.answer(
        f"⏳ Жду код ({CODE_WAIT} сек). Если ещё не запросил его в Telegram — сделай это сейчас."
    )
    try:
        result = await wait_for_code(num["session"])
    except Exception:
        logging.exception("CODE ERROR")
        result = "error"
    finally:
        active_code_requests.discard(order_id)

    again = keyboard([
        [("📩 Получить код ещё раз", f"code:{order_id}")],
        [("✅ Я вошёл", f"entered:{order_id}")],
    ])

    if result in ("dead", "error"):
        await call.message.answer("Не получилось получить код. Напиши в поддержку.")
        await notify_admins(f"⚠️ Заказ #{order_id}: ошибка сессии номера {num['phone']}.")
    elif result is None:
        await call.message.answer(
            "Код не пришёл. Запроси код в Telegram ещё раз и нажми кнопку снова.",
            reply_markup=again
        )
    else:
        await call.message.answer(f"🔑 Код: {result}", reply_markup=again)


@dp.callback_query(F.data.startswith("entered:"))
async def entered(call: CallbackQuery):
    await call.answer()
    order_id = int(call.data.split(":")[1])
    await call.message.answer(
        "Ты точно уже вошёл в аккаунт на своём устройстве?\n"
        "После подтверждения мы отключаем наш доступ, вернуть его нельзя.",
        reply_markup=keyboard([
            [("✅ Да, я вошёл", f"entered_yes:{order_id}")],
            [("↩️ Ещё нет", "orders")],
        ])
    )


@dp.callback_query(F.data.startswith("entered_yes:"))
async def entered_yes(call: CallbackQuery):
    order_id = int(call.data.split(":")[1])
    order = db.execute(
        "SELECT * FROM orders WHERE id=? AND user_id=? AND status='paid'",
        (order_id, call.from_user.id)
    ).fetchone()
    if not order:
        await call.answer("Заказ не найден или уже завершён.", show_alert=True)
        return

    await call.answer()
    await finish_order(order_id)
    await call.message.answer(
        "✅ Готово! Наш доступ к аккаунту отключён.\n\n"
        "Обязательно включи облачный пароль (2FA) и проверь список устройств: "
        "Настройки → Устройства."
    )


@dp.callback_query(F.data.startswith("cancel:"))
async def cancel_order(call: CallbackQuery):
    await call.answer()
    order_id = int(call.data.split(":")[1])
    cur = db.execute(
        """UPDATE orders SET status='cancelled'
        WHERE id=? AND user_id=? AND status='pending'""",
        (order_id, call.from_user.id)
    )
    db.commit()
    if cur.rowcount:
        await call.message.answer(f"❌ Заказ #{order_id} отменён.")
    else:
        await call.message.answer("Этот заказ уже нельзя отменить.")


@dp.callback_query(F.data == "orders")
async def orders(call: CallbackQuery):
    await call.answer()
    rows = db.execute(
        "SELECT * FROM orders WHERE user_id=? ORDER BY id DESC LIMIT 10",
        (call.from_user.id,)
    ).fetchall()

    if not rows:
        await call.message.answer(
            "Заказов пока нет.", reply_markup=keyboard([[("⬅️ В меню", "home")]])
        )
        return

    for o in rows:
        text = (
            f"📦 Заказ #{o['id']}\n"
            f"Товар: {o['product_name']}\n"
            f"Цена: {o['price']} ⭐\n"
            f"Статус: {o['status']}\n"
            f"Дата: {o['created_at']}"
        )
        if o["status"] in ("paid", "done"):
            n = db.execute(
                "SELECT phone FROM numbers WHERE order_id=?", (o["id"],)
            ).fetchone()
            if n:
                text += f"\nНомер: {n['phone']}"

        buttons = []
        if o["status"] == "pending":
            buttons.append([("❌ Отменить заказ", f"cancel:{o['id']}")])
        elif o["status"] == "paid":
            buttons.append([("📩 Получить код", f"code:{o['id']}")])
            buttons.append([("✅ Я вошёл", f"entered:{o['id']}")])
        await call.message.answer(text, reply_markup=keyboard(buttons) if buttons else None)

    await call.message.answer("—", reply_markup=keyboard([[("⬅️ В меню", "home")]]))


# ---------- ПОДДЕРЖКА ----------
@dp.callback_query(F.data == "support")
async def support(call: CallbackQuery):
    await call.answer()
    await show(
        call,
        f"💬 Поддержка\n\nНапиши прямо здесь или в личку @{SUPPORT}.",
        keyboard([
            [("✍️ Написать в бота", "ticket")],
            [(f"👤 @{SUPPORT}", f"https://t.me/{SUPPORT}")],
            [("⬅️ Назад", "home")],
        ])
    )


@dp.callback_query(F.data == "ticket")
async def ticket_start(call: CallbackQuery, state: FSMContext):
    await call.answer()
    await state.set_state(Flow.ticket)
    await call.message.answer(
        "Опиши проблему одним сообщением (укажи номер заказа, если он есть):",
        reply_markup=keyboard([[("❌ Отмена", "home")]])
    )


@dp.message(Flow.ticket)
async def ticket_text(message: Message, state: FSMContext):
    if not message.text:
        await message.answer("Пришли вопрос текстом.")
        return

    cur = db.execute(
        "INSERT INTO tickets(user_id, text) VALUES(?,?)",
        (message.from_user.id, message.text[:2000])
    )
    db.commit()
    tid = cur.lastrowid
    await state.clear()
    await message.answer(
        "✅ Отправлено. Ответ придёт сюда.", reply_markup=menu(message.from_user.id)
    )
    await notify_admins(
        f"🎫 Обращение #{tid}\n"
        f"От: {message.from_user.id} (@{message.from_user.username})\n\n"
        f"{message.text[:2000]}",
        keyboard([[("↩️ Ответить", f"reply:{tid}")]])
    )


# ---------- АДМИН-ПАНЕЛЬ ----------
@admin_router.callback_query(F.data == "admin")
async def admin(call: CallbackQuery, state: FSMContext):
    await state.clear()
    await call.answer()
    await show(call, "⚙️ АДМИН-ПАНЕЛЬ", keyboard([
        [("📊 Статистика", "a_stats")],
        [("📋 Заказы", "a_orders"), ("🎫 Тикеты", "a_tickets")],
        [("📱 Номера", "a_numbers"), ("📦 Товары", "a_products")],
        [("📢 Рассылка", "a_broadcast")],
        [("⬅️ Назад", "home")],
    ]))


BACK_ADMIN = [[("⬅️ Админ-панель", "admin")]]


@admin_router.callback_query(F.data == "a_stats")
async def a_stats(call: CallbackQuery):
    await call.answer()

    def q(sql):
        return db.execute(sql).fetchone()[0] or 0

    users = q("SELECT COUNT(*) FROM users")
    paid = q("SELECT COUNT(*) FROM orders WHERE status IN ('paid','done')")
    revenue = q("SELECT SUM(price) FROM orders WHERE status IN ('paid','done')")
    free = q("SELECT COUNT(*) FROM numbers WHERE status='free'")
    tickets = q("SELECT COUNT(*) FROM tickets WHERE status='open'")
    text = (
        "📊 Статистика\n\n"
        f"Пользователей: {users}\n"
        f"Оплаченных заказов: {paid}\n"
        f"Выручка: {revenue} ⭐\n"
        f"Свободных номеров: {free}\n"
        f"Открытых тикетов: {tickets}"
    )
    await show(call, text, keyboard(BACK_ADMIN))


@admin_router.callback_query(F.data == "a_orders")
async def a_orders(call: CallbackQuery):
    await call.answer()
    rows = db.execute("SELECT * FROM orders ORDER BY id DESC LIMIT 15").fetchall()
    text = "📋 Последние заказы\n\n"
    text += "\n".join(
        f"#{o['id']} · {o['user_id']} · {o['product_name']} · {o['price']}⭐ · {o['status']}"
        for o in rows
    ) or "Заказов пока нет."
    text += "\n\n/refund ID — вернуть звёзды\n/finish ID — завершить заказ"
    await show(call, text, keyboard(BACK_ADMIN))


@admin_router.callback_query(F.data == "a_tickets")
async def a_tickets(call: CallbackQuery):
    await call.answer()
    rows = db.execute(
        "SELECT * FROM tickets WHERE status='open' ORDER BY id DESC LIMIT 10"
    ).fetchall()
    if not rows:
        await show(call, "Открытых тикетов нет.", keyboard(BACK_ADMIN))
        return
    text = "🎫 Открытые тикеты\n\n" + "\n\n".join(
        f"#{t['id']} · {t['user_id']}\n{t['text'][:200]}" for t in rows
    )
    buttons = [[(f"↩️ Ответить #{t['id']}", f"reply:{t['id']}")] for t in rows]
    await show(call, text, keyboard(buttons + BACK_ADMIN))


@admin_router.callback_query(F.data.startswith("reply:"))
async def reply_start(call: CallbackQuery, state: FSMContext):
    await call.answer()
    tid = int(call.data.split(":")[1])
    await state.set_state(Flow.reply)
    await state.update_data(tid=tid)
    await call.message.answer(f"Напиши ответ на обращение #{tid}:")


@admin_router.message(Flow.reply)
async def reply_send(message: Message, state: FSMContext):
    if not message.text:
        await message.answer("Пришли ответ текстом.")
        return
    data = await state.get_data()
    t = db.execute("SELECT * FROM tickets WHERE id=?", (data.get("tid"),)).fetchone()
    await state.clear()
    if not t:
        await message.answer("Тикет не найден.")
        return
    try:
        await bot.send_message(t["user_id"], f"💬 Ответ поддержки:\n\n{message.text}")
    except Exception:
        await message.answer("Не удалось доставить (пользователь мог заблокировать бота).")
        return
    db.execute("UPDATE tickets SET status='answered' WHERE id=?", (t["id"],))
    db.commit()
    await message.answer("✅ Ответ отправлен.", reply_markup=keyboard(BACK_ADMIN))


@admin_router.callback_query(F.data == "a_numbers")
async def a_numbers(call: CallbackQuery):
    await call.answer()
    rows = db.execute(
        """SELECT p.id, p.name,
                  SUM(n.status='free') AS free,
                  SUM(n.status IN ('sold','reserved','done')) AS used,
                  COUNT(n.id) AS total
        FROM products p LEFT JOIN numbers n ON n.product_id=p.id
        GROUP BY p.id"""
    ).fetchall()
    if not rows:
        await show(call, "Сначала добавь товар.", keyboard(BACK_ADMIN))
        return
    text = "📱 Номера\n\n" + "\n".join(
        f"#{r['id']} {r['name']}: свободно {r['free'] or 0}, продано {r['used'] or 0}, всего {r['total']}"
        for r in rows
    )
    text += "\n\n/delnum +66XXXXXXXXX — удалить свободный номер"
    buttons = [[(f"➕ Номер → {r['name']}", f"addnum:{r['id']}")] for r in rows]
    await show(call, text, keyboard(buttons + BACK_ADMIN))


@admin_router.callback_query(F.data.startswith("addnum:"))
async def addnum_start(call: CallbackQuery, state: FSMContext):
    await call.answer()
    await state.set_state(Flow.num_phone)
    await state.update_data(pid=int(call.data.split(":")[1]))
    await call.message.answer("Пришли номер в формате +66812345678 (или /start для отмены):")


@admin_router.message(Flow.num_phone)
async def addnum_phone(message: Message, state: FSMContext):
    phone = (message.text or "").strip().replace(" ", "")
    if not re.fullmatch(r"\+?\d{8,15}", phone):
        await message.answer("Неверный формат. Пример: +66812345678")
        return
    if not phone.startswith("+"):
        phone = "+" + phone
    await state.update_data(phone=phone)
    await state.set_state(Flow.num_session)
    await message.answer(
        "Теперь пришли строку сессии (её выдаёт команда: python main.py session). "
        "Я удалю это сообщение."
    )


@admin_router.message(Flow.num_session)
async def addnum_session(message: Message, state: FSMContext):
    s = (message.text or "").strip()
    try:
        await message.delete()
    except Exception:
        pass

    data = await state.get_data()
    me = None
    try:
        client = TelegramClient(StringSession(s), API_ID, API_HASH)
        await client.connect()
        try:
            if await client.is_user_authorized():
                me = await client.get_me()
        finally:
            await client.disconnect()
    except Exception:
        logging.exception("SESSION CHECK ERROR")

    if not me:
        await message.answer("❌ Сессия не рабочая. Пришли другую или /start для отмены.")
        return

    digits = lambda x: re.sub(r"\D", "", x or "")
    if digits(me.phone) != digits(data["phone"]):
        await message.answer(
            f"❌ Эта сессия от другого номера (+{me.phone}). "
            "Пришли правильную или /start для отмены."
        )
        return

    try:
        db.execute(
            "INSERT INTO numbers(product_id, phone, session) VALUES(?,?,?)",
            (data["pid"], data["phone"], s)
        )
        db.commit()
    except sqlite3.IntegrityError:
        await state.clear()
        await message.answer("Такой номер уже есть в базе.")
        return

    await state.clear()
    await message.answer(
        f"✅ Номер {data['phone']} добавлен.",
        reply_markup=keyboard([[("📱 Номера", "a_numbers")]] + BACK_ADMIN)
    )


@admin_router.message(Command("delnum"))
async def delnum(message: Message, command: CommandObject):
    phone = (command.args or "").strip()
    cur = db.execute("DELETE FROM numbers WHERE phone=? AND status='free'", (phone,))
    db.commit()
    await message.answer("🗑 Удалён." if cur.rowcount else "Не найден (или уже продан).")


@admin_router.callback_query(F.data == "a_products")
async def a_products(call: CallbackQuery):
    await call.answer()
    rows = db.execute("SELECT * FROM products ORDER BY id").fetchall()
    text = "📦 Товары\n\n" + ("\n".join(
        f"#{p['id']} {p['name']} · {p['price']}⭐ · "
        f"{'✅ активен' if p['active'] else '⏸ скрыт'} · в наличии {stock(p['id'])}"
        for p in rows
    ) or "Товаров нет.")
    text += "\n\n/price ID звёзды — изменить цену"
    buttons = [[("➕ Добавить товар", "addprod")]]
    buttons += [
        [(f"{'⏸ Скрыть' if p['active'] else '▶️ Показать'} #{p['id']}", f"toggle:{p['id']}")]
        for p in rows
    ]
    await show(call, text, keyboard(buttons + BACK_ADMIN))


@admin_router.callback_query(F.data.startswith("toggle:"))
async def toggle_product(call: CallbackQuery):
    pid = int(call.data.split(":")[1])
    db.execute("UPDATE products SET active=1-active WHERE id=?", (pid,))
    db.commit()
    await a_products(call)


@admin_router.callback_query(F.data == "addprod")
async def addprod_start(call: CallbackQuery, state: FSMContext):
    await call.answer()
    await state.set_state(Flow.prod)
    await call.message.answer(
        "Пришли одним сообщением:\nНазвание | Описание | Цена в Stars\n\n"
        "Пример:\nТайланд номер | Номер +66 для Telegram | 50"
    )


@admin_router.message(Flow.prod)
async def addprod_save(message: Message, state: FSMContext):
    try:
        parts = [x.strip() for x in (message.text or "").split("|")]
        if len(parts) != 3:
            raise ValueError()
        name, description, price = parts[0], parts[1], int(parts[2])
        if not name or price < 1:
            raise ValueError()
    except ValueError:
        await message.answer("Формат:\nНазвание | Описание | Цена")
        return

    db.execute(
        "INSERT INTO products(name, description, price) VALUES(?,?,?)",
        (name, description, price)
    )
    db.commit()
    await state.clear()
    await message.answer("✅ Товар добавлен.", reply_markup=keyboard(BACK_ADMIN))


@admin_router.message(Command("price"))
async def set_price(message: Message, command: CommandObject):
    try:
        pid, price = map(int, (command.args or "").split()[:2])
        if price < 1:
            raise ValueError()
        cur = db.execute("UPDATE products SET price=? WHERE id=?", (price, pid))
        db.commit()
        await message.answer("✅ Цена обновлена." if cur.rowcount else "Товар не найден.")
    except Exception:
        await message.answer("Формат: /price ID звёзды")


@admin_router.callback_query(F.data == "a_broadcast")
async def bc_start(call: CallbackQuery, state: FSMContext):
    await call.answer()
    await state.set_state(Flow.broadcast)
    await call.message.answer("Пришли текст рассылки (или /start для отмены):")


@admin_router.message(Flow.broadcast)
async def bc_text(message: Message, state: FSMContext):
    if not message.text:
        await message.answer("Пришли текст.")
        return
    await state.update_data(text=message.text)
    n = db.execute("SELECT COUNT(*) FROM users").fetchone()[0]
    await message.answer(
        f"Отправить {n} пользователям?\n\n{message.text}",
        reply_markup=keyboard([[("✅ Отправить", "bc_yes")], [("❌ Отмена", "admin")]])
    )


@admin_router.callback_query(F.data == "bc_yes")
async def bc_send(call: CallbackQuery, state: FSMContext):
    data = await state.get_data()
    text = data.get("text")
    await state.clear()
    if not text:
        await call.answer("Нет текста рассылки.", show_alert=True)
        return

    await call.answer()
    await call.message.answer("📢 Рассылка запущена…")
    ok = fail = 0
    for u in db.execute("SELECT id FROM users").fetchall():
        try:
            await bot.send_message(u["id"], text)
            ok += 1
        except Exception:
            fail += 1
        await asyncio.sleep(0.05)
    await call.message.answer(
        f"Готово. Доставлено: {ok}, не доставлено: {fail}",
        reply_markup=keyboard(BACK_ADMIN)
    )


@admin_router.message(Command("refund"))
async def refund_cmd(message: Message, command: CommandObject):
    try:
        order_id = int((command.args or "").strip())
    except ValueError:
        await message.answer("Формат: /refund ID")
        return
    order = db.execute("SELECT * FROM orders WHERE id=?", (order_id,)).fetchone()
    if not order or order["status"] not in ("paid", "done") or not order["charge_id"]:
        await message.answer("Этот заказ нельзя вернуть.")
        return
    try:
        await refund_order(order)
    except Exception as e:
        logging.exception("REFUND ERROR")
        await message.answer(f"Ошибка возврата: {e}")
        return
    await message.answer(f"✅ Звёзды по заказу #{order_id} возвращены.")
    try:
        await bot.send_message(order["user_id"], f"↩️ Звёзды по заказу #{order_id} возвращены.")
    except Exception:
        pass


@admin_router.message(Command("finish"))
async def finish_cmd(message: Message, command: CommandObject):
    try:
        order_id = int((command.args or "").strip())
    except ValueError:
        await message.answer("Формат: /finish ID")
        return
    order = db.execute(
        "SELECT * FROM orders WHERE id=? AND status='paid'", (order_id,)
    ).fetchone()
    if not order:
        await message.answer("Заказ не найден или уже завершён.")
        return
    await finish_order(order_id)
    await message.answer(f"✅ Заказ #{order_id} завершён, наша сессия отключена.")


dp.include_router(admin_router)


async def main():
    init_db()
    release_task = asyncio.create_task(release_loop())  # noqa: F841
    logging.info("NUMBER SHOP STARTED")
    await dp.start_polling(bot)


async def make_session():
    """python main.py session — создать строку сессии для нового номера."""
    async with TelegramClient(StringSession(), API_ID, API_HASH) as client:
        print("\nСтрока сессии (никому не показывай):\n")
        print(client.session.save())


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "session":
        asyncio.run(make_session())
    else:
        asyncio.run(main())
