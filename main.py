import asyncio
import logging
import math
import os
import secrets
import sqlite3
from datetime import date, datetime, timedelta

from aiogram import Bot, Dispatcher, F, Router
from aiogram.exceptions import (
    TelegramForbiddenError,
    TelegramRetryAfter,
    TelegramBadRequest,
)
from aiogram.filters import CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    Message,
    CallbackQuery,
    InlineKeyboardMarkup,
    InlineKeyboardButton,
    LabeledPrice,
)
from aiogram.utils.keyboard import InlineKeyboardBuilder


# =====================================================
# НАСТРОЙКИ
# =====================================================

BOT_TOKEN = os.getenv("BOT_TOKEN", "")
ADMIN_IDS = {7021717575}

CHANNEL = "@NumberShop_Official"
CHANNEL_LINK = "https://t.me/NumberShop_Official"
SUPPORT_USERNAME = "@gempip"

REVIEWS_CHANNEL = "@NumberShop_otzovi"
REVIEWS_LINK = "https://t.me/NumberShop_otzovi"

DB_NAME = "shop.db"

logging.basicConfig(level=logging.INFO)
router = Router()
TASKS = set()  # фоновые рассылки


# =====================================================
# СОСТОЯНИЯ
# =====================================================

class AdminStates(StatesGroup):
    country_name = State()
    country_flag = State()
    country_price = State()
    country_stock = State()

    edit_price = State()

    delivery_phone = State()
    delivery_text = State()

    support_reply = State()

    promo_code = State()
    promo_discount = State()
    promo_limit = State()

    topup_edit = State()

    balance_user = State()
    balance_amount = State()
    balance_reason = State()

    user_search = State()

    bonus_amount = State()
    broadcast = State()
    broadcast_confirm = State()


class UserStates(StatesGroup):
    support_message = State()
    promo_input = State()
    topup_amount = State()
    review_text = State()


# =====================================================
# БАЗА ДАННЫХ
# =====================================================

def db():
    conn = sqlite3.connect(DB_NAME, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=30000")
    return conn


def query(sql, params=()):
    conn = db()
    try:
        rows = conn.execute(sql, params).fetchall()
        conn.commit()
        return rows
    finally:
        conn.close()


def add_column(conn, table, column, definition):
    columns = [
        row["name"]
        for row in conn.execute(
            f"PRAGMA table_info({table})"
        ).fetchall()
    ]
    if column not in columns:
        conn.execute(
            f"ALTER TABLE {table} ADD COLUMN {column} {definition}"
        )


def init_db():
    conn = db()
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")

    conn.execute("""
        CREATE TABLE IF NOT EXISTS shop_countries (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            flag TEXT DEFAULT '🌍',
            price INTEGER NOT NULL,
            active INTEGER DEFAULT 1,
            stock INTEGER DEFAULT 0
        )
    """)

    conn.execute("""
        CREATE TABLE IF NOT EXISTS shop_orders (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            country_id INTEGER,
            country_name TEXT,
            price INTEGER NOT NULL,
            status TEXT DEFAULT 'pending_payment',
            phone TEXT,
            custom_text TEXT,
            charge_id TEXT,
            created_at TEXT
        )
    """)

    conn.execute("""
        CREATE TABLE IF NOT EXISTS promo_codes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            code TEXT UNIQUE NOT NULL,
            discount INTEGER NOT NULL,
            max_uses INTEGER NOT NULL,
            used INTEGER DEFAULT 0,
            active INTEGER DEFAULT 1
        )
    """)

    conn.execute("""
        CREATE TABLE IF NOT EXISTS promo_uses (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            promo_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            order_id INTEGER NOT NULL,
            UNIQUE(promo_id, user_id)
        )
    """)

    conn.execute("""
        CREATE TABLE IF NOT EXISTS user_discounts (
            user_id INTEGER PRIMARY KEY,
            promo_id INTEGER,
            discount INTEGER DEFAULT 0
        )
    """)

    conn.execute("""
        CREATE TABLE IF NOT EXISTS support_messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            message TEXT NOT NULL,
            created_at TEXT
        )
    """)

    conn.execute("""
        CREATE TABLE IF NOT EXISTS wallets (
            user_id INTEGER PRIMARY KEY,
            balance INTEGER NOT NULL DEFAULT 0
        )
    """)

    conn.execute("""
        CREATE TABLE IF NOT EXISTS wallet_ledger (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            amount INTEGER NOT NULL,
            operation TEXT NOT NULL,
            reason TEXT,
            admin_id INTEGER,
            order_id INTEGER,
            created_at TEXT
        )
    """)

    conn.execute("""
        CREATE TABLE IF NOT EXISTS topup_requests (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            requested_amount INTEGER NOT NULL,
            credited_amount INTEGER NOT NULL,
            method TEXT NOT NULL,
            status TEXT DEFAULT 'pending',
            created_at TEXT,
            processed_at TEXT,
            processed_by INTEGER
        )
    """)

    conn.execute("""
        CREATE TABLE IF NOT EXISTS shop_reviews (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            order_id INTEGER,
            review TEXT NOT NULL,
            created_at TEXT
        )
    """)

    # Миграция users: старая версия базы могла иметь другую структуру.
    # Не удаляем старую таблицу: если в ней нет Telegram user_id,
    # переименовываем её в users_legacy_* и создаём новую корректную.
    users_info = conn.execute("PRAGMA table_info(users)").fetchall()
    users_columns = {row["name"] for row in users_info}

    if users_info and "user_id" not in users_columns:
        legacy_name = "users_legacy_" + datetime.now().strftime("%Y%m%d_%H%M%S")
        conn.execute(f'ALTER TABLE users RENAME TO "{legacy_name}"')
        logging.warning(
            "Старая таблица users не содержит user_id; сохранена как %s",
            legacy_name
        )

    conn.execute("""
        CREATE TABLE IF NOT EXISTS users (
            user_id INTEGER PRIMARY KEY,
            username TEXT,
            full_name TEXT,
            referrer_id INTEGER,
            notify INTEGER NOT NULL DEFAULT 1,
            blocked INTEGER NOT NULL DEFAULT 0
        )
    """)

    # Если таблица users существовала с user_id, но без новых полей,
    # добавляем недостающие поля без удаления существующих записей.
    add_column(conn, "users", "username", "TEXT")
    add_column(conn, "users", "full_name", "TEXT")
    add_column(conn, "users", "referrer_id", "INTEGER")
    add_column(conn, "users", "notify", "INTEGER NOT NULL DEFAULT 1")
    add_column(conn, "users", "blocked", "INTEGER NOT NULL DEFAULT 0")
    add_column(conn, "users", "created_at", "TEXT")

    conn.execute("""
        CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY,
            value TEXT
        )
    """)

    conn.execute("""
        CREATE TABLE IF NOT EXISTS ref_bonuses (
            friend_id INTEGER PRIMARY KEY,
            referrer_id INTEGER NOT NULL,
            order_id INTEGER NOT NULL,
            amount INTEGER NOT NULL,
            type TEXT NOT NULL,
            promo_code TEXT,
            created_at TEXT
        )
    """)

    conn.execute("""
        INSERT OR IGNORE INTO settings VALUES
        ('ref_enabled', '0'), ('ref_amount', '10'), ('ref_type', 'balance')
    """)

    # старые покупатели не считаются новыми рефералами
    conn.execute("""
        INSERT OR IGNORE INTO users (user_id)
        SELECT user_id FROM wallets
        UNION SELECT user_id FROM shop_orders
    """)

    add_column(conn, "shop_orders", "payment_method", "TEXT")
    add_column(conn, "shop_orders", "wallet_refunded", "INTEGER DEFAULT 0")
    add_column(conn, "promo_codes", "owner_id", "INTEGER")

    conn.commit()
    conn.close()


# =====================================================
# ОБЩИЕ ФУНКЦИИ
# =====================================================

def is_admin(user_id):
    return user_id in ADMIN_IDS


def stars(amount):
    return f"{amount} ⭐"


def get_country(country_id):
    conn = db()
    result = conn.execute(
        "SELECT * FROM shop_countries WHERE id = ?",
        (country_id,)
    ).fetchone()
    conn.close()
    return result


def get_order(order_id):
    conn = db()
    result = conn.execute(
        "SELECT * FROM shop_orders WHERE id = ?",
        (order_id,)
    ).fetchone()
    conn.close()
    return result


def get_balance(user_id):
    conn = db()
    conn.execute(
        "INSERT OR IGNORE INTO wallets (user_id, balance) VALUES (?, 0)",
        (user_id,)
    )
    row = conn.execute(
        "SELECT balance FROM wallets WHERE user_id = ?",
        (user_id,)
    ).fetchone()
    conn.commit()
    conn.close()
    return row["balance"] if row else 0


def ledger_add(
    conn,
    user_id,
    amount,
    operation,
    reason="",
    admin_id=None,
    order_id=None
):
    conn.execute("""
        INSERT INTO wallet_ledger
        (user_id, amount, operation, reason, admin_id, order_id, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
    """, (
        user_id,
        amount,
        operation,
        reason,
        admin_id,
        order_id,
        datetime.now().isoformat()
    ))


def main_keyboard(user_id):
    builder = InlineKeyboardBuilder()
    builder.button(text="🛍 Каталог", callback_data="catalog")
    builder.button(text="💰 Мой баланс", callback_data="wallet")
    builder.button(text="📦 Мои заказы", callback_data="my_orders")
    builder.button(text="🎟 Промокод", callback_data="promo")
    builder.button(text="💬 Поддержка", callback_data="support")
    builder.button(text="⭐ Отзывы", callback_data="reviews")
    builder.button(text="👥 Рефералы", callback_data="refs")
    builder.button(text="🏆 Топ-10", callback_data="top")
    builder.button(text="🎄 Адвент-календарь", callback_data="adv")
    builder.button(text="🔔 Уведомления", callback_data="notify_toggle")
    builder.button(text="📢 Наш канал", url=CHANNEL_LINK)

    if is_admin(user_id):
        builder.button(text="⚙️ Админ-панель", callback_data="admin")

    builder.adjust(2, 2, 2, 2, 1, 1, 1, 1)
    return builder.as_markup()


def back_keyboard():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="⬅️ Назад", callback_data="home")]
    ])


ADMIN_PAGES = {
    1: ("📦 Магазин", [
        ("📦 Заказы", "admin_orders"),
        ("🌍 Страны", "admin_countries"),
        ("➕ Добавить страну", "country_add"),
        ("💰 Изменить цену", "price_edit"),
    ]),
    2: ("💳 Финансы", [
        ("💳 Балансы пользователей", "admin_wallets"),
        ("➕ Начислить / списать", "balance_manual"),
        ("📥 Заявки на пополнение", "topup_requests"),
        ("🎟 Промокоды", "admin_promos"),
    ]),
    3: ("👥 Пользователи и маркетинг", [
        ("👥 Пользователи", "users_p_1"),
        ("📊 График", "stats"),
        ("🎁 Реф. бонус", "admin_ref"),
        ("📣 Рассылка", "broadcast"),
    ]),
    4: ("🎄 Адвент-календарь", [
        ("🎁 Подарки", "adv_a_gifts"),
        ("📥 Заявки", "adv_a_claims"),
        ("👥 Участники", "adv_a_users_1"),
        ("⚙️ Настройки", "adv_a_set"),
        ("🔔 Напоминания", "adv_a_remind"),
    ]),
}


def admin_keyboard(page=1):
    page = min(max(page, 1), len(ADMIN_PAGES))
    buttons = [
        InlineKeyboardButton(text=text, callback_data=data)
        for text, data in ADMIN_PAGES[page][1]
    ]
    rows = [buttons[i:i + 2] for i in range(0, len(buttons), 2)]
    rows.append([
        InlineKeyboardButton(
            text="◀",
            callback_data=f"admin_p_{page - 1}" if page > 1 else "noop"),
        InlineKeyboardButton(
            text=f"{page}/{len(ADMIN_PAGES)}", callback_data="noop"),
        InlineKeyboardButton(
            text="▶",
            callback_data=(f"admin_p_{page + 1}"
                           if page < len(ADMIN_PAGES) else "noop")),
    ])
    rows.append([InlineKeyboardButton(text="🏠 В меню", callback_data="home")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


async def check_subscription(bot, user_id):
    try:
        member = await bot.get_chat_member(CHANNEL, user_id)
        return member.status in ("member", "administrator", "creator")
    except Exception:
        return False


async def show_home(message, user_id):
    await message.answer(
        "🏠 Главное меню:",
        reply_markup=main_keyboard(user_id)
    )


# =====================================================
# РЕГИСТРАЦИЯ ПОЛЬЗОВАТЕЛЕЙ И РЕФЕРАЛОВ
# =====================================================

async def track_user(handler, event, data):
    user = event.from_user
    if user and not user.is_bot:
        conn = db()
        cursor = conn.execute(
            "INSERT OR IGNORE INTO users (user_id) VALUES (?)", (user.id,))
        is_new = cursor.rowcount == 1
        if is_new:
            conn.execute(
                "UPDATE users SET created_at = ? WHERE user_id = ?",
                (datetime.now().isoformat(), user.id))
        conn.execute(
            "UPDATE users SET username = ?, full_name = ?, blocked = 0 "
            "WHERE user_id = ?",
            (user.username, user.full_name, user.id))

        # пригласивший записывается только новому пользователю
        parts = (getattr(event, "text", None) or "").split()
        if (is_new and len(parts) == 2 and parts[0] == "/start"
                and parts[1].startswith("ref_")):
            ref = parts[1][4:]
            if ref.isdecimal() and len(ref) < 16 and int(ref) != user.id:
                if conn.execute("SELECT 1 FROM users WHERE user_id = ?",
                                (int(ref),)).fetchone():
                    conn.execute(
                        "UPDATE users SET referrer_id = ? WHERE user_id = ?",
                        (int(ref), user.id))
        conn.commit()
        conn.close()
    return await handler(event, data)


def setting(key):
    return query("SELECT value FROM settings WHERE key = ?", (key,))[0]["value"]


def set_setting(key, value):
    query("UPDATE settings SET value = ? WHERE key = ?", (str(value), key))


@router.callback_query(F.data == "refs")
async def refs_page(callback: CallbackQuery, state: FSMContext):
    await state.clear()
    uid = callback.from_user.id
    me = await callback.bot.me()

    row = query("""
        SELECT u.referrer_id, r.full_name AS ref_name FROM users u
        LEFT JOIN users r ON r.user_id = u.referrer_id
        WHERE u.user_id = ?
    """, (uid,))[0]
    invited = query(
        "SELECT COUNT(*) c FROM users WHERE referrer_id = ?", (uid,))[0]["c"]
    bonuses = query(
        "SELECT * FROM ref_bonuses WHERE referrer_id = ? ORDER BY rowid DESC",
        (uid,))

    inviter = "никто"
    if row["referrer_id"]:
        inviter = row["ref_name"] or f"ID {row['referrer_id']}"

    text = (
        "👥 Реферальная программа\n\n"
        f"Ваша ссылка:\nhttps://t.me/{me.username}?start=ref_{uid}\n\n"
        f"Вас пригласил: {inviter}\n"
        f"Приглашено: {invited}\n"
        f"Получено бонусов: {len(bonuses)} на "
        f"{stars(sum(b['amount'] for b in bonuses))}"
    )
    if setting("ref_enabled") == "1":
        kind = "на баланс" if setting("ref_type") == "balance" else "промокодом"
        text += (f"\n\nЗа первый завершённый заказ друга: "
                 f"{setting('ref_amount')} ⭐ {kind}.")

    codes = [b["promo_code"] for b in bonuses if b["promo_code"]][:5]
    if codes:
        text += "\n\nВаши промокоды:\n" + "\n".join(codes)

    await callback.message.edit_text(text, reply_markup=back_keyboard())


async def reward(bot, order_id):
    if setting("ref_enabled") != "1":
        return

    amount = int(setting("ref_amount"))
    kind = setting("ref_type")
    code = None

    conn = db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        order = conn.execute(
            "SELECT user_id FROM shop_orders "
            "WHERE id = ? AND status = 'completed'", (order_id,)).fetchone()
        if not order:
            conn.rollback()
            return

        friend = order["user_id"]
        user = conn.execute(
            "SELECT referrer_id FROM users WHERE user_id = ?",
            (friend,)).fetchone()
        done = conn.execute(
            "SELECT COUNT(*) FROM shop_orders "
            "WHERE user_id = ? AND status = 'completed'",
            (friend,)).fetchone()[0]
        if not user or not user["referrer_id"] or done != 1:
            conn.rollback()
            return

        referrer = user["referrer_id"]
        if kind == "promo":
            code = "REF" + secrets.token_hex(4).upper()

        cursor = conn.execute(
            "INSERT OR IGNORE INTO ref_bonuses VALUES (?, ?, ?, ?, ?, ?, ?)",
            (friend, referrer, order_id, amount, kind, code,
             datetime.now().isoformat()))
        if cursor.rowcount != 1:
            conn.rollback()
            return

        if kind == "promo":
            conn.execute("""
                INSERT INTO promo_codes (code, discount, max_uses, owner_id)
                VALUES (?, ?, 1, ?)
            """, (code, amount, referrer))
        else:
            conn.execute(
                "INSERT OR IGNORE INTO wallets (user_id, balance) VALUES (?, 0)",
                (referrer,))
            conn.execute(
                "UPDATE wallets SET balance = balance + ? WHERE user_id = ?",
                (amount, referrer))
            ledger_add(conn, referrer, amount, "Реферальный бонус",
                       "Первый заказ друга", order_id=order_id)
        conn.commit()
    except Exception:
        conn.rollback()
        logging.exception("Ошибка реферального бонуса")
        return
    finally:
        conn.close()

    gift = (f"промокод {code} на скидку {stars(amount)}"
            if code else f"{stars(amount)} на баланс")
    await send_safe(referrer, lambda: bot.send_message(
        referrer,
        f"🎁 Ваш друг завершил первый заказ. Вам начислено: {gift}."))


# =====================================================
# АДМИН: РЕФЕРАЛЬНЫЙ БОНУС
# =====================================================

async def show_bonus_settings(message, edit=True):
    on = setting("ref_enabled") == "1"
    is_balance = setting("ref_type") == "balance"
    text = (
        "🎁 Реферальный бонус\n\n"
        f"Статус: {'🟢 включён' if on else '🔴 выключен'}\n"
        f"Сумма: {setting('ref_amount')} ⭐\n"
        f"Тип: {'баланс' if is_balance else 'промокод'}"
    )
    markup = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(
            text="🔴 Выключить" if on else "🟢 Включить",
            callback_data="ref_toggle")],
        [InlineKeyboardButton(text="✏️ Изменить сумму", callback_data="ref_amount")],
        [InlineKeyboardButton(text="🔁 Баланс / промокод", callback_data="ref_type")],
        [InlineKeyboardButton(text="⬅️ Назад", callback_data="admin_p_3")]
    ])
    send = message.edit_text if edit else message.answer
    await send(text, reply_markup=markup)


@router.callback_query(F.data.in_({"admin_ref", "ref_toggle", "ref_type", "ref_amount"}))
async def bonus_settings(callback: CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id):
        return
    await state.clear()
    await callback.answer()

    if callback.data == "ref_amount":
        await state.set_state(AdminStates.bonus_amount)
        await callback.message.answer("Введите сумму бонуса в Stars:")
        return
    if callback.data == "ref_toggle":
        set_setting("ref_enabled", "0" if setting("ref_enabled") == "1" else "1")
    if callback.data == "ref_type":
        set_setting("ref_type",
                    "promo" if setting("ref_type") == "balance" else "balance")

    await show_bonus_settings(callback.message)


@router.message(AdminStates.bonus_amount)
async def bonus_amount(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return
    text = message.text or ""
    if not text.isdecimal() or not 1 <= int(text) <= 100000:
        await message.answer("Введите число от 1 до 100000.")
        return
    set_setting("ref_amount", int(text))
    await state.clear()
    await show_bonus_settings(message, edit=False)


# =====================================================
# РАССЫЛКА И УВЕДОМЛЕНИЯ
# =====================================================

async def send_safe(user_id, send):
    for _ in range(3):
        try:
            await send()
            return True
        except TelegramRetryAfter as e:
            await asyncio.sleep(e.retry_after + 1)
        except TelegramForbiddenError:
            query("UPDATE users SET blocked = 1 WHERE user_id = ?", (user_id,))
            return False
        except Exception:
            logging.exception("Не удалось отправить сообщение %s", user_id)
            return False
    return False


async def mass_send(users, make_send, report=None):
    ok = 0
    for user_id in users:
        ok += await send_safe(user_id, lambda: make_send(user_id))
        await asyncio.sleep(0.05)
    if report:
        await report(f"✅ Рассылка завершена: доставлено {ok} из {len(users)}.")


def in_background(coro):
    task = asyncio.create_task(coro)
    TASKS.add(task)
    task.add_done_callback(TASKS.discard)


def announce(bot, text):
    users = [r["user_id"] for r in query(
        "SELECT user_id FROM users WHERE notify = 1 AND blocked = 0")]
    in_background(mass_send(users, lambda uid: bot.send_message(uid, text)))


@router.callback_query(F.data == "notify_toggle")
async def notify_toggle(callback: CallbackQuery):
    user_id = callback.from_user.id
    query("UPDATE users SET notify = 1 - notify WHERE user_id = ?", (user_id,))
    on = query("SELECT notify FROM users WHERE user_id = ?", (user_id,))[0]["notify"]
    await callback.answer(
        "🔔 Уведомления включены." if on else "🔕 Уведомления выключены.",
        show_alert=True)


@router.callback_query(F.data == "broadcast")
async def broadcast_start(callback: CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id):
        return
    await state.set_state(AdminStates.broadcast)
    await callback.answer()
    await callback.message.answer(
        "📣 Отправьте сообщение для рассылки (текст, фото или видео).",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="❌ Отмена", callback_data="broadcast_cancel")]
        ]))


@router.message(AdminStates.broadcast)
async def broadcast_preview(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return
    await state.update_data(
        chat_id=message.chat.id, message_id=message.message_id)
    await state.set_state(AdminStates.broadcast_confirm)
    await message.copy_to(message.chat.id)
    count = query("SELECT COUNT(*) c FROM users WHERE blocked = 0")[0]["c"]
    await message.answer(
        f"Выше предпросмотр. Получателей: {count}. Отправить?",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="✅ Отправить", callback_data="broadcast_go")],
            [InlineKeyboardButton(text="❌ Отмена", callback_data="broadcast_cancel")]
        ]))


@router.callback_query(F.data == "broadcast_cancel")
async def broadcast_cancel(callback: CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id):
        return
    await state.clear()
    await callback.message.edit_text(
        "Рассылка отменена.", reply_markup=admin_keyboard(3))


@router.callback_query(F.data == "broadcast_go", AdminStates.broadcast_confirm)
async def broadcast_go(callback: CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id):
        return
    data = await state.get_data()
    await state.clear()
    users = [r["user_id"] for r in query(
        "SELECT user_id FROM users WHERE blocked = 0")]
    bot = callback.bot
    await callback.message.edit_text("⏳ Рассылка запущена.")
    in_background(mass_send(
        users,
        lambda uid: bot.copy_message(uid, data["chat_id"], data["message_id"]),
        callback.message.answer))


# =====================================================
# ТОП-10 ПОКУПАТЕЛЕЙ
# =====================================================

@router.callback_query(F.data == "top")
async def top_buyers(callback: CallbackQuery, state: FSMContext):
    await state.clear()
    rows = query("""
        SELECT o.user_id, u.full_name, SUM(o.price) total, COUNT(*) cnt
        FROM shop_orders o LEFT JOIN users u ON u.user_id = o.user_id
        WHERE o.status = 'completed'
        GROUP BY o.user_id
        ORDER BY cnt DESC, total DESC
        LIMIT 10
    """)
    lines = []
    for place, row in enumerate(rows, 1):
        name = row["full_name"]
        name = name[:2] + "***" if name else "ID ***" + str(row["user_id"])[-3:]
        lines.append(
            f"{place}. {name}: {row['cnt']} покупок на {stars(row['total'])}")

    await callback.message.edit_text(
        "🏆 Топ-10 покупателей\n\n" + ("\n".join(lines) or "Пока пусто."),
        reply_markup=back_keyboard())


# =====================================================
# ОТЗЫВЫ
# =====================================================

@router.callback_query(F.data == "reviews")
async def reviews_page(callback: CallbackQuery):
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(
                text="👀 Посмотреть отзывы",
                url=REVIEWS_LINK
            )
        ],
        [
            InlineKeyboardButton(
                text="✍️ Оставить отзыв",
                callback_data="review_start"
            )
        ],
        [
            InlineKeyboardButton(
                text="⬅️ Назад",
                callback_data="home"
            )
        ]
    ])

    await callback.message.edit_text(
        "⭐ Отзывы NumberShop\n\n"
        "Здесь вы можете посмотреть отзывы покупателей "
        "или оставить свой отзыв о нашем магазине.",
        reply_markup=keyboard
    )
    await callback.answer()


async def begin_review(callback: CallbackQuery, state: FSMContext, order_id=None):
    await state.clear()

    await state.update_data(review_order_id=order_id)
    await state.set_state(UserStates.review_text)

    await callback.message.answer(
        "⭐ Напишите свой отзыв о нашем магазине.\n\n"
        "Ваш отзыв будет опубликован в канале отзывов "
        "с вашим именем и username."
    )

    await callback.answer()


@router.callback_query(F.data == "review_start")
async def review_start(callback: CallbackQuery, state: FSMContext):
    await begin_review(callback, state)


@router.callback_query(F.data.regexp(r"^review_order_[0-9]+$"))
async def review_order_start(callback: CallbackQuery, state: FSMContext):
    order_id = int(callback.data.split("_")[2])
    order = get_order(order_id)

    if not order or order["user_id"] != callback.from_user.id:
        await callback.answer(
            "Заказ не найден.",
            show_alert=True
        )
        return

    if order["status"] not in ("delivered", "completed"):
        await callback.answer(
            "Оставить отзыв можно после выдачи номера.",
            show_alert=True
        )
        return

    await begin_review(callback, state, order_id)


@router.message(UserStates.review_text)
async def review_receive(message: Message, state: FSMContext):
    if not message.text or not message.text.strip():
        await message.answer("Напишите отзыв текстом.")
        return

    review_text = message.text.strip()

    if len(review_text) > 1500:
        await message.answer(
            "Отзыв слишком длинный. Максимум 1500 символов."
        )
        return

    data = await state.get_data()
    order_id = data.get("review_order_id")
    user = message.from_user

    username = f"@{user.username}" if user.username else "Не указан"

    review_message = (
        "⭐ НОВЫЙ ОТЗЫВ NUMBER SHOP\n\n"
        f"👤 Покупатель: {user.full_name}\n"
        f"🔗 Username: {username}\n\n"
        f"💬 Отзыв:\n{review_text}"
    )

    try:
        await message.bot.send_message(
            REVIEWS_CHANNEL,
            review_message
        )
    except Exception:
        logging.exception("Не удалось опубликовать отзыв")
        await message.answer(
            "❌ Не удалось отправить отзыв в канал.\n"
            "Попробуйте ещё раз немного позже."
        )
        return

    conn = db()
    conn.execute("""
        INSERT INTO shop_reviews
        (user_id, order_id, review, created_at)
        VALUES (?, ?, ?, ?)
    """, (
        user.id,
        order_id,
        review_text,
        datetime.now().isoformat()
    ))
    conn.commit()
    conn.close()

    await state.clear()

    await message.answer(
        "❤️ Спасибо за ваш отзыв!\n\n"
        "Нам очень приятно, что вы выбрали NumberShop."
    )


# =====================================================
# СТАРТ
# =====================================================

@router.message(CommandStart())
async def start(message: Message, state: FSMContext):
    await state.clear()

    if not await check_subscription(message.bot, message.from_user.id):
        keyboard = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="📢 Подписаться", url=CHANNEL_LINK)],
            [InlineKeyboardButton(text="✅ Проверить подписку", callback_data="check_sub")]
        ])
        await message.answer(
            "Для использования магазина подпишитесь на наш канал:",
            reply_markup=keyboard
        )
        return

    get_balance(message.from_user.id)
    await message.answer(
        "👋 Добро пожаловать в магазин!\n\nВыберите раздел:",
        reply_markup=main_keyboard(message.from_user.id)
    )


@router.callback_query(F.data == "check_sub")
async def check_sub_callback(callback: CallbackQuery):
    if await check_subscription(callback.bot, callback.from_user.id):
        await callback.message.edit_text(
            "✅ Подписка подтверждена!\n\nГлавное меню:",
            reply_markup=main_keyboard(callback.from_user.id)
        )
    else:
        await callback.answer("Вы ещё не подписались на канал.", show_alert=True)


@router.callback_query(F.data == "home")
async def home(callback: CallbackQuery, state: FSMContext):
    await state.clear()

    if not await check_subscription(callback.bot, callback.from_user.id):
        await callback.message.edit_text(
            "Сначала подпишитесь на канал:",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="📢 Подписаться", url=CHANNEL_LINK)],
                [InlineKeyboardButton(text="✅ Проверить", callback_data="check_sub")]
            ])
        )
        return

    await callback.message.edit_text(
        "🏠 Главное меню:",
        reply_markup=main_keyboard(callback.from_user.id)
    )


# =====================================================
# БАЛАНС ПОКУПАТЕЛЯ
# =====================================================

@router.callback_query(F.data == "wallet")
async def wallet_page(callback: CallbackQuery, state: FSMContext):
    await state.clear()
    balance = get_balance(callback.from_user.id)

    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="➕ Пополнить баланс", callback_data="topup_start")],
        [InlineKeyboardButton(text="📜 История операций", callback_data="wallet_history")],
        [InlineKeyboardButton(text="⬅️ Назад", callback_data="home")]
    ])

    await callback.message.edit_text(
        f"💰 Ваш баланс: {stars(balance)}\n\n"
        "Пополнение происходит через администратора.",
        reply_markup=keyboard
    )


@router.callback_query(F.data == "wallet_history")
async def wallet_history(callback: CallbackQuery):
    conn = db()
    rows = conn.execute("""
        SELECT * FROM wallet_ledger
        WHERE user_id = ?
        ORDER BY id DESC
        LIMIT 20
    """, (callback.from_user.id,)).fetchall()
    conn.close()

    if not rows:
        text = "📜 История операций пока пустая."
    else:
        text = "📜 Последние операции:\n\n"
        for row in rows:
            sign = "+" if row["amount"] > 0 else ""
            text += (
                f'#{row["id"]}: {sign}{row["amount"]} ⭐\n'
                f'Тип: {row["operation"]}\n'
                f'Причина: {row["reason"] or "Не указана"}\n'
                f'Дата: {row["created_at"][:16]}\n\n'
            )

    await callback.message.edit_text(
        text,
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="⬅️ Назад", callback_data="wallet")]
        ])
    )


# =====================================================
# ЗАЯВКА НА ПОПОЛНЕНИЕ
# =====================================================

@router.callback_query(F.data == "topup_start")
async def topup_start(callback: CallbackQuery, state: FSMContext):
    await state.clear()

    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🎁 Подарок", callback_data="topup_method_gift")],
        [InlineKeyboardButton(text="⭐ Перевод Stars", callback_data="topup_method_transfer")],
        [InlineKeyboardButton(text="⬅️ Назад", callback_data="wallet")]
    ])

    await callback.message.edit_text(
        "💰 **Пополнение баланса**\n\n"
        "Выберите способ пополнения:",
        reply_markup=keyboard,
        parse_mode="Markdown"
    )
    await callback.answer()


@router.callback_query(F.data.in_({
    "topup_method_gift",
    "topup_method_transfer"
}))
async def topup_method(callback: CallbackQuery, state: FSMContext):
    if callback.data == "topup_method_gift":
        method = "Подарок"
        method_text = "🎁 Подарок"
    else:
        method = "Перевод Stars"
        method_text = "⭐ Перевод Stars"

    await state.clear()
    await state.update_data(topup_method=method)

    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(
            text="💬 Написать администратору",
            url=f"https://t.me/{SUPPORT_USERNAME.lstrip('@')}"
        )],
        [InlineKeyboardButton(
            text="✅ Я отправил",
            callback_data="topup_sent"
        )],
        [InlineKeyboardButton(
            text="⬅️ Назад",
            callback_data="topup_start"
        )]
    ])

    await callback.message.edit_text(
        f"Вы выбрали: {method_text}\n\n"
        f"Для пополнения напишите администратору {SUPPORT_USERNAME} "
        "и отправьте выбранный способ оплаты.\n\n"
        "После отправки вернитесь в бот и нажмите кнопку «Я отправил».\n\n"
        "⚠️ Баланс будет пополнен только после проверки оплаты администратором.",
        reply_markup=keyboard
    )
    await callback.answer()


@router.callback_query(F.data == "topup_sent")
async def topup_sent(callback: CallbackQuery, state: FSMContext):
    data = await state.get_data()
    method = data.get("topup_method")

    if not method:
        await callback.answer(
            "Сначала выберите способ пополнения.",
            show_alert=True
        )
        return

    await state.set_state(UserStates.topup_amount)

    await callback.message.edit_text(
        f"✅ Способ пополнения: {method}\n\n"
        "Введите сумму, которую вы отправили, числом.\n\n"
        "Например: 100"
    )
    await callback.answer()


@router.message(UserStates.topup_amount)
async def topup_amount(message: Message, state: FSMContext):
    if not message.text or not message.text.isdigit():
        await message.answer("Введите сумму только числом.")
        return

    amount = int(message.text)

    if amount < 1 or amount > 100000:
        await message.answer("Введите сумму от 1 до 100000 ⭐.")
        return

    data = await state.get_data()
    method = data.get("topup_method")

    if not method:
        await state.clear()
        await message.answer(
            "Заявка сброшена. Начните пополнение заново.",
            reply_markup=main_keyboard(message.from_user.id)
        )
        return

    await state.update_data(topup_amount=amount)

    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(
            text="📨 Создать заявку",
            callback_data="topup_create"
        )],
        [InlineKeyboardButton(
            text="❌ Отмена",
            callback_data="wallet"
        )]
    ])

    await message.answer(
        "📋 Проверьте данные заявки:\n\n"
        f"Способ: {method}\n"
        f"Сумма: {stars(amount)}\n\n"
        "Если всё правильно, нажмите «Создать заявку».",
        reply_markup=keyboard
    )


@router.callback_query(F.data == "topup_create")
async def topup_create(callback: CallbackQuery, state: FSMContext):
    data = await state.get_data()

    method = data.get("topup_method")
    amount = data.get("topup_amount")

    if not method or not amount:
        await state.clear()
        await callback.answer(
            "Данные заявки не найдены. Начните заново.",
            show_alert=True
        )
        return

    user_id = callback.from_user.id

    conn = db()
    try:
        cursor = conn.execute("""
            INSERT INTO topup_requests
            (
                user_id,
                requested_amount,
                credited_amount,
                method,
                status,
                created_at
            )
            VALUES (?, ?, ?, ?, 'pending', ?)
        """, (
            user_id,
            amount,
            amount,
            method,
            datetime.now().isoformat()
        ))

        request_id = cursor.lastrowid
        conn.commit()

    except Exception:
        conn.rollback()
        logging.exception("Ошибка создания заявки на пополнение")
        await callback.answer(
            "Не удалось создать заявку. Попробуйте позже.",
            show_alert=True
        )
        return

    finally:
        conn.close()

    await state.clear()

    await callback.message.edit_text(
        "✅ Заявка успешно создана!\n\n"
        f"Номер заявки: #{request_id}\n"
        f"Способ: {method}\n"
        f"Сумма: {stars(amount)}\n\n"
        "Администратор проверит оплату и обработает заявку.\n"
        "После подтверждения средства поступят на ваш баланс."
    )

    username = (
        f"@{callback.from_user.username}"
        if callback.from_user.username
        else "Нет username"
    )

    admin_keyboard_markup = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(
            text=f"📥 Открыть заявку #{request_id}",
            callback_data=f"topup_view_{request_id}"
        )]
    ])

    for admin_id in ADMIN_IDS:
        try:
            await callback.bot.send_message(
                admin_id,
                "📥 НОВАЯ ЗАЯВКА НА ПОПОЛНЕНИЕ\n\n"
                f"Заявка: #{request_id}\n"
                f"Пользователь: {callback.from_user.full_name}\n"
                f"Username: {username}\n"
                f"ID: {user_id}\n"
                f"Способ: {method}\n"
                f"Запрошено: {stars(amount)}\n"
                f"Будет зачислено: {stars(amount)}\n"
                "Статус: Ожидает проверки",
                reply_markup=admin_keyboard_markup
            )
        except Exception:
            logging.exception(
                "Не удалось отправить администратору новую заявку"
            )

    await callback.answer("Заявка создана!")


# =====================================================
# ПРИЁМ ЗАЯВОК АДМИНОМ
# =====================================================

@router.callback_query(F.data == "topup_requests")
async def topup_requests(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        return

    conn = db()
    rows = conn.execute("""
        SELECT * FROM topup_requests
        WHERE status = 'pending'
        ORDER BY id DESC
        LIMIT 40
    """).fetchall()
    conn.close()

    if not rows:
        await callback.message.edit_text(
            "📥 Нет ожидающих заявок.",
            reply_markup=admin_keyboard(2)
        )
        return

    builder = InlineKeyboardBuilder()
    for row in rows:
        builder.button(
            text=f'Заявка #{row["id"]} | {row["requested_amount"]} ⭐ | ID {row["user_id"]}',
            callback_data=f'topup_view_{row["id"]}'
        )
    builder.button(text="⬅️ Назад", callback_data="admin_p_2")
    builder.adjust(1)

    await callback.message.edit_text(
        "📥 Заявки на пополнение:",
        reply_markup=builder.as_markup()
    )


@router.callback_query(F.data.regexp(r"^topup_view_[0-9]+$"))
async def topup_view(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        return

    request_id = int(callback.data.split("_")[2])
    conn = db()
    row = conn.execute(
        "SELECT * FROM topup_requests WHERE id = ?",
        (request_id,)
    ).fetchone()
    conn.close()

    if not row:
        await callback.answer("Заявка не найдена.", show_alert=True)
        return

    if row["status"] != "pending":
        await callback.answer("Заявка уже обработана.", show_alert=True)
        return

    try:
        chat = await callback.bot.get_chat(row["user_id"])
        username = f'@{chat.username}' if chat.username else "Нет username"
        full_name = chat.full_name
    except Exception:
        username = "Не удалось получить"
        full_name = "Неизвестно"

    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✏️ Изменить сумму", callback_data=f"topup_edit_{request_id}")],
        [InlineKeyboardButton(text="✅ Принять", callback_data=f"topup_accept_{request_id}")],
        [InlineKeyboardButton(text="❌ Отклонить", callback_data=f"topup_reject_{request_id}")],
        [InlineKeyboardButton(text="⬅️ Назад", callback_data="topup_requests")]
    ])

    await callback.message.edit_text(
        f"📥 Заявка #{request_id}\n\n"
        f"Пользователь: {full_name}\n"
        f"Username: {username}\n"
        f"ID: {row['user_id']}\n"
        f"Запрошено: {stars(row['requested_amount'])}\n"
        f"Будет зачислено: {stars(row['credited_amount'])}\n"
        f"Способ: {row['method']}\n"
        f"Статус: {row['status']}\n\n"
        "Перед принятием проверь поступление вручную.",
        reply_markup=keyboard
    )


@router.callback_query(F.data.regexp(r"^topup_edit_[0-9]+$"))
async def topup_edit_start(callback: CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id):
        return

    request_id = int(callback.data.split("_")[2])
    await state.update_data(topup_edit_id=request_id)
    await state.set_state(AdminStates.topup_edit)
    await callback.message.answer(
        f"Введите новую сумму зачисления для заявки #{request_id}:"
    )


@router.message(AdminStates.topup_edit)
async def topup_edit_finish(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return

    if not message.text or not message.text.isdigit() or int(message.text) < 1:
        await message.answer("Введите положительное число.")
        return

    data = await state.get_data()
    request_id = data["topup_edit_id"]
    new_amount = int(message.text)

    conn = db()
    cursor = conn.execute("""
        UPDATE topup_requests
        SET credited_amount = ?
        WHERE id = ? AND status = 'pending'
    """, (new_amount, request_id))
    conn.commit()
    conn.close()

    await state.clear()

    if cursor.rowcount == 0:
        await message.answer(
            "Заявка не найдена или уже обработана.",
            reply_markup=admin_keyboard(2)
        )
        return

    await message.answer(
        f"✅ Сумма зачисления для заявки #{request_id} изменена на "
        f"{stars(new_amount)}.",
        reply_markup=admin_keyboard(2)
    )


@router.callback_query(F.data.regexp(r"^topup_accept_[0-9]+$"))
async def topup_accept(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        return

    request_id = int(callback.data.split("_")[2])
    conn = db()

    try:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT * FROM topup_requests WHERE id = ?",
            (request_id,)
        ).fetchone()

        if not row or row["status"] != "pending":
            conn.rollback()
            await callback.answer("Заявка уже обработана.", show_alert=True)
            return

        amount = row["credited_amount"]
        user_id = row["user_id"]

        conn.execute("""
            INSERT OR IGNORE INTO wallets (user_id, balance)
            VALUES (?, 0)
        """, (user_id,))

        conn.execute("""
            UPDATE wallets
            SET balance = balance + ?
            WHERE user_id = ?
        """, (amount, user_id))

        ledger_add(
            conn,
            user_id,
            amount,
            "Пополнение",
            f"Заявка #{request_id}: {row['method']}",
            callback.from_user.id
        )

        conn.execute("""
            UPDATE topup_requests
            SET status = 'accepted',
                processed_at = ?,
                processed_by = ?
            WHERE id = ? AND status = 'pending'
        """, (
            datetime.now().isoformat(),
            callback.from_user.id,
            request_id
        ))

        conn.commit()

    except Exception:
        conn.rollback()
        logging.exception("Ошибка подтверждения пополнения")
        await callback.answer("Ошибка обработки заявки.", show_alert=True)
        return
    finally:
        conn.close()

    try:
        await callback.bot.send_message(
            user_id,
            f"✅ Ваше пополнение подтверждено!\n"
            f"Зачислено: {stars(amount)}\n"
            f"Заявка: #{request_id}\n"
            f"Баланс: {stars(get_balance(user_id))}"
        )
    except Exception:
        pass

    await callback.answer("Баланс пополнен.")
    await callback.message.edit_text(
        f"✅ Заявка #{request_id} принята.\n"
        f"Зачислено: {stars(amount)}",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="⬅️ К заявкам", callback_data="topup_requests")]
        ])
    )


@router.callback_query(F.data.regexp(r"^topup_reject_[0-9]+$"))
async def topup_reject(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        return

    request_id = int(callback.data.split("_")[2])
    conn = db()
    row = conn.execute(
        "SELECT * FROM topup_requests WHERE id = ?",
        (request_id,)
    ).fetchone()

    if not row or row["status"] != "pending":
        conn.close()
        await callback.answer("Заявка уже обработана.", show_alert=True)
        return

    conn.execute("""
        UPDATE topup_requests
        SET status = 'rejected',
            processed_at = ?,
            processed_by = ?
        WHERE id = ? AND status = 'pending'
    """, (
        datetime.now().isoformat(),
        callback.from_user.id,
        request_id
    ))
    conn.commit()
    conn.close()

    try:
        await callback.bot.send_message(
            row["user_id"],
            f"❌ Заявка на пополнение #{request_id} отклонена.\n"
            "Если вы считаете, что это ошибка, напишите в поддержку."
        )
    except Exception:
        pass

    await callback.answer("Заявка отклонена.")
    await callback.message.edit_text(
        f"❌ Заявка #{request_id} отклонена.",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="⬅️ К заявкам", callback_data="topup_requests")]
        ])
    )


# =====================================================
# КАТАЛОГ
# =====================================================

@router.callback_query(F.data == "catalog")
async def catalog(callback: CallbackQuery):
    conn = db()
    countries = conn.execute("""
        SELECT * FROM shop_countries
        WHERE active = 1
        ORDER BY id DESC
    """).fetchall()
    conn.close()

    builder = InlineKeyboardBuilder()
    for country in countries:
        builder.button(
            text=f'{country["flag"]} {country["name"]} — {stars(country["price"])} | {country["stock"]} шт.',
            callback_data=f'country_{country["id"]}'
        )
    builder.button(text="⬅️ Назад", callback_data="home")
    builder.adjust(1)

    await callback.message.edit_text(
        "🌍 Выберите страну:",
        reply_markup=builder.as_markup()
    )


@router.callback_query(F.data.regexp(r"^country_[0-9]+$"))
async def country_info(callback: CallbackQuery):
    country_id = int(callback.data.split("_")[1])
    country = get_country(country_id)

    if not country or not country["active"]:
        await callback.answer("Страна недоступна.", show_alert=True)
        return

    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="⭐ Купить", callback_data=f"buy_{country_id}")],
        [InlineKeyboardButton(text="⬅️ Назад", callback_data="catalog")]
    ])

    await callback.message.edit_text(
        f'{country["flag"]} {country["name"]}\n\n'
        f'Цена: {stars(country["price"])}\n'
        f'В наличии: {country["stock"]} шт.',
        reply_markup=keyboard
    )


# =====================================================
# ПОКУПКА ЗА ВНУТРЕННИЙ БАЛАНС
# =====================================================

@router.callback_query(F.data.regexp(r"^buy_[0-9]+$"))
async def buy_country(callback: CallbackQuery):
    country_id = int(callback.data.split("_")[1])
    user_id = callback.from_user.id
    conn = db()

    try:
        conn.execute("BEGIN IMMEDIATE")

        country = conn.execute("""
            SELECT * FROM shop_countries
            WHERE id = ? AND active = 1
        """, (country_id,)).fetchone()

        if not country:
            conn.rollback()
            await callback.answer("Страна недоступна.", show_alert=True)
            return

        if country["stock"] <= 0:
            conn.rollback()
            await callback.answer("Товара нет в наличии.", show_alert=True)
            return

        conn.execute("""
            INSERT OR IGNORE INTO wallets (user_id, balance)
            VALUES (?, 0)
        """, (user_id,))

        wallet = conn.execute(
            "SELECT balance FROM wallets WHERE user_id = ?",
            (user_id,)
        ).fetchone()

        price = country["price"]
        promo_id = None

        discount_row = conn.execute("""
            SELECT * FROM user_discounts WHERE user_id = ?
        """, (user_id,)).fetchone()

        if discount_row:
            promo = conn.execute("""
                SELECT * FROM promo_codes
                WHERE id = ? AND active = 1
            """, (discount_row["promo_id"],)).fetchone()

            if promo and promo["used"] < promo["max_uses"]:
                already_used = conn.execute("""
                    SELECT id FROM promo_uses
                    WHERE promo_id = ? AND user_id = ?
                """, (promo["id"], user_id)).fetchone()

                if not already_used:
                    price = max(1, price - promo["discount"])
                    promo_id = promo["id"]

        if wallet["balance"] < price:
            conn.rollback()
            await callback.answer(
                f"Недостаточно средств. Нужно {stars(price)}.",
                show_alert=True
            )
            return

        updated = conn.execute("""
            UPDATE shop_countries
            SET stock = stock - 1
            WHERE id = ? AND stock > 0 AND active = 1
        """, (country_id,))

        if updated.rowcount != 1:
            conn.rollback()
            await callback.answer("Товар закончился.", show_alert=True)
            return

        conn.execute("""
            UPDATE wallets
            SET balance = balance - ?
            WHERE user_id = ?
        """, (price, user_id))

        cursor = conn.execute("""
            INSERT INTO shop_orders
            (user_id, country_id, country_name, price, status,
             created_at, payment_method, wallet_refunded)
            VALUES (?, ?, ?, ?, 'paid_waiting_number', ?, 'wallet', 0)
        """, (
            user_id,
            country_id,
            country["name"],
            price,
            datetime.now().isoformat()
        ))

        order_id = cursor.lastrowid

        ledger_add(
            conn,
            user_id,
            -price,
            "Покупка",
            f'Заказ #{order_id}: {country["name"]}',
            order_id=order_id
        )

        if promo_id:
            conn.execute("""
                INSERT INTO promo_uses (promo_id, user_id, order_id)
                VALUES (?, ?, ?)
            """, (promo_id, user_id, order_id))

            conn.execute("""
                UPDATE promo_codes
                SET used = used + 1
                WHERE id = ?
            """, (promo_id,))

            conn.execute(
                "DELETE FROM user_discounts WHERE user_id = ?",
                (user_id,)
            )

        conn.commit()

    except Exception:
        conn.rollback()
        logging.exception("Ошибка покупки")
        await callback.answer("Ошибка покупки. Попробуйте позже.", show_alert=True)
        return
    finally:
        conn.close()

    new_balance = get_balance(user_id)

    await callback.answer("Покупка успешна!")
    await callback.message.answer(
        f"✅ Покупка оформлена!\n\n"
        f"Заказ: #{order_id}\n"
        f"Страна: {country['name']}\n"
        f"Списано: {stars(price)}\n"
        f"Остаток баланса: {stars(new_balance)}\n\n"
        "Администратор скоро отправит вам номер."
    )

    for admin_id in ADMIN_IDS:
        try:
            await callback.bot.send_message(
                admin_id,
                f"💰 НОВЫЙ ЗАКАЗ\n\n"
                f"Заказ: #{order_id}\n"
                f"Покупатель: {callback.from_user.full_name}\n"
                f"ID: {user_id}\n"
                f"Страна: {country['name']}\n"
                f"Сумма: {stars(price)}\n"
                f"Баланс покупателя: {stars(new_balance)}",
                reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                    [InlineKeyboardButton(text="📦 Открыть заказ", callback_data=f"order_view_{order_id}")]
                ])
            )
        except Exception:
            logging.exception("Не удалось уведомить администратора")


# =====================================================
# ПРОМОКОДЫ ПОКУПАТЕЛЯ
# =====================================================

@router.callback_query(F.data == "promo")
async def promo_start(callback: CallbackQuery, state: FSMContext):
    await state.set_state(UserStates.promo_input)
    await callback.message.edit_text(
        "🎟 Отправьте промокод сообщением:",
        reply_markup=back_keyboard()
    )


@router.message(UserStates.promo_input)
async def promo_apply(message: Message, state: FSMContext):
    if not message.text:
        await message.answer("Отправьте промокод текстом.")
        return

    code = message.text.strip().upper()
    conn = db()

    promo = conn.execute("""
        SELECT * FROM promo_codes
        WHERE code = ? AND active = 1
    """, (code,)).fetchone()

    if not promo or (
        promo["owner_id"] and promo["owner_id"] != message.from_user.id
    ):
        conn.close()
        await message.answer("❌ Промокод не найден.")
        return

    if promo["used"] >= promo["max_uses"]:
        conn.close()
        await message.answer("❌ Лимит активаций закончился.")
        return

    already_used = conn.execute("""
        SELECT id FROM promo_uses
        WHERE promo_id = ? AND user_id = ?
    """, (promo["id"], message.from_user.id)).fetchone()

    if already_used:
        conn.close()
        await message.answer("❌ Вы уже использовали этот промокод.")
        return

    conn.execute("""
        INSERT OR REPLACE INTO user_discounts
        (user_id, promo_id, discount)
        VALUES (?, ?, ?)
    """, (message.from_user.id, promo["id"], promo["discount"]))

    conn.commit()
    conn.close()
    await state.clear()

    await message.answer(
        f"✅ Промокод активирован!\nСкидка: {stars(promo['discount'])}",
        reply_markup=main_keyboard(message.from_user.id)
    )


# =====================================================
# МОИ ЗАКАЗЫ
# =====================================================

@router.callback_query(F.data == "my_orders")
async def my_orders(callback: CallbackQuery):
    conn = db()
    orders = conn.execute("""
        SELECT * FROM shop_orders
        WHERE user_id = ?
        ORDER BY id DESC
        LIMIT 30
    """, (callback.from_user.id,)).fetchall()
    conn.close()

    if not orders:
        await callback.message.edit_text(
            "📦 У вас пока нет заказов.",
            reply_markup=back_keyboard()
        )
        return

    builder = InlineKeyboardBuilder()
    text = "📦 Ваши заказы:\n\n"

    for order in orders:
        text += (
            f'Заказ #{order["id"]}\n'
            f'Страна: {order["country_name"]}\n'
            f'Цена: {stars(order["price"])}\n'
            f'Статус: {order["status"]}\n\n'
        )
        builder.button(
            text=f'Заказ #{order["id"]}',
            callback_data=f'user_order_{order["id"]}'
        )

    builder.button(text="⬅️ Назад", callback_data="home")
    builder.adjust(1)

    await callback.message.edit_text(text, reply_markup=builder.as_markup())


@router.callback_query(F.data.regexp(r"^user_order_[0-9]+$"))
async def user_order_details(callback: CallbackQuery):
    order_id = int(callback.data.split("_")[2])
    order = get_order(order_id)

    if not order or order["user_id"] != callback.from_user.id:
        await callback.answer("Заказ не найден.", show_alert=True)
        return

    text = (
        f'📦 Заказ #{order["id"]}\n\n'
        f'Страна: {order["country_name"]}\n'
        f'Цена: {stars(order["price"])}\n'
        f'Статус: {order["status"]}\n'
    )

    if order["phone"]:
        text += f'\nНомер: {order["phone"]}'
    if order["custom_text"]:
        text += f'\n\n{order["custom_text"]}'

    await callback.message.edit_text(text, reply_markup=back_keyboard())


# =====================================================
# ПОДДЕРЖКА
# =====================================================

@router.callback_query(F.data == "support")
async def support_start(callback: CallbackQuery, state: FSMContext):
    await state.set_state(UserStates.support_message)
    await callback.message.edit_text(
        "💬 Напишите сообщение для поддержки:",
        reply_markup=back_keyboard()
    )


@router.message(UserStates.support_message)
async def support_send(message: Message, state: FSMContext):
    if not message.text:
        await message.answer("Отправьте текстовое сообщение.")
        return

    conn = db()
    cursor = conn.execute("""
        INSERT INTO support_messages (user_id, message, created_at)
        VALUES (?, ?, ?)
    """, (
        message.from_user.id,
        message.text,
        datetime.now().isoformat()
    ))
    ticket_id = cursor.lastrowid
    conn.commit()
    conn.close()

    await state.clear()
    await message.answer(
        "✅ Сообщение отправлено в поддержку.",
        reply_markup=main_keyboard(message.from_user.id)
    )

    for admin_id in ADMIN_IDS:
        try:
            await message.bot.send_message(
                admin_id,
                f"💬 НОВОЕ ОБРАЩЕНИЕ #{ticket_id}\n\n"
                f"Пользователь: {message.from_user.full_name}\n"
                f"ID: {message.from_user.id}\n\n"
                f"{message.text}",
                reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                    [InlineKeyboardButton(text="✉️ Ответить", callback_data=f"support_reply_{ticket_id}")]
                ])
            )
        except Exception:
            logging.exception("Ошибка отправки обращения")


@router.callback_query(F.data.regexp(r"^support_reply_[0-9]+$"))
async def support_reply_start(callback: CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id):
        return

    ticket_id = int(callback.data.split("_")[2])
    conn = db()
    ticket = conn.execute(
        "SELECT * FROM support_messages WHERE id = ?",
        (ticket_id,)
    ).fetchone()
    conn.close()

    if not ticket:
        await callback.answer("Обращение не найдено.", show_alert=True)
        return

    await state.update_data(support_user_id=ticket["user_id"])
    await state.set_state(AdminStates.support_reply)
    await callback.message.answer(
        f'Напишите ответ пользователю {ticket["user_id"]}:'
    )


@router.message(AdminStates.support_reply)
async def support_reply_send(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return
    if not message.text:
        await message.answer("Отправьте ответ текстом.")
        return

    data = await state.get_data()
    user_id = data.get("support_user_id")

    if not user_id:
        await state.clear()
        await message.answer("Пользователь не найден.")
        return

    try:
        await message.bot.send_message(
            user_id,
            f"💬 Ответ поддержки:\n\n{message.text}"
        )
        await message.answer("✅ Ответ отправлен.")
    except Exception:
        await message.answer("❌ Не удалось отправить ответ.")

    await state.clear()


# =====================================================
# АДМИН-ПАНЕЛЬ (4 страницы)
# =====================================================

@router.callback_query(F.data.regexp(r"^admin(_p_[1-4])?$"))
async def admin_panel(callback: CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id):
        return
    await state.clear()
    page = int(callback.data.split("_")[2]) if "_p_" in callback.data else 1
    try:
        await callback.message.edit_text(
            f"⚙️ Админ-панель — {ADMIN_PAGES[page][0]}",
            reply_markup=admin_keyboard(page)
        )
    except TelegramBadRequest:
        pass
    await callback.answer()


# =====================================================
# АДМИН: СПИСОК ПОЛЬЗОВАТЕЛЕЙ И БАЛАНСЫ
# =====================================================

@router.callback_query(F.data == "admin_wallets")
async def admin_wallets(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        return

    conn = db()
    rows = conn.execute("""
        SELECT user_id, balance FROM wallets
        ORDER BY user_id DESC
        LIMIT 40
    """).fetchall()
    conn.close()

    builder = InlineKeyboardBuilder()
    for row in rows:
        builder.button(
            text=f'ID {row["user_id"]} | {stars(row["balance"])}',
            callback_data=f"wallet_user_{row['user_id']}"
        )

    builder.button(text="🔎 Найти пользователя по ID", callback_data="user_search")
    builder.button(text="⬅️ Назад", callback_data="admin_p_2")
    builder.adjust(1)

    await callback.message.edit_text(
        "💳 Пользователи и их балансы:",
        reply_markup=builder.as_markup()
    )


@router.callback_query(F.data == "user_search")
async def user_search_start(callback: CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id):
        return
    await state.set_state(AdminStates.user_search)
    await callback.message.answer("Введите Telegram ID пользователя:")


@router.message(AdminStates.user_search)
async def user_search_finish(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return
    if not message.text or not message.text.isdigit():
        await message.answer("Введите ID числом.")
        return

    user_id = int(message.text)
    await state.clear()
    get_balance(user_id)

    await message.answer(
        f"Пользователь ID: {user_id}\nБаланс: {stars(get_balance(user_id))}",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="Открыть баланс", callback_data=f"wallet_user_{user_id}")],
            [InlineKeyboardButton(text="⬅️ Админ-панель", callback_data="admin")]
        ])
    )


@router.callback_query(F.data.regexp(r"^wallet_user_[0-9]+$"))
async def wallet_user_view(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        return

    user_id = int(callback.data.split("_")[2])
    balance = get_balance(user_id)

    conn = db()
    history = conn.execute("""
        SELECT * FROM wallet_ledger
        WHERE user_id = ?
        ORDER BY id DESC
        LIMIT 10
    """, (user_id,)).fetchall()
    conn.close()

    text = f"👤 Пользователь: {user_id}\nБаланс: {stars(balance)}\n\n"
    text += "📜 Последние операции:\n"

    if history:
        for row in history:
            sign = "+" if row["amount"] > 0 else ""
            text += (
                f'{sign}{row["amount"]} ⭐ — {row["operation"]}\n'
                f'{row["reason"] or ""}\n'
            )
    else:
        text += "Истории пока нет."

    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="➕ Начислить", callback_data=f"balance_add_{user_id}")],
        [InlineKeyboardButton(text="➖ Списать", callback_data=f"balance_sub_{user_id}")],
        [InlineKeyboardButton(text="⬅️ Назад", callback_data="admin_wallets")]
    ])

    await callback.message.edit_text(text, reply_markup=keyboard)


# =====================================================
# РУЧНОЕ НАЧИСЛЕНИЕ / СПИСАНИЕ
# =====================================================

@router.callback_query(F.data.regexp(r"^balance_(add|sub)_[0-9]+$"))
async def balance_manual_start(callback: CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id):
        return

    parts = callback.data.split("_")
    operation = parts[1]
    user_id = int(parts[2])

    await state.update_data(
        balance_user_id=user_id,
        balance_operation=operation
    )
    await state.set_state(AdminStates.balance_amount)

    action = "начислить" if operation == "add" else "списать"
    await callback.message.answer(
        f"Введите сумму, которую нужно {action}, в Stars:"
    )


@router.callback_query(F.data == "balance_manual")
async def balance_manual_choose(callback: CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id):
        return
    await state.set_state(AdminStates.balance_user)
    await callback.message.answer("Введите Telegram ID пользователя:")


@router.message(AdminStates.balance_user)
async def balance_manual_user(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return
    if not message.text or not message.text.isdigit():
        await message.answer("Введите ID числом.")
        return

    await state.update_data(balance_user_id=int(message.text))
    await state.update_data(balance_operation="add")
    await state.set_state(AdminStates.balance_amount)
    await message.answer(
        "Введите сумму. Для начисления укажите положительное число. "
        "Для списания откройте карточку пользователя и нажмите кнопку списания."
    )


@router.message(AdminStates.balance_amount)
async def balance_manual_amount(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return
    if not message.text or not message.text.isdigit() or int(message.text) < 1:
        await message.answer("Введите положительное число.")
        return

    data = await state.get_data()
    user_id = data["balance_user_id"]
    amount = int(message.text)

    await state.update_data(balance_amount=amount)
    await state.set_state(AdminStates.balance_reason)

    await message.answer(
        "Укажите причину операции:\n"
        "Например: подарок, розыгрыш, бонус, корректировка."
    )


@router.message(AdminStates.balance_reason)
async def balance_manual_reason(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return
    if not message.text:
        await message.answer("Напишите причину текстом.")
        return

    data = await state.get_data()
    user_id = data["balance_user_id"]
    amount = data["balance_amount"]
    operation = data.get("balance_operation", "add")
    reason = message.text.strip()

    conn = db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("""
            INSERT OR IGNORE INTO wallets (user_id, balance)
            VALUES (?, 0)
        """, (user_id,))

        if operation == "sub":
            current = conn.execute(
                "SELECT balance FROM wallets WHERE user_id = ?",
                (user_id,)
            ).fetchone()["balance"]

            if current < amount:
                conn.rollback()
                await message.answer(
                    f"❌ Недостаточно средств. Баланс: {stars(current)}"
                )
                return

            conn.execute("""
                UPDATE wallets SET balance = balance - ?
                WHERE user_id = ?
            """, (amount, user_id))
            ledger_amount = -amount
            operation_name = "Списание"
        else:
            conn.execute("""
                UPDATE wallets SET balance = balance + ?
                WHERE user_id = ?
            """, (amount, user_id))
            ledger_amount = amount
            operation_name = "Начисление"

        ledger_add(
            conn,
            user_id,
            ledger_amount,
            operation_name,
            reason,
            message.from_user.id
        )
        conn.commit()
    except Exception:
        conn.rollback()
        logging.exception("Ошибка ручной операции с балансом")
        await message.answer("Ошибка изменения баланса.")
        return
    finally:
        conn.close()

    await state.clear()
    balance = get_balance(user_id)

    try:
        sign = "+" if operation == "add" else "-"
        await message.bot.send_message(
            user_id,
            f"💰 Изменение баланса: {sign}{amount} ⭐\n"
            f"Причина: {reason}\n"
            f"Текущий баланс: {stars(balance)}"
        )
    except Exception:
        pass

    await message.answer(
        f"✅ Баланс пользователя {user_id} изменён.\n"
        f"Текущий баланс: {stars(balance)}",
        reply_markup=admin_keyboard(2)
    )


# =====================================================
# ЗАКАЗЫ АДМИНА
# =====================================================

@router.callback_query(F.data == "admin_orders")
async def admin_orders(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        return

    conn = db()
    orders = conn.execute("""
        SELECT * FROM shop_orders
        ORDER BY id DESC
        LIMIT 50
    """).fetchall()
    conn.close()

    if not orders:
        await callback.message.edit_text(
            "Заказов пока нет.",
            reply_markup=admin_keyboard(1)
        )
        return

    builder = InlineKeyboardBuilder()
    for order in orders:
        builder.button(
            text=f'#{order["id"]} | {order["country_name"]} | {order["status"]}',
            callback_data=f'order_view_{order["id"]}'
        )
    builder.button(text="⬅️ Назад", callback_data="admin_p_1")
    builder.adjust(1)

    await callback.message.edit_text(
        "📦 Все заказы:",
        reply_markup=builder.as_markup()
    )


@router.callback_query(F.data.regexp(r"^order_view_[0-9]+$"))
async def admin_order_details(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        return

    order_id = int(callback.data.split("_")[2])
    order = get_order(order_id)

    if not order:
        await callback.answer("Заказ не найден.", show_alert=True)
        return

    text = (
        f'📦 Заказ #{order["id"]}\n\n'
        f'Покупатель: {order["user_id"]}\n'
        f'Страна: {order["country_name"]}\n'
        f'Цена: {stars(order["price"])}\n'
        f'Оплата: {order["payment_method"] or "Старая оплата"}\n'
        f'Статус: {order["status"]}\n'
        f'Номер: {order["phone"] or "Ещё не выдан"}\n'
        f'Сообщение: {order["custom_text"] or "Не отправлено"}\n'
        f'Дата: {order["created_at"]}'
    )

    builder = InlineKeyboardBuilder()

    if order["status"] == "paid_waiting_number":
        builder.button(text="📱 Выдать номер", callback_data=f"deliver_{order_id}")

    if order["status"] == "delivered":
        builder.button(text="✅ Завершить заказ", callback_data=f"complete_{order_id}")

    if order["status"] not in ("cancelled", "completed", "paid_stock_issue"):
        builder.button(text="❌ Отменить заказ", callback_data=f"cancel_{order_id}")

    builder.button(text="⬅️ Все заказы", callback_data="admin_orders")
    builder.adjust(1)

    await callback.message.edit_text(text, reply_markup=builder.as_markup())


# =====================================================
# ВЫДАЧА НОМЕРА
# =====================================================

@router.callback_query(F.data.regexp(r"^deliver_[0-9]+$"))
async def deliver_start(callback: CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id):
        return

    order_id = int(callback.data.split("_")[1])
    order = get_order(order_id)

    if not order or order["status"] != "paid_waiting_number":
        await callback.answer("Заказ уже обработан.", show_alert=True)
        return

    await state.update_data(deliver_order_id=order_id)
    await state.set_state(AdminStates.delivery_phone)
    await callback.message.answer(f"📱 Введите номер для заказа #{order_id}:")


@router.message(AdminStates.delivery_phone)
async def deliver_phone(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return
    if not message.text or len(message.text.strip()) < 5:
        await message.answer("Введите корректный номер.")
        return

    data = await state.get_data()
    order_id = data["deliver_order_id"]
    phone = message.text.strip()

    conn = db()
    order = conn.execute(
        "SELECT * FROM shop_orders WHERE id = ?",
        (order_id,)
    ).fetchone()

    if not order or order["status"] != "paid_waiting_number":
        conn.close()
        await state.clear()
        await message.answer("Заказ уже обработан.")
        return

    conn.execute("""
        UPDATE shop_orders
        SET phone = ?, status = 'delivered'
        WHERE id = ? AND status = 'paid_waiting_number'
    """, (phone, order_id))
    conn.commit()
    conn.close()

    try:
        await message.bot.send_message(
            order["user_id"],
            f"📱 Ваш номер по заказу #{order_id}:\n\n{phone}"
        )
    except Exception:
        await message.answer("Не удалось отправить номер покупателю.")
        await state.clear()
        return

    await state.update_data(deliver_order_id=order_id)
    await state.set_state(AdminStates.delivery_text)
    await message.answer(
        "✅ Номер отправлен покупателю!\n\n"
        "Теперь отправьте текст для финального сообщения:"
    )


@router.message(AdminStates.delivery_text)
async def deliver_text(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return
    if not message.text:
        await message.answer("Отправьте текст сообщением.")
        return

    data = await state.get_data()
    order_id = data["deliver_order_id"]
    custom_text = message.text.strip()

    conn = db()
    order = conn.execute(
        "SELECT * FROM shop_orders WHERE id = ?",
        (order_id,)
    ).fetchone()

    if not order or order["status"] != "delivered":
        conn.close()
        await state.clear()
        await message.answer("Заказ не найден или уже закрыт.")
        return

    conn.execute(
        "UPDATE shop_orders SET custom_text = ? WHERE id = ?",
        (custom_text, order_id)
    )
    conn.commit()
    conn.close()

    try:
        # Первое сообщение: заголовок и твой текст.
        await message.bot.send_message(
            order["user_id"],
            "✅ Номер заказа выполнен!\n\n"
            f"{custom_text}"
        )

        # Второе сообщение: кнопка отзыва.
        review_keyboard = InlineKeyboardMarkup(inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="⭐ Оставить отзыв",
                    callback_data=f"review_order_{order_id}"
                )
            ]
        ])

        await message.bot.send_message(
            order["user_id"],
            "Будем очень благодарны, если вы оставите отзыв о магазине ❤️",
            reply_markup=review_keyboard
        )

        # Третье сообщение: финальная фраза.
        await message.bot.send_message(
            order["user_id"],
            "Ждём вас ещё раз! ❤️"
        )

        await message.answer(
            f"✅ Сообщение отправлено по заказу #{order_id}."
        )

    except Exception:
        logging.exception("Не удалось отправить финальное сообщение")
        await message.answer(
            "❌ Не удалось отправить одно из сообщений покупателю. "
            "Проверьте, может ли бот писать этому пользователю."
        )

    await state.clear()


# =====================================================
# ОТМЕНА ЗАКАЗА И ВОЗВРАТ СРЕДСТВ
# =====================================================

@router.callback_query(F.data.regexp(r"^cancel_[0-9]+$"))
async def cancel_order(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        return

    order_id = int(callback.data.split("_")[1])
    conn = db()

    try:
        conn.execute("BEGIN IMMEDIATE")
        order = conn.execute(
            "SELECT * FROM shop_orders WHERE id = ?",
            (order_id,)
        ).fetchone()

        if not order:
            conn.rollback()
            await callback.answer("Заказ не найден.", show_alert=True)
            return

        if order["status"] in ("cancelled", "completed"):
            conn.rollback()
            await callback.answer("Заказ уже закрыт.", show_alert=True)
            return

        if (
            order["payment_method"] == "wallet"
            and not order["wallet_refunded"]
            and order["status"] in ("paid_waiting_number", "delivered")
        ):
            conn.execute("""
                INSERT OR IGNORE INTO wallets (user_id, balance)
                VALUES (?, 0)
            """, (order["user_id"],))

            conn.execute("""
                UPDATE wallets
                SET balance = balance + ?
                WHERE user_id = ?
            """, (order["price"], order["user_id"]))

            ledger_add(
                conn,
                order["user_id"],
                order["price"],
                "Возврат",
                f"Отмена заказа #{order_id}",
                callback.from_user.id,
                order_id
            )

            conn.execute("""
                UPDATE shop_orders
                SET wallet_refunded = 1
                WHERE id = ?
            """, (order_id,))

            if order["country_id"]:
                conn.execute("""
                    UPDATE shop_countries
                    SET stock = stock + 1
                    WHERE id = ?
                """, (order["country_id"],))

        conn.execute("""
            UPDATE shop_orders
            SET status = 'cancelled'
            WHERE id = ?
        """, (order_id,))

        conn.commit()

    except Exception:
        conn.rollback()
        logging.exception("Ошибка отмены заказа")
        await callback.answer("Ошибка отмены заказа.", show_alert=True)
        return
    finally:
        conn.close()

    try:
        extra = ""
        if order["payment_method"] == "wallet":
            extra = f"\nВозврат: {stars(order['price'])}"
        await callback.bot.send_message(
            order["user_id"],
            f"❌ Заказ #{order_id} отменён администратором.{extra}\n"
            "Если у вас есть вопросы, напишите в поддержку."
        )
    except Exception:
        pass

    await callback.answer("Заказ отменён.")
    await callback.message.edit_text(
        f"❌ Заказ #{order_id} отменён.",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="⬅️ Все заказы", callback_data="admin_orders")]
        ])
    )


@router.callback_query(F.data.regexp(r"^complete_[0-9]+$"))
async def complete_order(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        return

    order_id = int(callback.data.split("_")[1])
    conn = db()
    cursor = conn.execute("""
        UPDATE shop_orders
        SET status = 'completed'
        WHERE id = ? AND status = 'delivered'
    """, (order_id,))
    conn.commit()
    conn.close()

    if cursor.rowcount != 1:
        await callback.answer("Заказ уже обработан.", show_alert=True)
        return

    await reward(callback.bot, order_id)

    await callback.answer("Заказ завершён.")
    await callback.message.edit_text(
        f"✅ Заказ #{order_id} завершён.",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="⬅️ Все заказы", callback_data="admin_orders")]
        ])
    )


# =====================================================
# ДОБАВЛЕНИЕ СТРАНЫ
# =====================================================

@router.callback_query(F.data == "country_add")
async def country_add_start(callback: CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id):
        return
    await state.clear()
    await state.set_state(AdminStates.country_name)
    await callback.message.answer("🌍 Введите название страны:")


@router.message(AdminStates.country_name)
async def country_add_name(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return
    if not message.text:
        await message.answer("Введите название текстом.")
        return

    await state.update_data(country_name=message.text.strip())
    await state.set_state(AdminStates.country_flag)
    await message.answer("🏳️ Введите флаг страны:")


@router.message(AdminStates.country_flag)
async def country_add_flag(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return
    if not message.text:
        await message.answer("Введите флаг.")
        return

    await state.update_data(country_flag=message.text.strip())
    await state.set_state(AdminStates.country_price)
    await message.answer("💰 Введите цену в Stars. Например: 100")


@router.message(AdminStates.country_price)
async def country_add_price(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return
    if not message.text or not message.text.isdigit() or int(message.text) < 1:
        await message.answer("Введите цену положительным числом.")
        return

    await state.update_data(country_price=int(message.text))
    await state.set_state(AdminStates.country_stock)
    await message.answer("📦 Сколько товара есть в наличии? Например: 1 или 100")


@router.message(AdminStates.country_stock)
async def country_stock_handler(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return
    if not message.text or not message.text.isdigit() or int(message.text) < 0:
        await message.answer("Введите количество числом. Можно указать 0.")
        return

    data = await state.get_data()
    stock = int(message.text)

    if "country_name" in data:
        conn = db()
        conn.execute("""
            INSERT INTO shop_countries (name, flag, price, active, stock)
            VALUES (?, ?, ?, 1, ?)
        """, (
            data["country_name"],
            data["country_flag"],
            data["country_price"],
            stock
        ))
        conn.commit()
        conn.close()

        await state.clear()
        await message.answer(
            "✅ Страна добавлена!\n\n"
            f'{data["country_flag"]} {data["country_name"]}\n'
            f'Цена: {stars(data["country_price"])}\n'
            f'В наличии: {stock} шт.',
            reply_markup=admin_keyboard(1)
        )
        announce(
            message.bot,
            f'🌍 Новая страна: {data["country_flag"]} {data["country_name"]} — '
            f'{stars(data["country_price"])}'
        )
        return

    country_id = data.get("stock_country_id")
    if country_id:
        conn = db()
        conn.execute(
            "UPDATE shop_countries SET stock = ? WHERE id = ?",
            (stock, country_id)
        )
        conn.commit()
        conn.close()

        await state.clear()
        await message.answer(
            f"✅ Остаток изменён: {stock} шт.",
            reply_markup=admin_keyboard(1)
        )
        return

    await state.clear()
    await message.answer("Не удалось определить страну.", reply_markup=admin_keyboard(1))


# =====================================================
# УПРАВЛЕНИЕ СТРАНАМИ
# =====================================================

@router.callback_query(F.data == "admin_countries")
async def admin_countries(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        return

    conn = db()
    countries = conn.execute(
        "SELECT * FROM shop_countries ORDER BY id DESC"
    ).fetchall()
    conn.close()

    builder = InlineKeyboardBuilder()
    for country in countries:
        status = "🟢" if country["active"] else "🔴"
        builder.button(
            text=f'{status} {country["flag"]} {country["name"]} | {country["stock"]} шт.',
            callback_data=f'country_manage_{country["id"]}'
        )
    builder.button(text="⬅️ Назад", callback_data="admin_p_1")
    builder.adjust(1)

    await callback.message.edit_text(
        "🌍 Управление странами:",
        reply_markup=builder.as_markup()
    )


@router.callback_query(F.data.regexp(r"^country_manage_[0-9]+$"))
async def country_manage(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        return

    country_id = int(callback.data.split("_")[2])
    country = get_country(country_id)

    if not country:
        await callback.answer("Страна не найдена.", show_alert=True)
        return

    builder = InlineKeyboardBuilder()
    builder.button(text="🔴 Отключить страну", callback_data=f"country_disable_{country_id}")
    builder.button(text="🟢 Включить страну", callback_data=f"country_enable_{country_id}")
    builder.button(text="📦 Изменить наличие", callback_data=f"stock_edit_{country_id}")
    builder.button(text="⬅️ Назад", callback_data="admin_countries")
    builder.adjust(1)

    await callback.message.edit_text(
        f'{country["flag"]} {country["name"]}\n\n'
        f'Цена: {stars(country["price"])}\n'
        f'В наличии: {country["stock"]}\n'
        f'Активна: {"Да" if country["active"] else "Нет"}',
        reply_markup=builder.as_markup()
    )


@router.callback_query(F.data.regexp(r"^country_disable_[0-9]+$"))
async def country_disable(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        return
    country_id = int(callback.data.split("_")[2])
    conn = db()
    conn.execute("UPDATE shop_countries SET active = 0 WHERE id = ?", (country_id,))
    conn.commit()
    conn.close()
    await callback.answer("Страна отключена.")
    await admin_countries(callback)


@router.callback_query(F.data.regexp(r"^country_enable_[0-9]+$"))
async def country_enable(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        return
    country_id = int(callback.data.split("_")[2])
    conn = db()
    conn.execute("UPDATE shop_countries SET active = 1 WHERE id = ?", (country_id,))
    conn.commit()
    conn.close()
    await callback.answer("Страна включена.")
    await admin_countries(callback)


@router.callback_query(F.data.regexp(r"^stock_edit_[0-9]+$"))
async def stock_edit_start(callback: CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id):
        return
    country_id = int(callback.data.split("_")[2])
    await state.clear()
    await state.update_data(stock_country_id=country_id)
    await state.set_state(AdminStates.country_stock)
    await callback.message.answer("Введите новое количество товара:")


# =====================================================
# ИЗМЕНЕНИЕ ЦЕНЫ
# =====================================================

@router.callback_query(F.data == "price_edit")
async def price_edit_start(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        return

    conn = db()
    countries = conn.execute("SELECT * FROM shop_countries").fetchall()
    conn.close()

    builder = InlineKeyboardBuilder()
    for country in countries:
        builder.button(
            text=f'{country["flag"]} {country["name"]}',
            callback_data=f'edit_price_{country["id"]}'
        )
    builder.button(text="⬅️ Назад", callback_data="admin_p_1")
    builder.adjust(1)

    await callback.message.edit_text(
        "Выберите страну для изменения цены:",
        reply_markup=builder.as_markup()
    )


@router.callback_query(F.data.regexp(r"^edit_price_[0-9]+$"))
async def price_edit_country(callback: CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id):
        return

    country_id = int(callback.data.split("_")[2])
    await state.update_data(edit_country_id=country_id)
    await state.set_state(AdminStates.edit_price)
    await callback.message.answer("Введите новую цену в Stars:")


@router.message(AdminStates.edit_price)
async def price_edit_finish(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return
    if not message.text or not message.text.isdigit() or int(message.text) < 1:
        await message.answer("Введите положительное число.")
        return

    data = await state.get_data()
    new_price = int(message.text)
    old = get_country(data["edit_country_id"])

    conn = db()
    conn.execute(
        "UPDATE shop_countries SET price = ? WHERE id = ?",
        (new_price, data["edit_country_id"])
    )
    conn.commit()
    conn.close()

    await state.clear()
    await message.answer("✅ Цена изменена!", reply_markup=admin_keyboard(1))

    if old and old["active"] and old["price"] != new_price:
        announce(
            message.bot,
            f'💰 Новая цена: {old["flag"]} {old["name"]} — '
            f'{stars(old["price"])} → {stars(new_price)}'
        )


# =====================================================
# ПРОМОКОДЫ АДМИНА
# =====================================================

@router.callback_query(F.data == "admin_promos")
async def admin_promos(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        return

    conn = db()
    promos = conn.execute(
        "SELECT * FROM promo_codes WHERE owner_id IS NULL ORDER BY id DESC"
    ).fetchall()
    conn.close()

    builder = InlineKeyboardBuilder()
    for promo in promos:
        status = "🟢" if promo["active"] else "🔴"
        builder.button(
            text=f'{status} {promo["code"]} | -{promo["discount"]} ⭐ | {promo["used"]}/{promo["max_uses"]}',
            callback_data=f'promo_delete_{promo["id"]}'
        )
    builder.button(text="➕ Создать промокод", callback_data="promo_create")
    builder.button(text="⬅️ Назад", callback_data="admin_p_2")
    builder.adjust(1)

    await callback.message.edit_text(
        "🎟 Управление промокодами:",
        reply_markup=builder.as_markup()
    )


@router.callback_query(F.data == "promo_create")
async def promo_create_start(callback: CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id):
        return
    await state.set_state(AdminStates.promo_code)
    await callback.message.answer("Введите название промокода:")


@router.message(AdminStates.promo_code)
async def promo_create_code(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return
    if not message.text:
        await message.answer("Введите код текстом.")
        return

    code = message.text.strip().upper()
    if len(code) > 30:
        await message.answer("Максимум 30 символов.")
        return

    await state.update_data(promo_code=code)
    await state.set_state(AdminStates.promo_discount)
    await message.answer("Введите скидку в Stars:")


@router.message(AdminStates.promo_discount)
async def promo_create_discount(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return
    if not message.text or not message.text.isdigit() or int(message.text) < 1:
        await message.answer("Введите положительное число.")
        return

    await state.update_data(promo_discount=int(message.text))
    await state.set_state(AdminStates.promo_limit)
    await message.answer("Введите максимальное количество активаций:")


@router.message(AdminStates.promo_limit)
async def promo_create_limit(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return
    if not message.text or not message.text.isdigit() or int(message.text) < 1:
        await message.answer("Введите положительное число.")
        return

    data = await state.get_data()
    conn = db()

    try:
        conn.execute("""
            INSERT INTO promo_codes (code, discount, max_uses, used, active)
            VALUES (?, ?, ?, 0, 1)
        """, (data["promo_code"], data["promo_discount"], int(message.text)))
        conn.commit()
    except sqlite3.IntegrityError:
        conn.close()
        await state.clear()
        await message.answer("❌ Такой промокод уже существует.")
        return

    conn.close()
    await state.clear()
    await message.answer("✅ Промокод создан!", reply_markup=admin_keyboard(2))


@router.callback_query(F.data.regexp(r"^promo_delete_[0-9]+$"))
async def promo_delete(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        return
    promo_id = int(callback.data.split("_")[2])
    conn = db()
    conn.execute("UPDATE promo_codes SET active = 0 WHERE id = ?", (promo_id,))
    conn.commit()
    conn.close()
    await callback.answer("Промокод отключён.")
    await admin_promos(callback)


# =====================================================
# ГРАФИК / СТАТИСТИКА МАГАЗИНА
# =====================================================

PAID = "('paid_waiting_number', 'delivered', 'completed')"

PERIOD_TITLES = {
    "today": "📅 За сегодня",
    "week": "🗓 За неделю",
    "month": "📆 За месяц",
    "all": "📈 За всё время",
}

METRIC_TITLES = {
    "revenue": "💰 Выручка",
    "sales": "🛒 Количество продаж",
    "users": "👥 Новые пользователи",
    "countries": "🌍 Продажи по странам",
}


def period_start(key):
    now = datetime.now()
    if key == "today":
        return now.replace(hour=0, minute=0, second=0,
                           microsecond=0).isoformat()
    if key == "week":
        return (now - timedelta(days=7)).isoformat()
    if key == "month":
        return (now - timedelta(days=30)).isoformat()
    return None


def stat_data(key):
    since = period_start(key)
    cond = " AND created_at >= ?" if since else ""
    args = (since,) if since else ()
    conn = db()
    try:
        row = conn.execute(
            f"SELECT COUNT(*), COALESCE(SUM(price), 0) FROM shop_orders "
            f"WHERE status IN {PAID}{cond}", args).fetchone()
        users = conn.execute(
            f"SELECT COUNT(*) FROM users WHERE 1=1{cond}", args
        ).fetchone()[0]
        countries = conn.execute(
            f"SELECT country_name, COUNT(*) c, SUM(price) s "
            f"FROM shop_orders WHERE status IN {PAID}{cond} "
            f"GROUP BY country_name ORDER BY c DESC LIMIT 5", args
        ).fetchall()
    finally:
        conn.close()
    return {
        "sales": row[0],
        "revenue": row[1],
        "users": users,
        "countries": countries,
    }


def country_lines(data):
    return [
        f"   • {r['country_name'] or 'Неизвестно'}: "
        f"{r['c']} шт. на {stars(r['s'])}"
        for r in data["countries"]
    ] or ["   —"]


def stats_keyboard():
    builder = InlineKeyboardBuilder()
    builder.button(text="📅 За сегодня", callback_data="st_p_today")
    builder.button(text="🗓 За неделю", callback_data="st_p_week")
    builder.button(text="📆 За месяц", callback_data="st_p_month")
    builder.button(text="📈 За всё время", callback_data="st_p_all")
    builder.button(text="💰 Выручка", callback_data="st_m_revenue")
    builder.button(text="🛒 Количество продаж", callback_data="st_m_sales")
    builder.button(text="👥 Новые пользователи", callback_data="st_m_users")
    builder.button(text="🌍 Продажи по странам", callback_data="st_m_countries")
    builder.button(text="📊 Показать всё вместе", callback_data="st_all")
    builder.button(text="⬅️ Назад", callback_data="admin_p_3")
    builder.adjust(2, 2, 2, 2, 1, 1)
    return builder.as_markup()


async def show_stats(callback, body=None):
    text = "📊 Статистика магазина"
    text += f"\n\n{body}" if body else "\n\nВыберите, что показать:"
    try:
        await callback.message.edit_text(text, reply_markup=stats_keyboard())
    except TelegramBadRequest:
        pass  # то же самое сообщение нажали повторно
    await callback.answer()


def period_text(key):
    d = stat_data(key)
    return (
        f"{PERIOD_TITLES[key]}\n"
        f"💰 Выручка: {stars(d['revenue'])}\n"
        f"🛒 Продаж: {d['sales']}\n"
        f"👥 Новых пользователей: {d['users']}\n"
        f"🌍 По странам:\n" + "\n".join(country_lines(d))
    )


@router.callback_query(F.data == "stats")
async def stats(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        return
    await show_stats(callback)


@router.callback_query(F.data.regexp(r"^st_p_(today|week|month|all)$"))
async def stats_period(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        return
    await show_stats(callback, period_text(callback.data.split("_")[2]))


@router.callback_query(
    F.data.regexp(r"^st_m_(revenue|sales|users|countries)$"))
async def stats_metric(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        return

    metric = callback.data.split("_")[2]
    lines = [METRIC_TITLES[metric], ""]
    for key, title in PERIOD_TITLES.items():
        d = stat_data(key)
        if metric == "countries":
            lines.append(f"{title}:")
            lines += country_lines(d)
            lines.append("")
        elif metric == "revenue":
            lines.append(f"{title}: {stars(d['revenue'])}")
        else:
            lines.append(f"{title}: {d[metric]}")

    await show_stats(callback, "\n".join(lines).strip())


@router.callback_query(F.data == "st_all")
async def stats_everything(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        return

    conn = db()
    stock = conn.execute(
        "SELECT COALESCE(SUM(stock), 0) FROM shop_countries WHERE active = 1"
    ).fetchone()[0]
    wallet_total = conn.execute(
        "SELECT COALESCE(SUM(balance), 0) FROM wallets").fetchone()[0]
    pending = conn.execute(
        "SELECT COUNT(*) FROM topup_requests WHERE status = 'pending'"
    ).fetchone()[0]
    conn.close()

    parts = [period_text(key) for key in PERIOD_TITLES]
    parts.append(
        f"📦 Товаров в наличии: {stock}\n"
        f"💳 Балансов пользователей: {stars(wallet_total)}\n"
        f"📥 Ожидающих пополнений: {pending}")

    await show_stats(callback, "\n\n".join(parts))


# =====================================================
# АДВЕНТ-КАЛЕНДАРЬ, СПИСОК ПОЛЬЗОВАТЕЛЕЙ, НАПОМИНАНИЯ
# =====================================================

PAGE = 10          # пользователей на странице
DAYS = 24          # окошек в календаре
DEFAULT_REMIND = "🎄 Не забудьте открыть сегодняшнее окошко адвент-календаря — там подарок!"

_db = db
_is_admin = is_admin
_ledger_add = ledger_add
_admin_ids = set(ADMIN_IDS)
_tasks = set()


class AdvStates(StatesGroup):
    title = State()
    value = State()
    num_phone = State()
    num_text = State()
    start = State()
    remind_text = State()
    access_price = State()


# =====================================================
# ПОДКЛЮЧЕНИЕ И БАЗА
# =====================================================

def setup_advent():
    """Создаёт таблицы адвента. Вызывается один раз после init_db()."""
    conn = _db()
    conn.execute("""
        CREATE TABLE IF NOT EXISTS advent_gifts (
            day INTEGER PRIMARY KEY,
            kind TEXT NOT NULL,
            title TEXT NOT NULL,
            value TEXT,
            active INTEGER NOT NULL DEFAULT 1
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS advent_claims (
            user_id INTEGER NOT NULL,
            day INTEGER NOT NULL,
            status TEXT NOT NULL,
            created_at TEXT,
            processed_at TEXT,
            PRIMARY KEY (user_id, day)
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS advent_access (
            user_id INTEGER PRIMARY KEY,
            access_days INTEGER NOT NULL DEFAULT 0,
            updated_at TEXT
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS advent_payments (
            charge_id TEXT PRIMARY KEY,
            user_id INTEGER NOT NULL,
            access_days INTEGER NOT NULL,
            amount INTEGER NOT NULL,
            paid_at TEXT NOT NULL
        )
    """)
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(advent_claims)")}
    if "phone" not in cols:
        conn.execute("ALTER TABLE advent_claims ADD COLUMN phone TEXT")
    if "note" not in cols:
        conn.execute("ALTER TABLE advent_claims ADD COLUMN note TEXT")
    conn.executemany(
        "INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)",
        [
            ("advent_enabled", "0"),
            ("advent_by_date", "1"),
            ("advent_start", f"{date.today().year}-12-01"),
            ("advent_remind", DEFAULT_REMIND),
            ("advent_price_2", "15"),
            ("advent_price_5", "50"),
            ("advent_price_6", "100"),
            ("advent_price_24", "150"),
        ],
    )
    conn.commit()
    conn.close()


def q(sql, params=()):
    conn = _db()
    try:
        rows = conn.execute(sql, params).fetchall()
        conn.commit()
        return rows
    finally:
        conn.close()


def get_set(key):
    rows = q("SELECT value FROM settings WHERE key = ?", (key,))
    return rows[0]["value"] if rows else ""


def put_set(key, value):
    q(
        "INSERT INTO settings (key, value) VALUES (?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, str(value)),
    )


# =====================================================
# ОБЩИЕ ПОМОЩНИКИ
# =====================================================

def kb(rows):
    """rows = [[(текст, callback), ...], ...]"""
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=t, callback_data=c) for t, c in row]
        for row in rows
    ])


async def show(callback, text, markup=None):
    try:
        await callback.message.edit_text(text, reply_markup=markup)
    except TelegramBadRequest as e:
        if "not modified" not in str(e):
            raise


def fmt_dt(value):
    try:
        return datetime.fromisoformat(value).strftime("%d.%m.%Y %H:%M")
    except (TypeError, ValueError):
        return "—"


def paginate(total, page):
    pages = max(1, math.ceil(total / PAGE))
    return min(max(page, 1), pages), pages


def pager(prefix, page, pages, back_cb, extra=None):
    prev_cb = f"{prefix}{page - 1}" if page > 1 else "noop"
    next_cb = f"{prefix}{page + 1}" if page < pages else "noop"
    rows = [[("◀", prev_cb), (f"{page}/{pages}", "noop"), ("▶", next_cb)]]
    rows += extra or []
    rows.append([("⬅️ Назад", back_cb)])
    return kb(rows)


def person(row):
    name = row["full_name"] or "Без имени"
    uname = f" @{row['username']}" if row["username"] else ""
    return f"{name}{uname}"


async def _send_safe(bot, user_id, text, markup=None):
    for _ in range(3):
        try:
            await bot.send_message(user_id, text, reply_markup=markup)
            return True
        except TelegramRetryAfter as e:
            await asyncio.sleep(e.retry_after + 1)
        except TelegramForbiddenError:
            q("UPDATE users SET blocked = 1 WHERE user_id = ?", (user_id,))
            return False
        except Exception:
            logging.exception("Не удалось отправить сообщение %s", user_id)
            return False
    return False


@router.callback_query(F.data == "noop")
async def noop(callback: CallbackQuery):
    await callback.answer()


# =====================================================
# НАСТРОЙКИ АДВЕНТА (чтение)
# =====================================================

def enabled():
    return get_set("advent_enabled") == "1"


def by_date():
    return get_set("advent_by_date") == "1"


def start_date():
    try:
        return date.fromisoformat(get_set("advent_start"))
    except ValueError:
        return date(date.today().year, 12, 1)


def open_date(day):
    return start_date() + timedelta(days=day - 1)


def is_open(day):
    if by_date():
        return date.today() >= open_date(day)
    return True


def current_day():
    n = (date.today() - start_date()).days + 1
    return n if 1 <= n <= DAYS else None


# =====================================================
# АДМИН: СПИСОК ПОЛЬЗОВАТЕЛЕЙ
# =====================================================

@router.callback_query(F.data.regexp(r"^users_p_[0-9]+$"))
async def users_list(callback: CallbackQuery, state: FSMContext):
    if not _is_admin(callback.from_user.id):
        return
    await state.clear()

    total = q("SELECT COUNT(*) c FROM users")[0]["c"]
    page, pages = paginate(total, int(callback.data.split("_")[2]))
    offset = (page - 1) * PAGE

    rows = q("""
        SELECT user_id, username, full_name, created_at, blocked
        FROM users
        ORDER BY created_at IS NULL, created_at DESC, user_id DESC
        LIMIT ? OFFSET ?
    """, (PAGE, offset))

    lines = []
    for i, r in enumerate(rows, offset + 1):
        mark = " 🚫" if r["blocked"] else ""
        lines.append(
            f"{i}. {person(r)}{mark}\n"
            f"    ID {r['user_id']} · 📅 {fmt_dt(r['created_at'])}"
        )

    text = (
        f"👥 Пользователи — всего {total}\n"
        f"Страница {page}/{pages}\n\n"
        + ("\n\n".join(lines) or "Пока никого нет.")
        + "\n\n🚫 — заблокировал бота"
    )
    await show(callback, text, pager(
        "users_p_", page, pages, "admin_p_3",
        extra=[[("🔎 Найти по ID", "user_search")]]))
    await callback.answer()


# =====================================================
# ДОСТУП К АДВЕНТУ ЗА TELEGRAM STARS
# =====================================================

ADVENT_TIERS = {
    2: "advent_price_2",
    5: "advent_price_5",
    6: "advent_price_6",
    24: "advent_price_24",
}


def advent_access_days(uid):
    if _is_admin(uid):
        return DAYS
    rows = q("SELECT access_days FROM advent_access WHERE user_id = ?", (uid,))
    return int(rows[0]["access_days"]) if rows else 0


def advent_tier_price(access_days):
    key = ADVENT_TIERS[access_days]
    try:
        value = int(get_set(key))
        return max(1, value)
    except (TypeError, ValueError):
        return {2: 15, 5: 50, 6: 100, 24: 150}[access_days]


def advent_payment_keyboard():
    return kb([
        [(f"⭐ 2 окошка — {advent_tier_price(2)} ⭐", "adv_buy_2")],
        [(f"⭐ 5 окошек — {advent_tier_price(5)} ⭐", "adv_buy_5")],
        [(f"⭐ 6 окошек — {advent_tier_price(6)} ⭐", "adv_buy_6")],
        [(f"👑 Все 24 окошка — {advent_tier_price(24)} ⭐", "adv_buy_24")],
        [("⬅️ К календарю", "adv")],
    ])


# =====================================================
# ПОЛЬЗОВАТЕЛЬ: АДВЕНТ-КАЛЕНДАРЬ
# =====================================================

async def render_calendar(callback):
    uid = callback.from_user.id
    claims = {
        r["day"]: r["status"]
        for r in q("SELECT day, status FROM advent_claims WHERE user_id = ?", (uid,))
    }
    gifts = {r["day"] for r in q("SELECT day FROM advent_gifts WHERE active = 1")}
    access_days = advent_access_days(uid)

    b = InlineKeyboardBuilder()
    for d in range(1, DAYS + 1):
        status = claims.get(d)
        if status == "received":
            icon = "✅"
        elif status == "pending":
            icon = "⏳"
        elif status == "rejected":
            icon = "❌"
        elif d > access_days:
            icon = "🔐"
        elif not is_open(d):
            icon = "🔒"
        elif d in gifts:
            icon = "🎁"
        else:
            icon = "▫️"
        b.button(text=f"{icon}{d}", callback_data=f"adv_d_{d}")
    if not _is_admin(uid) and access_days < DAYS:
        b.button(text="⭐ Купить доступ к окошкам", callback_data="adv_pay")
    if _is_admin(uid):
        b.button(text="⚙️ Админка адвента", callback_data="adv_a_gifts")
    b.button(text="⬅️ Назад", callback_data="home")
    b.adjust(6, 6, 6, 6, 1, 1)

    got = sum(1 for s in claims.values() if s == "received")
    text = f"🎄 Адвент-календарь\n\nПолучено подарков: {got} из {DAYS}\n"
    if by_date():
        n = (date.today() - start_date()).days + 1
        if n < 1:
            text += f"Старт: {start_date():%d.%m.%Y}\n"
        else:
            text += f"Открыто окошек: {min(n, DAYS)}\n"
    text += (
        "\n🎁 можно открыть · ✅ получено · ⏳ на проверке\n"
        "🔒 пока закрыто · ❌ отклонено\n\n"
        "Нажмите на окошко:"
    )
    await show(callback, text, b.as_markup())


async def render_day(callback, day):
    uid = callback.from_user.id
    claim = q("SELECT status, phone, note FROM advent_claims WHERE user_id = ? AND day = ?", (uid, day))
    status = claim[0]["status"] if claim else None
    gift_rows = q("SELECT * FROM advent_gifts WHERE day = ?", (day,))
    gift = gift_rows[0] if gift_rows else None
    back = [("⬅️ К календарю", "adv")]

    if gift is None or (not gift["active"] and status is None):
        await show(callback, f"🎄 Окошко {day}\n\nПодарок ещё готовится 🎁", kb([back]))
        return

    text = f"🎄 Окошко {day}\n\n🎁 {gift['title']}"
    rows = []
    has_note = gift["value"] and gift["value"] != "-"

    if status == "received":
        text += "\n\n✅ Получено"
        if gift["kind"] == "balance":
            text += f"\nЗачислено на баланс: {stars(gift['value'])}"
        elif gift["kind"] == "number":
            if claim[0]["phone"]:
                text += f"\n\n📱 Ваш номер: {claim[0]['phone']}"
            if claim[0]["note"]:
                text += f"\n\n{claim[0]['note']}"
        elif has_note:
            text += f"\n\n{gift['value']}"
    elif status == "pending":
        text += ("\n\n⏳ Заявка отправлена администратору.\n"
                 "Мы напишем, когда подарок будет выдан.")
        if gift["kind"] == "number":
            text = text.replace("подарок будет выдан", "номер будет готов")
    elif status == "rejected":
        text += "\n\n❌ Заявка отклонена. Если это ошибка — напишите в поддержку."
    else:
        if gift["kind"] == "manual":
            text += "\n\nПодарок выдаёт администратор после вашей заявки."
        elif gift["kind"] == "number":
            text += "\n\n📱 Номер вам отправит администратор после заявки."
        rows.append([("🎁 Забрать подарок", f"adv_get_{day}")])

    rows.append(back)
    await show(callback, text, kb(rows))


@router.callback_query(F.data == "adv")
async def adv_menu(callback: CallbackQuery, state: FSMContext):
    await state.clear()
    if not enabled() and not _is_admin(callback.from_user.id):
        await callback.answer("🎄 Адвент-календарь скоро появится!", show_alert=True)
        return
    await render_calendar(callback)
    await callback.answer()


@router.callback_query(F.data == "adv_pay")
async def adv_pay_menu(callback: CallbackQuery):
    uid = callback.from_user.id
    if not enabled() and not _is_admin(uid):
        await callback.answer("🎄 Адвент-календарь пока закрыт.", show_alert=True)
        return
    access = advent_access_days(uid)
    await show(
        callback,
        f"⭐ Покупка доступа к адвент-календарю\n\n"
        f"Сейчас открыто: {access} из {DAYS} окошек.\n"
        "Выберите тариф. После оплаты доступ откроется автоматически.",
        advent_payment_keyboard())
    await callback.answer()


@router.callback_query(F.data.regexp(r"^adv_buy_(2|5|6|24)$"))
async def adv_buy_access(callback: CallbackQuery):
    if not enabled():
        await callback.answer("Адвент пока выключен.", show_alert=True)
        return
    access_days = int(callback.data.rsplit("_", 1)[1])
    price = advent_tier_price(access_days)
    payload = f"advent:{callback.from_user.id}:{access_days}:{price}"
    try:
        await callback.bot.send_invoice(
            chat_id=callback.from_user.id,
            title=f"Доступ к адвенту: {access_days} окошек",
            description=f"Открытие первых {access_days} окошек адвент-календаря.",
            payload=payload,
            provider_token="",
            currency="XTR",
            prices=[LabeledPrice(
                label=f"Доступ на {access_days} окошек",
                amount=price)],
        )
        await callback.answer()
    except Exception:
        logging.exception("Не удалось создать счёт на доступ к адвенту")
        await callback.answer("Не удалось выставить счёт. Попробуйте позже.",
                              show_alert=True)


@router.pre_checkout_query()
async def advent_pre_checkout(pre_checkout_query):
    try:
        parts = pre_checkout_query.invoice_payload.split(":")
        if len(parts) != 4 or parts[0] != "advent":
            await pre_checkout_query.answer(
                ok=False, error_message="Некорректный платёж.")
            return
        uid, access_days, price = map(int, parts[1:])
        if (uid != pre_checkout_query.from_user.id
                or access_days not in ADVENT_TIERS
                or pre_checkout_query.currency != "XTR"
                or pre_checkout_query.total_amount != price):
            await pre_checkout_query.answer(
                ok=False, error_message="Параметры платежа не совпадают.")
            return
        await pre_checkout_query.answer(ok=True)
    except Exception:
        logging.exception("Ошибка проверки платежа адвента")
        await pre_checkout_query.answer(
            ok=False, error_message="Не удалось проверить платёж.")


@router.message(F.successful_payment)
async def advent_successful_payment(message: Message):
    payment = message.successful_payment
    try:
        parts = payment.invoice_payload.split(":")
        if len(parts) != 4 or parts[0] != "advent":
            return
        uid, access_days, price = map(int, parts[1:])
        if (uid != message.from_user.id
                or access_days not in ADVENT_TIERS
                or payment.currency != "XTR"
                or payment.total_amount != price):
            logging.warning("Отклонён платёж с некорректными данными адвента")
            return

        conn = _db()
        try:
            conn.execute("BEGIN IMMEDIATE")
            cursor = conn.execute(
                "INSERT OR IGNORE INTO advent_payments "
                "(charge_id, user_id, access_days, amount, paid_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (payment.telegram_payment_charge_id, uid, access_days,
                 price, datetime.now().isoformat()))
            if cursor.rowcount == 1:
                conn.execute(
                    "INSERT INTO advent_access (user_id, access_days, updated_at) "
                    "VALUES (?, ?, ?) "
                    "ON CONFLICT(user_id) DO UPDATE SET "
                    "access_days = MAX(advent_access.access_days, excluded.access_days), "
                    "updated_at = excluded.updated_at",
                    (uid, access_days, datetime.now().isoformat()))
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

        current = advent_access_days(uid)
        await message.answer(
            f"✅ Оплата получена!\n\n"
            f"Теперь вам доступны первые {current} из {DAYS} окошек адвента.",
            reply_markup=kb([[("🎄 Открыть календарь", "adv")]]))
    except Exception:
        logging.exception("Не удалось обработать успешную оплату адвента")
        await message.answer(
            "Оплата прошла, но доступ не удалось обновить автоматически. "
            "Напишите в поддержку @gempip и приложите чек.")


@router.callback_query(F.data.regexp(r"^adv_d_[0-9]+$"))
async def adv_day(callback: CallbackQuery):
    day = int(callback.data.split("_")[2])
    uid = callback.from_user.id
    if not 1 <= day <= DAYS:
        await callback.answer()
        return
    if not enabled() and not _is_admin(uid):
        await callback.answer("🎄 Адвент-календарь пока закрыт.", show_alert=True)
        return
    if day > advent_access_days(uid):
        await callback.answer(
            "🔐 Это окошко закрыто. Купите подходящий доступ за Stars.",
            show_alert=True)
        await show(callback, "⭐ Для открытия окошек выберите уровень доступа:",
                   advent_payment_keyboard())
        return

    has = q("SELECT 1 FROM advent_claims WHERE user_id = ? AND day = ?", (uid, day))
    if not has and not is_open(day):
        await callback.answer(
            f"🔒 Окошко {day} откроется {open_date(day):%d.%m}.", show_alert=True)
        return

    await render_day(callback, day)
    await callback.answer()


def claim_gift(uid, day):
    """Возвращает (код, подарок). Всё внутри одной транзакции."""
    if not (enabled() or _is_admin(uid)):
        return "disabled", None
    if day > advent_access_days(uid):
        return "noaccess", None
    if not is_open(day):
        return "closed", None

    conn = _db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        gift = conn.execute(
            "SELECT * FROM advent_gifts WHERE day = ? AND active = 1", (day,)
        ).fetchone()
        if not gift:
            conn.rollback()
            return "nogift", None

        if conn.execute(
            "SELECT 1 FROM advent_claims WHERE user_id = ? AND day = ?",
            (uid, day),
        ).fetchone():
            conn.rollback()
            return "already", gift

        now = datetime.now().isoformat()
        if gift["kind"] in ("manual", "number"):
            status = "pending"
        else:
            status = "received"
            if gift["kind"] == "balance":
                amount = int(gift["value"])
                conn.execute(
                    "INSERT OR IGNORE INTO wallets (user_id, balance) VALUES (?, 0)",
                    (uid,))
                conn.execute(
                    "UPDATE wallets SET balance = balance + ? WHERE user_id = ?",
                    (amount, uid))
                _ledger_add(conn, uid, amount, "Адвент", f"Окошко {day}")

        conn.execute(
            "INSERT INTO advent_claims (user_id, day, status, created_at, processed_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (uid, day, status, now, now if status == "received" else None))
        conn.commit()
        return status, gift
    except Exception:
        conn.rollback()
        logging.exception("Ошибка выдачи подарка адвента")
        return "error", None
    finally:
        conn.close()


async def notify_admins_claim(bot, user, day, gift):
    uname = f"@{user.username}" if user.username else "нет username"
    header = ("📱 ВЫДАЙТЕ НОМЕР С АДВЕНТ-КАЛЕНДАРЯ"
              if gift["kind"] == "number" else "🎄 ЗАЯВКА НА ПОДАРОК АДВЕНТА")
    text = (
        f"{header}\n\n"
        f"Окошко: {day}\n"
        f"Подарок: {gift['title']}\n"
        f"Пользователь: {user.full_name} ({uname})\n"
        f"ID: {user.id}"
    )
    give = (("📱 Выдать номер", f"adv_n_{user.id}_{day}")
            if gift["kind"] == "number"
            else ("✅ Выдать", f"adv_ok_{user.id}_{day}"))
    markup = kb([[give, ("❌ Отклонить", f"adv_no_{user.id}_{day}")]])
    for admin_id in _admin_ids:
        try:
            await bot.send_message(admin_id, text, reply_markup=markup)
        except Exception:
            logging.exception("Не удалось отправить заявку адвента админу")


@router.callback_query(F.data.regexp(r"^adv_get_[0-9]+$"))
async def adv_get(callback: CallbackQuery):
    day = int(callback.data.split("_")[2])
    if not 1 <= day <= DAYS:
        await callback.answer()
        return

    code, gift = claim_gift(callback.from_user.id, day)

    errors = {
        "disabled": "🎄 Адвент-календарь пока закрыт.",
        "closed": f"🔒 Окошко откроется {open_date(day):%d.%m}.",
        "nogift": "Подарок ещё готовится 🎁",
        "error": "Ошибка. Попробуйте позже.",
        "noaccess": "🔐 Для этого окошка нужен более высокий доступ.",
    }
    if code in errors:
        await callback.answer(errors[code], show_alert=True)
        return

    if code == "already":
        await callback.answer("Вы уже забирали этот подарок.")
    elif code == "received":
        await callback.answer("🎉 Подарок получен!", show_alert=True)
    else:
        await callback.answer("⏳ Заявка отправлена администратору.", show_alert=True)
        await notify_admins_claim(callback.bot, callback.from_user, day, gift)

    await render_day(callback, day)


# =====================================================
# АДМИН: ЗАЯВКИ
# =====================================================

@router.callback_query(F.data == "adv_a_claims")
async def adm_claims(callback: CallbackQuery, state: FSMContext):
    if not _is_admin(callback.from_user.id):
        return
    await state.clear()

    rows = q("""
        SELECT c.user_id, c.day, u.full_name, u.username
        FROM advent_claims c LEFT JOIN users u ON u.user_id = c.user_id
        WHERE c.status = 'pending'
        ORDER BY c.created_at
        LIMIT 40
    """)
    b = InlineKeyboardBuilder()
    for r in rows:
        who = r["full_name"] or f"ID {r['user_id']}"
        b.button(text=f"🎁 Окошко {r['day']} · {who}",
                 callback_data=f"adv_c_{r['user_id']}_{r['day']}")
    b.button(text="⬅️ Назад", callback_data="admin_p_4")
    b.adjust(1)

    text = ("📥 Заявки на подарки адвента\n\n" +
            (f"Ожидают: {len(rows)}" if rows else "Нет ожидающих заявок."))
    await show(callback, text, b.as_markup())
    await callback.answer()


@router.callback_query(F.data.regexp(r"^adv_c_[0-9]+_[0-9]+$"))
async def adm_claim_view(callback: CallbackQuery):
    if not _is_admin(callback.from_user.id):
        return
    _, _, uid, day = callback.data.split("_")
    uid, day = int(uid), int(day)

    rows = q("""
        SELECT c.*, u.full_name, u.username FROM advent_claims c
        LEFT JOIN users u ON u.user_id = c.user_id
        WHERE c.user_id = ? AND c.day = ?
    """, (uid, day))
    if not rows or rows[0]["status"] != "pending":
        await callback.answer("Заявка уже обработана.", show_alert=True)
        return

    r = rows[0]
    gift = q("SELECT * FROM advent_gifts WHERE day = ?", (day,))
    title = gift[0]["title"] if gift else "—"
    is_number = bool(gift) and gift[0]["kind"] == "number"
    give = (("📱 Выдать номер", f"adv_n_{uid}_{day}") if is_number
            else ("✅ Выдать", f"adv_ok_{uid}_{day}"))
    text = (
        ("📱 Выдайте номер с адвент-календаря\n\n" if is_number
         else "📥 Заявка адвента\n\n") +
        f"Окошко: {day}\nПодарок: {title}\n"
        f"Пользователь: {person(r)}\nID: {uid}\n"
        f"Создана: {fmt_dt(r['created_at'])}"
    )
    await show(callback, text, kb([
        [give, ("❌ Отклонить", f"adv_no_{uid}_{day}")],
        [("⬅️ К заявкам", "adv_a_claims")],
    ]))
    await callback.answer()


@router.callback_query(F.data.regexp(r"^adv_(ok|no)_[0-9]+_[0-9]+$"))
async def adm_claim_decide(callback: CallbackQuery):
    if not _is_admin(callback.from_user.id):
        return
    _, action, uid, day = callback.data.split("_")
    uid, day = int(uid), int(day)
    ok = action == "ok"

    conn = _db()
    try:
        cursor = conn.execute(
            "UPDATE advent_claims SET status = ?, processed_at = ? "
            "WHERE user_id = ? AND day = ? AND status = 'pending'",
            ("received" if ok else "rejected",
             datetime.now().isoformat(), uid, day))
        conn.commit()
        changed = cursor.rowcount
    finally:
        conn.close()

    if changed != 1:
        await callback.answer("Заявка уже обработана.", show_alert=True)
        return

    gift = q("SELECT * FROM advent_gifts WHERE day = ?", (day,))
    title = gift[0]["title"] if gift else "подарок"
    if ok:
        note = ""
        if gift and gift[0]["value"] and gift[0]["value"] != "-":
            note = f"\n\n{gift[0]['value']}"
        user_text = (f"🎄 Ваш подарок за окошко {day} выдан!\n"
                     f"✅ Получено\n\n🎁 {title}{note}")
    else:
        user_text = (f"🎄 Заявка на подарок за окошко {day} отклонена.\n"
                     "Если это ошибка — напишите в поддержку.")
    await _send_safe(callback.bot, uid, user_text,
                     kb([[("🎄 Открыть календарь", "adv")]]))

    await show(
        callback,
        f"{'✅ Выдано' if ok else '❌ Отклонено'}: окошко {day}, ID {uid}.",
        kb([[("📥 К заявкам", "adv_a_claims")]]))
    await callback.answer("Готово.")


# =====================================================
# АДМИН: ВЫДАЧА НОМЕРА ИЗ АДВЕНТА
# =====================================================

def pending_claim(uid, day):
    rows = q("SELECT * FROM advent_claims WHERE user_id = ? AND day = ? "
             "AND status = 'pending'", (uid, day))
    return rows[0] if rows else None


@router.callback_query(F.data.regexp(r"^adv_n_[0-9]+_[0-9]+$"))
async def adm_number_start(callback: CallbackQuery, state: FSMContext):
    if not _is_admin(callback.from_user.id):
        return
    _, _, uid, day = callback.data.split("_")
    uid, day = int(uid), int(day)

    if not pending_claim(uid, day):
        await callback.answer("Заявка уже обработана.", show_alert=True)
        return

    await state.clear()
    await state.update_data(n_uid=uid, n_day=day)
    await state.set_state(AdvStates.num_phone)
    await callback.message.answer(
        f"📱 Введите номер для пользователя {uid} (окошко {day}):")
    await callback.answer()


@router.message(AdvStates.num_phone)
async def adm_number_phone(message: Message, state: FSMContext):
    if not _is_admin(message.from_user.id):
        return
    phone = (message.text or "").strip()
    if len(phone) < 5:
        await message.answer("Введите корректный номер.")
        return

    data = await state.get_data()
    uid, day = data["n_uid"], data["n_day"]

    conn = _db()
    try:
        cursor = conn.execute(
            "UPDATE advent_claims SET status = 'received', phone = ?, "
            "processed_at = ? WHERE user_id = ? AND day = ? AND status = 'pending'",
            (phone, datetime.now().isoformat(), uid, day))
        conn.commit()
        changed = cursor.rowcount
    finally:
        conn.close()

    if changed != 1:
        await state.clear()
        await message.answer("Заявка уже обработана.")
        return

    sent = await _send_safe(
        message.bot, uid,
        f"📱 Ваш номер из адвент-календаря (окошко {day}):\n\n{phone}\n\n"
        "✅ Получено",
        kb([[("🎄 Открыть календарь", "adv")]]))
    if not sent:
        q("UPDATE advent_claims SET status = 'pending', phone = NULL "
          "WHERE user_id = ? AND day = ?", (uid, day))
        await state.clear()
        await message.answer(
            "❌ Не удалось отправить номер: пользователь заблокировал бота. "
            "Заявка осталась в ожидании.")
        return

    await state.set_state(AdvStates.num_text)
    await message.answer(
        "✅ Номер отправлен пользователю!\n\n"
        "Теперь напишите поздравление, которое получит пользователь "
        "(например: С Новым годом!):")


@router.message(AdvStates.num_text)
async def adm_number_text(message: Message, state: FSMContext):
    if not _is_admin(message.from_user.id):
        return
    text = (message.text or "").strip()
    if not text or len(text) > 1000:
        await message.answer("Отправьте поздравление текстом, до 1000 символов.")
        return

    data = await state.get_data()
    uid, day = data["n_uid"], data["n_day"]
    q("UPDATE advent_claims SET note = ? WHERE user_id = ? AND day = ?",
      (text, uid, day))
    await state.clear()

    sent = await _send_safe(message.bot, uid, f"🎄 {text}")
    await message.answer(
        f"✅ Поздравление отправлено (окошко {day}, ID {uid})." if sent
        else "❌ Не удалось отправить поздравление.",
        reply_markup=kb([[("📥 К заявкам", "adv_a_claims")]]))


# =====================================================
# АДМИН: ПОДАРКИ
# =====================================================

KIND_TITLES = {
    "balance": "💰 Начисление на баланс",
    "text": "📝 Текст / промокод / ссылка",
    "manual": "🛠 Ручная выдача по заявке",
    "number": "📱 Номер (выдаёт админ)",
}


@router.callback_query(F.data == "adv_a_gifts")
async def adm_gifts(callback: CallbackQuery, state: FSMContext):
    if not _is_admin(callback.from_user.id):
        return
    await state.clear()

    gifts = {r["day"]: r for r in q("SELECT * FROM advent_gifts")}
    b = InlineKeyboardBuilder()
    for d in range(1, DAYS + 1):
        g = gifts.get(d)
        icon = "➕" if not g else ("🎁" if g["active"] else "🔴")
        b.button(text=f"{icon}{d}", callback_data=f"adv_g_{d}")
    b.button(text="⬅️ Назад", callback_data="admin_p_4")
    b.adjust(6, 6, 6, 6, 1)

    await show(
        callback,
        f"🎁 Подарки адвента\n\nЗаполнено окошек: {len(gifts)} из {DAYS}\n"
        "➕ не задан · 🎁 активен · 🔴 скрыт\n\nВыберите окошко:",
        b.as_markup())
    await callback.answer()


async def render_gift(callback, day):
    rows = q("SELECT * FROM advent_gifts WHERE day = ?", (day,))
    claimed = q(
        "SELECT COUNT(*) c FROM advent_claims WHERE day = ? AND status = 'received'",
        (day,))[0]["c"]
    back = [("⬅️ К подаркам", "adv_a_gifts")]

    if not rows:
        await show(callback, f"🎄 Окошко {day}\n\nПодарок не задан.",
                   kb([[("➕ Задать подарок", f"adv_ge_{day}")], back]))
        return

    g = rows[0]
    value = f"{g['value']} ⭐" if g["kind"] == "balance" else (g["value"] or "—")
    text = (
        f"🎄 Окошко {day}\n\n"
        f"Название: {g['title']}\n"
        f"Тип: {KIND_TITLES.get(g['kind'], g['kind'])}\n"
        f"Содержимое: {value}\n"
        f"Статус: {'🟢 активен' if g['active'] else '🔴 скрыт'}\n"
        f"Получили: {claimed}"
    )
    await show(callback, text, kb([
        [("✏️ Изменить", f"adv_ge_{day}")],
        [("🔴 Скрыть" if g["active"] else "🟢 Показать", f"adv_gt_{day}")],
        [("🗑 Удалить", f"adv_gd_{day}")],
        back,
    ]))


@router.callback_query(F.data.regexp(r"^adv_g_[0-9]+$"))
async def adm_gift_view(callback: CallbackQuery, state: FSMContext):
    if not _is_admin(callback.from_user.id):
        return
    await state.clear()
    day = int(callback.data.split("_")[2])
    if 1 <= day <= DAYS:
        await render_gift(callback, day)
    await callback.answer()


@router.callback_query(F.data.regexp(r"^adv_g[td]_[0-9]+$"))
async def adm_gift_toggle_delete(callback: CallbackQuery):
    if not _is_admin(callback.from_user.id):
        return
    action, day = callback.data[:6], int(callback.data.split("_")[2])
    if action == "adv_gt":
        q("UPDATE advent_gifts SET active = 1 - active WHERE day = ?", (day,))
    else:
        q("DELETE FROM advent_gifts WHERE day = ?", (day,))
    await render_gift(callback, day)
    await callback.answer("Готово.")


@router.callback_query(F.data.regexp(r"^adv_ge_[0-9]+$"))
async def adm_gift_edit(callback: CallbackQuery, state: FSMContext):
    if not _is_admin(callback.from_user.id):
        return
    await state.clear()
    day = int(callback.data.split("_")[2])
    await show(callback, f"Что получит пользователь в окошке {day}?", kb([
        [(KIND_TITLES["balance"], f"adv_gk_{day}_balance")],
        [(KIND_TITLES["text"], f"adv_gk_{day}_text")],
        [(KIND_TITLES["manual"], f"adv_gk_{day}_manual")],
        [(KIND_TITLES["number"], f"adv_gk_{day}_number")],
        [("⬅️ Назад", f"adv_g_{day}")],
    ]))
    await callback.answer()


@router.callback_query(F.data.regexp(r"^adv_gk_[0-9]+_(balance|text|manual|number)$"))
async def adm_gift_kind(callback: CallbackQuery, state: FSMContext):
    if not _is_admin(callback.from_user.id):
        return
    _, _, day, kind = callback.data.split("_")
    await state.clear()
    await state.update_data(gift_day=int(day), gift_kind=kind)
    await state.set_state(AdvStates.title)
    await callback.message.answer(
        "Введите название подарка — это увидит пользователь.\n"
        "Например: Скидка 10 ⭐ или Бонус на баланс")
    await callback.answer()


async def _save_gift(message, state, day, kind, title, value):
    q("""
        INSERT INTO advent_gifts (day, kind, title, value, active)
        VALUES (?, ?, ?, ?, 1)
        ON CONFLICT(day) DO UPDATE SET
            kind = excluded.kind, title = excluded.title,
            value = excluded.value, active = 1
    """, (day, kind, title, value))

    await state.clear()
    await message.answer(
        f"✅ Подарок для окошка {day} сохранён.",
        reply_markup=kb([[("🎁 К подарку", f"adv_g_{day}")],
                         [("⬅️ К подаркам", "adv_a_gifts")]]))


@router.message(AdvStates.title)
async def adm_gift_title(message: Message, state: FSMContext):
    if not _is_admin(message.from_user.id):
        return
    text = (message.text or "").strip()
    if not text or len(text) > 100:
        await message.answer("Введите название текстом, до 100 символов.")
        return

    data = await state.get_data()
    if data["gift_kind"] == "number":
        await _save_gift(message, state, data["gift_day"], "number", text, "-")
        return
    await state.update_data(gift_title=text)
    await state.set_state(AdvStates.value)

    prompts = {
        "balance": "Введите сумму в Stars, которая зачислится на баланс (число):",
        "text": "Введите текст подарка: промокод, ссылку или сообщение.\n"
                "Пользователь увидит его после получения:",
        "manual": "Введите пояснение для пользователя, которое придёт после выдачи.\n"
                  "Если не нужно — отправьте «-»:",
    }
    await message.answer(prompts[data["gift_kind"]])


@router.message(AdvStates.value)
async def adm_gift_value(message: Message, state: FSMContext):
    if not _is_admin(message.from_user.id):
        return
    text = (message.text or "").strip()
    data = await state.get_data()
    kind, day = data["gift_kind"], data["gift_day"]

    if kind == "balance":
        if not text.isdecimal() or not 1 <= int(text) <= 100000:
            await message.answer("Введите число от 1 до 100000.")
            return
        value = str(int(text))
    else:
        if not text:
            await message.answer("Отправьте текст.")
            return
        value = text[:1000]

    await _save_gift(message, state, day, kind, data["gift_title"], value)


# =====================================================
# АДМИН: УЧАСТНИКИ
# =====================================================

@router.callback_query(F.data.regexp(r"^adv_a_users_[0-9]+$"))
async def adm_participants(callback: CallbackQuery, state: FSMContext):
    if not _is_admin(callback.from_user.id):
        return
    await state.clear()

    total = q("SELECT COUNT(DISTINCT user_id) c FROM advent_claims")[0]["c"]
    page, pages = paginate(total, int(callback.data.split("_")[3]))
    offset = (page - 1) * PAGE

    rows = q("""
        SELECT c.user_id, u.full_name, u.username,
               SUM(c.status = 'received') got,
               SUM(c.status = 'pending') pend
        FROM advent_claims c LEFT JOIN users u ON u.user_id = c.user_id
        GROUP BY c.user_id
        ORDER BY got DESC, MAX(c.created_at) DESC
        LIMIT ? OFFSET ?
    """, (PAGE, offset))

    lines = []
    for i, r in enumerate(rows, offset + 1):
        pend = f", на проверке: {r['pend']}" if r["pend"] else ""
        lines.append(
            f"{i}. {person(r) if r['full_name'] or r['username'] else 'Без имени'}\n"
            f"    ID {r['user_id']} · получено {r['got']}/{DAYS}{pend}")

    text = (f"👥 Участники адвента — {total}\nСтраница {page}/{pages}\n\n"
            + ("\n\n".join(lines) or "Пока никто не участвует."))
    await show(callback, text, pager("adv_a_users_", page, pages, "admin_p_4"))
    await callback.answer()


# =====================================================
# АДМИН: НАСТРОЙКИ
# =====================================================

async def render_settings(callback):
    on, dated = enabled(), by_date()
    text = (
        "⚙️ Настройки адвента\n\n"
        f"Статус: {'🟢 запущен' if on else '🔴 выключен'}\n"
        f"Открытие окошек: {'по датам' if dated else 'все сразу'}\n"
        f"Дата 1-го окошка: {start_date():%d.%m.%Y}\n\n"
        f"Текст напоминания:\n{get_set('advent_remind')}"
    )
    await show(callback, text, kb([
        [("🔴 Выключить" if on else "🟢 Запустить", "adv_s_enabled")],
        [("📅 По датам ✅" if dated else "📅 Все сразу ✅", "adv_s_date")],
        [("🗓 Изменить дату старта", "adv_s_start")],
        [("✏️ Изменить текст напоминания", "adv_s_remind")],
        [("💳 Цены доступа к адвенту", "adv_a_prices")],
        [("⬅️ Назад", "admin_p_4")],
    ]))


@router.callback_query(F.data == "adv_a_prices")
async def adv_admin_prices(callback: CallbackQuery):
    if not _is_admin(callback.from_user.id):
        return
    text = (
        "💳 Цены доступа к адвенту\n\n"
        f"2 окошка: {advent_tier_price(2)} ⭐\n"
        f"5 окошек: {advent_tier_price(5)} ⭐\n"
        f"6 окошек: {advent_tier_price(6)} ⭐\n"
        f"Все 24 окошка: {advent_tier_price(24)} ⭐\n\n"
        "Выберите тариф, цену которого нужно изменить:"
    )
    await show(callback, text, kb([
        [("✏️ 2 окошка", "adv_price_edit_2")],
        [("✏️ 5 окошек", "adv_price_edit_5")],
        [("✏️ 6 окошек", "adv_price_edit_6")],
        [("✏️ Все 24 окошка", "adv_price_edit_24")],
        [("⬅️ К настройкам адвента", "adv_a_set")],
    ]))
    await callback.answer()


@router.callback_query(F.data.regexp(r"^adv_price_edit_(2|5|6|24)$"))
async def adv_admin_price_edit(callback: CallbackQuery, state: FSMContext):
    if not _is_admin(callback.from_user.id):
        return
    days = int(callback.data.rsplit("_", 1)[1])
    await state.update_data(advent_price_days=days)
    await state.set_state(AdvStates.access_price)
    await callback.message.answer(
        f"Введите новую цену в Stars для доступа к {days} окошкам:")
    await callback.answer()


@router.message(AdvStates.access_price)
async def adv_admin_price_save(message: Message, state: FSMContext):
    if not _is_admin(message.from_user.id):
        return
    if not message.text or not message.text.isdigit() or not 1 <= int(message.text) <= 100000:
        await message.answer("Введите целое число от 1 до 100000.")
        return
    data = await state.get_data()
    days = int(data["advent_price_days"])
    put_set(ADVENT_TIERS[days], int(message.text))
    await state.clear()
    await message.answer(
        f"✅ Цена доступа к {days} окошкам изменена: {int(message.text)} ⭐",
        reply_markup=kb([[("💳 К ценам адвента", "adv_a_prices")],
                         [("⚙️ К настройкам адвента", "adv_a_set")]]))


@router.callback_query(F.data == "adv_a_set")
async def adm_settings(callback: CallbackQuery, state: FSMContext):
    if not _is_admin(callback.from_user.id):
        return
    await state.clear()
    await render_settings(callback)
    await callback.answer()


@router.callback_query(F.data.regexp(r"^adv_s_(enabled|date)$"))
async def adm_settings_toggle(callback: CallbackQuery):
    if not _is_admin(callback.from_user.id):
        return
    if callback.data == "adv_s_enabled":
        put_set("advent_enabled", "0" if enabled() else "1")
    else:
        put_set("advent_by_date", "0" if by_date() else "1")
    await render_settings(callback)
    await callback.answer("Сохранено.")


@router.callback_query(F.data == "adv_s_start")
async def adm_start_ask(callback: CallbackQuery, state: FSMContext):
    if not _is_admin(callback.from_user.id):
        return
    await state.set_state(AdvStates.start)
    await callback.message.answer(
        "Введите дату, когда открывается 1-е окошко.\n"
        "Формат: 01.12.2026")
    await callback.answer()


@router.message(AdvStates.start)
async def adm_start_save(message: Message, state: FSMContext):
    if not _is_admin(message.from_user.id):
        return
    text = (message.text or "").strip()
    parsed = None
    for fmt in ("%d.%m.%Y", "%Y-%m-%d"):
        try:
            parsed = datetime.strptime(text, fmt).date()
            break
        except ValueError:
            pass
    if not parsed:
        await message.answer("Не получилось прочитать дату. Пример: 01.12.2026")
        return

    put_set("advent_start", parsed.isoformat())
    await state.clear()
    await message.answer(
        f"✅ Дата старта: {parsed:%d.%m.%Y}",
        reply_markup=kb([[("⚙️ К настройкам", "adv_a_set")]]))


@router.callback_query(F.data == "adv_s_remind")
async def adm_remind_text_ask(callback: CallbackQuery, state: FSMContext):
    if not _is_admin(callback.from_user.id):
        return
    await state.set_state(AdvStates.remind_text)
    await callback.message.answer("Введите новый текст напоминания (до 500 символов):")
    await callback.answer()


@router.message(AdvStates.remind_text)
async def adm_remind_text_save(message: Message, state: FSMContext):
    if not _is_admin(message.from_user.id):
        return
    text = (message.text or "").strip()
    if not text or len(text) > 500:
        await message.answer("Введите текст, до 500 символов.")
        return
    put_set("advent_remind", text)
    await state.clear()
    await message.answer(
        "✅ Текст напоминания сохранён.",
        reply_markup=kb([[("🔔 К напоминаниям", "adv_a_remind")],
                         [("⚙️ К настройкам", "adv_a_set")]]))


# =====================================================
# АДМИН: НАПОМИНАНИЯ УЧАСТНИКАМ
# =====================================================

BASE_TARGETS = "SELECT u.user_id FROM users u WHERE u.notify = 1 AND u.blocked = 0"
PARTICIPANTS = " AND u.user_id IN (SELECT user_id FROM advent_claims)"

MODE_TITLES = {
    "today": "тем, кто не открыл сегодняшнее окошко",
    "part": "всем участникам адвента",
    "all": "всем пользователям",
}


def remind_targets(mode):
    if mode == "all":
        rows = q(BASE_TARGETS)
    elif mode == "part":
        rows = q(BASE_TARGETS + PARTICIPANTS)
    else:
        day = current_day()
        if day is None:
            return []
        rows = q(
            BASE_TARGETS + PARTICIPANTS +
            " AND u.user_id NOT IN (SELECT user_id FROM advent_claims "
            "WHERE day = ? AND status IN ('received', 'pending'))", (day,))
    return [r["user_id"] for r in rows]


@router.callback_query(F.data == "adv_a_remind")
async def adm_remind(callback: CallbackQuery, state: FSMContext):
    if not _is_admin(callback.from_user.id):
        return
    await state.clear()

    day = current_day()
    day_info = (f"Сегодня окошко №{day}" if day
                else "Сегодня вне периода календаря")
    text = (
        "🔔 Напоминания адвента\n\n"
        f"{day_info}\n\n"
        f"Текст:\n{get_set('advent_remind')}\n\n"
        "Кому отправить? Получат только те, у кого включены уведомления."
    )
    await show(callback, text, kb([
        [(f"👤 Не открыли сегодняшнее ({len(remind_targets('today'))})", "adv_r_today")],
        [(f"🎄 Всем участникам ({len(remind_targets('part'))})", "adv_r_part")],
        [(f"📣 Всем пользователям ({len(remind_targets('all'))})", "adv_r_all")],
        [("✏️ Изменить текст", "adv_s_remind")],
        [("⬅️ Назад", "admin_p_4")],
    ]))
    await callback.answer()


@router.callback_query(F.data.regexp(r"^adv_r_(today|part|all)$"))
async def adm_remind_confirm(callback: CallbackQuery):
    if not _is_admin(callback.from_user.id):
        return
    mode = callback.data.split("_")[2]
    count = len(remind_targets(mode))
    if count == 0:
        await callback.answer("Некому отправлять.", show_alert=True)
        return

    await show(
        callback,
        f"Отправить напоминание {MODE_TITLES[mode]}?\n"
        f"Получателей: {count}\n\n{get_set('advent_remind')}",
        kb([[("✅ Отправить", f"adv_rgo_{mode}")],
            [("❌ Отмена", "adv_a_remind")]]))
    await callback.answer()


async def _remind_job(bot, users, text, report):
    markup = kb([[("🎄 Открыть календарь", "adv")]])
    ok = 0
    for uid in users:
        ok += await _send_safe(bot, uid, text, markup)
        await asyncio.sleep(0.05)
    try:
        await report(f"✅ Напоминания отправлены: доставлено {ok} из {len(users)}.")
    except Exception:
        logging.exception("Не удалось отправить отчёт о напоминаниях")


@router.callback_query(F.data.regexp(r"^adv_rgo_(today|part|all)$"))
async def adm_remind_go(callback: CallbackQuery):
    if not _is_admin(callback.from_user.id):
        return
    mode = callback.data.split("_")[2]
    users = remind_targets(mode)
    if not users:
        await callback.answer("Некому отправлять.", show_alert=True)
        return

    await show(callback, f"⏳ Отправляю напоминания: {len(users)} получателей.",
               kb([[("⬅️ К напоминаниям", "adv_a_remind")]]))
    await callback.answer()

    task = asyncio.create_task(_remind_job(
        callback.bot, users, get_set("advent_remind"), callback.message.answer))
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


# =====================================================
# ЗАПУСК
# =====================================================

async def main():
    if not BOT_TOKEN:
        raise RuntimeError(
            "Не задан BOT_TOKEN. Добавьте его в переменные окружения."
        )

    init_db()
    setup_advent()

    bot = Bot(token=BOT_TOKEN)
    dp = Dispatcher()
    dp.message.outer_middleware(track_user)
    dp.callback_query.outer_middleware(track_user)
    dp.include_router(router)

    logging.info("Бот запущен.")

    try:
        await dp.start_polling(bot)
    finally:
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
