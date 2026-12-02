
import asyncio
import logging
import os
import sqlite3
from datetime import datetime, timedelta, timezone

from aiogram import Bot, Dispatcher, F, Router
from aiogram.filters import CommandStart, Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    Message,
    CallbackQuery,
    PreCheckoutQuery,
    InlineKeyboardMarkup,
    InlineKeyboardButton,
    LabeledPrice,
)

# ==================================================
# НАСТРОЙКИ
# ==================================================

BOT_TOKEN = os.getenv("BOT_TOKEN", "")
ADMIN_IDS = {7021717575}
    int(x.strip())
    for x in os.getenv("ADMINS", "").split(",")
    if x.strip().isdigit()
}

SUPPORT = os.getenv("SUPPORT", "gempip")
DB_NAME = "shop.db"

logging.basicConfig(level=logging.INFO)
router = Router()


# ==================================================
# БАЗА ДАННЫХ
# ==================================================

def db_connect():
    db = sqlite3.connect(DB_NAME, timeout=20)
    db.row_factory = sqlite3.Row
    return db


def init_db():
    with db_connect() as db:
        db.executescript("""
        CREATE TABLE IF NOT EXISTS shop_countries (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            flag TEXT NOT NULL,
            price INTEGER NOT NULL,
            active INTEGER NOT NULL DEFAULT 1
        );

        CREATE TABLE IF NOT EXISTS shop_numbers (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            country_id INTEGER NOT NULL,
            phone TEXT NOT NULL UNIQUE,
            status TEXT NOT NULL DEFAULT 'free',
            order_id INTEGER,
            reserved_at TEXT
        );

        CREATE TABLE IF NOT EXISTS shop_orders (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            country_id INTEGER NOT NULL,
            country_name TEXT NOT NULL,
            price INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending',
            number_id INTEGER,
            phone TEXT DEFAULT '',
            custom_text TEXT DEFAULT '',
            charge_id TEXT DEFAULT '',
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        );

        CREATE INDEX IF NOT EXISTS idx_shop_numbers_country
        ON shop_numbers(country_id, status);

        CREATE INDEX IF NOT EXISTS idx_shop_orders_user
        ON shop_orders(user_id);
        """)


def release_old_reservations():
    """Освобождает неоплаченные номера, зарезервированные более 15 минут назад."""
    limit = (
        datetime.now(timezone.utc) - timedelta(minutes=15)
    ).isoformat()

    with db_connect() as db:
        old = db.execute("""
            SELECT id, order_id
            FROM shop_numbers
            WHERE status='reserved' AND reserved_at < ?
        """, (limit,)).fetchall()

        for item in old:
            db.execute("""
                UPDATE shop_numbers
                SET status='free', order_id=NULL, reserved_at=NULL
                WHERE id=? AND status='reserved'
            """, (item["id"],))

            if item["order_id"]:
                db.execute("""
                    UPDATE shop_orders
                    SET status='pending', number_id=NULL
                    WHERE id=? AND status='pending'
                """, (item["order_id"],))


def get_countries():
    release_old_reservations()
    with db_connect() as db:
        return db.execute("""
            SELECT c.*,
                (SELECT COUNT(*) FROM shop_numbers n
                 WHERE n.country_id=c.id AND n.status='free') AS stock
            FROM shop_countries c
            WHERE c.active=1
            ORDER BY c.id DESC
        """).fetchall()


def get_country(country_id):
    with db_connect() as db:
        return db.execute("""
            SELECT * FROM shop_countries
            WHERE id=? AND active=1
        """, (country_id,)).fetchone()


def get_order(order_id):
    with db_connect() as db:
        return db.execute(
            "SELECT * FROM shop_orders WHERE id=?",
            (order_id,)
        ).fetchone()


def create_order(user_id, country):
    with db_connect() as db:
        cur = db.execute("""
            INSERT INTO shop_orders
            (user_id, country_id, country_name, price, status)
            VALUES (?, ?, ?, ?, 'pending')
        """, (
            user_id,
            country["id"],
            country["name"],
            country["price"]
        ))
        return cur.lastrowid


def reserve_number(order_id, country_id):
    """Атомарно резервирует один свободный номер для заказа."""
    with db_connect() as db:
        db.execute("BEGIN IMMEDIATE")

        order = db.execute("""
            SELECT * FROM shop_orders WHERE id=?
        """, (order_id,)).fetchone()

        if not order or order["status"] != "pending":
            return False

        number = db.execute("""
            SELECT id FROM shop_numbers
            WHERE country_id=? AND status='free'
            ORDER BY id LIMIT 1
        """, (country_id,)).fetchone()

        if not number:
            return False

        now = datetime.now(timezone.utc).isoformat()

        changed = db.execute("""
            UPDATE shop_numbers
            SET status='reserved', order_id=?, reserved_at=?
            WHERE id=? AND status='free'
        """, (order_id, now, number["id"])).rowcount

        if changed != 1:
            return False

        db.execute("""
            UPDATE shop_orders
            SET number_id=?
            WHERE id=? AND status='pending'
        """, (number["id"], order_id))

        return True


def add_country(name, flag, price):
    with db_connect() as db:
        db.execute("""
            INSERT INTO shop_countries(name, flag, price)
            VALUES (?, ?, ?)
        """, (name, flag, price))


def add_number(country_id, phone):
    with db_connect() as db:
        db.execute("""
            INSERT INTO shop_numbers(country_id, phone)
            VALUES (?, ?)
        """, (country_id, phone))


# ==================================================
# СОСТОЯНИЯ
# ==================================================

class AdminStates(StatesGroup):
    country_name = State()
    country_flag = State()
    country_price = State()

    price_value = State()

    add_number_value = State()
    delete_number_value = State()

    deliver_number = State()
    deliver_text = State()


# ==================================================
# КЛАВИАТУРЫ
# ==================================================

def main_keyboard(user_id):
    rows = [
        [InlineKeyboardButton(
            text="🌍 Каталог",
            callback_data="catalog"
        )],
        [InlineKeyboardButton(
            text="💬 Поддержка",
            url=f"https://t.me/{SUPPORT.lstrip('@')}"
        )],
    ]

    if user_id in ADMIN_IDS:
        rows.append([
            InlineKeyboardButton(
                text="⚙️ Админ",
                callback_data="admin"
            )
        ])

    return InlineKeyboardMarkup(inline_keyboard=rows)


def admin_keyboard():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(
            text="🌍 Добавить страну",
            callback_data="country_add"
        )],
        [InlineKeyboardButton(
            text="🗑 Удалить страну",
            callback_data="country_delete"
        )],
        [InlineKeyboardButton(
            text="💰 Изменить цену",
            callback_data="country_price"
        )],
        [InlineKeyboardButton(
            text="➕ Добавить номер",
            callback_data="number_add"
        )],
        [InlineKeyboardButton(
            text="➖ Удалить номер",
            callback_data="number_delete"
        )],
        [InlineKeyboardButton(
            text="📦 Заказы",
            callback_data="orders"
        )],
        [InlineKeyboardButton(
            text="📊 Статистика",
            callback_data="stats"
        )],
        [InlineKeyboardButton(
            text="⬅️ Главное меню",
            callback_data="main_menu"
        )],
    ])


def country_keyboard(action):
    countries = get_countries()
    rows = []

    for country in countries:
        rows.append([
            InlineKeyboardButton(
                text=f"{country['flag']} {country['name']}",
                callback_data=f"{action}_{country['id']}"
            )
        ])

    rows.append([
        InlineKeyboardButton(
            text="⬅️ Назад",
            callback_data="admin"
        )
    ])

    return InlineKeyboardMarkup(inline_keyboard=rows)


# ==================================================
# ГЛАВНОЕ МЕНЮ
# ==================================================

@router.message(CommandStart())
async def start(message: Message):
    await message.answer(
        "👋 Добро пожаловать!\n\nВыберите нужный раздел:",
        reply_markup=main_keyboard(message.from_user.id)
    )


@router.callback_query(F.data == "main_menu")
async def main_menu(call: CallbackQuery, state: FSMContext):
    await state.clear()
    await call.message.answer(
        "Главное меню:",
        reply_markup=main_keyboard(call.from_user.id)
    )
    await call.answer()


@router.message(Command("admin"))
async def admin_command(message: Message, state: FSMContext):
    if message.from_user.id not in ADMIN_IDS:
        return

    await state.clear()
    await message.answer(
        "⚙️ Панель администратора",
        reply_markup=admin_keyboard()
    )


@router.callback_query(F.data == "admin")
async def admin_open(call: CallbackQuery, state: FSMContext):
    if call.from_user.id not in ADMIN_IDS:
        await call.answer("Нет доступа", show_alert=True)
        return

    await state.clear()
    await call.message.answer(
        "⚙️ Панель администратора",
        reply_markup=admin_keyboard()
    )
    await call.answer()


# ==================================================
# КАТАЛОГ
# ==================================================

@router.callback_query(F.data == "catalog")
async def catalog(call: CallbackQuery):
    countries = get_countries()

    if not countries:
        await call.message.answer("Каталог пока пуст.")
        await call.answer()
        return

    rows = []

    for country in countries:
        rows.append([
            InlineKeyboardButton(
                text=(
                    f"{country['flag']} {country['name']} — "
                    f"{country['price']} ⭐ | В наличии: {country['stock']}"
                ),
                callback_data=f"buy_{country['id']}"
            )
        ])

    rows.append([
        InlineKeyboardButton(
            text="⬅️ Назад",
            callback_data="main_menu"
        )
    ])

    await call.message.answer(
        "🌍 Выберите страну:",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows)
    )
    await call.answer()


# ==================================================
# ПОКУПКА И ОПЛАТА STARS
# ==================================================

@router.callback_query(F.data.startswith("buy_"))
async def buy_country(call: CallbackQuery, bot: Bot):
    try:
        country_id = int(call.data.split("_", 1)[1])
    except ValueError:
        await call.answer("Ошибка", show_alert=True)
        return

    country = get_country(country_id)

    if not country:
        await call.answer("Страна недоступна", show_alert=True)
        return

    with db_connect() as db:
        stock = db.execute("""
            SELECT COUNT(*) FROM shop_numbers
            WHERE country_id=? AND status='free'
        """, (country_id,)).fetchone()[0]

    if stock < 1:
        await call.answer("Сейчас нет номеров в наличии", show_alert=True)
        return

    order_id = create_order(call.from_user.id, country)

    await bot.send_invoice(
        chat_id=call.from_user.id,
        title=f"{country['flag']} {country['name']}",
        description=f"Заказ: {country['name']}",
        payload=f"shop_order:{order_id}",
        provider_token="",
        currency="XTR",
        prices=[
            LabeledPrice(
                label=country["name"],
                amount=int(country["price"])
            )
        ]
    )

    await call.answer()


@router.pre_checkout_query()
async def pre_checkout(query: PreCheckoutQuery):
    try:
        prefix, order_id_text = query.invoice_payload.split(":")
        if prefix != "shop_order":
            raise ValueError

        order_id = int(order_id_text)
        order = get_order(order_id)

        if (
            not order
            or order["user_id"] != query.from_user.id
            or order["status"] != "pending"
            or order["price"] != query.total_amount
        ):
            await query.answer(
                ok=False,
                error_message="Заказ недействителен. Откройте каталог снова."
            )
            return

        reserved = reserve_number(order_id, order["country_id"])

        if not reserved:
            await query.answer(
                ok=False,
                error_message="Номера закончились. Попробуйте позже."
            )
            return

        await query.answer(ok=True)

    except Exception:
        logging.exception("Pre-checkout error")
        await query.answer(
            ok=False,
            error_message="Не удалось проверить заказ."
        )


@router.message(F.successful_payment)
async def successful_payment(message: Message, bot: Bot):
    payment = message.successful_payment

    try:
        prefix, order_id_text = payment.invoice_payload.split(":")
        if prefix != "shop_order":
            raise ValueError
        order_id = int(order_id_text)
    except (ValueError, AttributeError):
        await message.answer(
            "Оплата получена. Напишите в поддержку для проверки заказа."
        )
        return

    with db_connect() as db:
        order = db.execute(
            "SELECT * FROM shop_orders WHERE id=?",
            (order_id,)
        ).fetchone()

        if (
            not order
            or order["user_id"] != message.from_user.id
            or order["status"] != "pending"
            or not order["number_id"]
        ):
            await message.answer(
                "Оплата получена. Заказ отправлен на проверку администратору."
            )
            for admin_id in ADMIN_IDS:
                try:
                    await bot.send_message(
                        admin_id,
                        f"⚠️ Проверь оплату заказа №{order_id} вручную."
                    )
                except Exception:
                    pass
            return

        db.execute("""
            UPDATE shop_orders
            SET status='paid', charge_id=?
            WHERE id=?
        """, (payment.telegram_payment_charge_id, order_id))

    await message.answer(
        "✅ Оплата получена!\n"
        "Ваш заказ передан администратору. Ожидайте."
    )

    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(
            text="📱 Ввести номер для заказа",
            callback_data=f"deliver_{order_id}"
        )]
    ])

    for admin_id in ADMIN_IDS:
        try:
            await bot.send_message(
                admin_id,
                f"💰 Новый оплаченный заказ №{order_id}\n\n"
                f"👤 Покупатель: {message.from_user.id}\n"
                f"🌍 Страна: {order['country_name']}\n"
                f"💳 Цена: {order['price']} ⭐\n\n"
                "Нажмите кнопку, чтобы ввести номер.",
                reply_markup=keyboard
            )
        except Exception:
            logging.exception("Admin notification error")


# ==================================================
# ДОБАВИТЬ СТРАНУ
# ==================================================

@router.callback_query(F.data == "country_add")
async def country_add(call: CallbackQuery, state: FSMContext):
    if call.from_user.id not in ADMIN_IDS:
        await call.answer("Нет доступа", show_alert=True)
        return

    await state.set_state(AdminStates.country_name)
    await call.message.answer("Введите название страны:")
    await call.answer()


@router.message(AdminStates.country_name)
async def country_name(message: Message, state: FSMContext):
    if message.from_user.id not in ADMIN_IDS:
        return

    name = (message.text or "").strip()[:60]
    if not name:
        await message.answer("Введите название страны.")
        return

    await state.update_data(country_name=name)
    await state.set_state(AdminStates.country_flag)
    await message.answer("Отправьте флаг страны, например 🇺🇦:")


@router.message(AdminStates.country_flag)
async def country_flag(message: Message, state: FSMContext):
    if message.from_user.id not in ADMIN_IDS:
        return

    flag = (message.text or "").strip()[:12]
    if not flag:
        await message.answer("Введите флаг.")
        return

    await state.update_data(country_flag=flag)
    await state.set_state(AdminStates.country_price)
    await message.answer("Введите цену в Stars (целое число):")


@router.message(AdminStates.country_price)
async def country_price(message: Message, state: FSMContext):
    if message.from_user.id not in ADMIN_IDS:
        return

    try:
        price = int((message.text or "").strip())
        if not 1 <= price <= 100000:
            raise ValueError
    except ValueError:
        await message.answer("Введите число от 1 до 100000.")
        return

    data = await state.get_data()
    add_country(data["country_name"], data["country_flag"], price)

    await state.clear()
    await message.answer(
        f"✅ Страна добавлена!\n"
        f"{data['country_flag']} {data['country_name']}\n"
        f"Цена: {price} ⭐",
        reply_markup=admin_keyboard()
    )


# ==================================================
# УДАЛИТЬ СТРАНУ
# ==================================================

@router.callback_query(F.data == "country_delete")
async def country_delete_menu(call: CallbackQuery):
    if call.from_user.id not in ADMIN_IDS:
        await call.answer("Нет доступа", show_alert=True)
        return

    await call.message.answer(
        "Выберите страну для удаления:",
        reply_markup=country_keyboard("delcountry")
    )
    await call.answer()


@router.callback_query(F.data.startswith("delcountry_"))
async def country_delete(call: CallbackQuery):
    if call.from_user.id not in ADMIN_IDS:
        await call.answer("Нет доступа", show_alert=True)
        return

    country_id = int(call.data.split("_")[1])

    with db_connect() as db:
        db.execute("""
            UPDATE shop_countries
            SET active=0
            WHERE id=?
        """, (country_id,))

    await call.message.answer(
        "✅ Страна скрыта из каталога. История заказов сохранена.",
        reply_markup=admin_keyboard()
    )
    await call.answer()


# ==================================================
# ИЗМЕНИТЬ ЦЕНУ
# ==================================================

@router.callback_query(F.data == "country_price")
async def price_menu(call: CallbackQuery):
    if call.from_user.id not in ADMIN_IDS:
        await call.answer("Нет доступа", show_alert=True)
        return

    await call.message.answer(
        "Выберите страну:",
        reply_markup=country_keyboard("pricecountry")
    )
    await call.answer()


@router.callback_query(F.data.startswith("pricecountry_"))
async def price_choose(call: CallbackQuery, state: FSMContext):
    if call.from_user.id not in ADMIN_IDS:
        await call.answer("Нет доступа", show_alert=True)
        return

    country_id = int(call.data.split("_")[1])
    country = get_country(country_id)

    if not country:
        await call.answer("Страна не найдена", show_alert=True)
        return

    await state.update_data(price_country_id=country_id)
    await state.set_state(AdminStates.price_value)
    await call.message.answer(
        f"Текущая цена: {country['price']} ⭐\n"
        "Введите новую цену:"
    )
    await call.answer()


@router.message(AdminStates.price_value)
async def price_save(message: Message, state: FSMContext):
    if message.from_user.id not in ADMIN_IDS:
        return

    try:
        price = int((message.text or "").strip())
        if not 1 <= price <= 100000:
            raise ValueError
    except ValueError:
        await message.answer("Введите число от 1 до 100000.")
        return

    data = await state.get_data()

    with db_connect() as db:
        db.execute("""
            UPDATE shop_countries
            SET price=?
            WHERE id=?
        """, (price, data["price_country_id"]))

    await state.clear()
    await message.answer(
        f"✅ Новая цена: {price} ⭐",
        reply_markup=admin_keyboard()
    )


# ==================================================
# ДОБАВИТЬ НОМЕР В НАЛИЧИЕ
# ==================================================

@router.callback_query(F.data == "number_add")
async def number_add_menu(call: CallbackQuery):
    if call.from_user.id not in ADMIN_IDS:
        await call.answer("Нет доступа", show_alert=True)
        return

    await call.message.answer(
        "Выберите страну для добавления номера:",
        reply_markup=country_keyboard("addnum")
    )
    await call.answer()


@router.callback_query(F.data.startswith("addnum_"))
async def number_add_choose(call: CallbackQuery, state: FSMContext):
    if call.from_user.id not in ADMIN_IDS:
        await call.answer("Нет доступа", show_alert=True)
        return

    country_id = int(call.data.split("_")[1])
    country = get_country(country_id)

    if not country:
        await call.answer("Страна не найдена", show_alert=True)
        return

    await state.update_data(add_number_country_id=country_id)
    await state.set_state(AdminStates.add_number_value)
    await call.message.answer(
        f"Введите номер для страны {country['name']}:"
    )
    await call.answer()


@router.message(AdminStates.add_number_value)
async def number_add_save(message: Message, state: FSMContext):
    if message.from_user.id not in ADMIN_IDS:
        return

    phone = (message.text or "").strip()

    if not phone or len(phone) > 100:
        await message.answer("Введите корректные данные номера.")
        return

    data = await state.get_data()

    try:
        add_number(data["add_number_country_id"], phone)
    except sqlite3.IntegrityError:
        await message.answer("Такой номер уже есть в базе.")
        return

    await state.clear()
    await message.answer(
        f"✅ Номер добавлен в наличие:\n{phone}",
        reply_markup=admin_keyboard()
    )


# ==================================================
# УДАЛИТЬ НОМЕР ИЗ НАЛИЧИЯ
# ==================================================

@router.callback_query(F.data == "number_delete")
async def number_delete_menu(call: CallbackQuery):
    if call.from_user.id not in ADMIN_IDS:
        await call.answer("Нет доступа", show_alert=True)
        return

    await call.message.answer(
        "Выберите страну:",
        reply_markup=country_keyboard("delnumcountry")
    )
    await call.answer()


@router.callback_query(F.data.startswith("delnumcountry_"))
async def number_delete_country(call: CallbackQuery):
    if call.from_user.id not in ADMIN_IDS:
        await call.answer("Нет доступа", show_alert=True)
        return

    country_id = int(call.data.split("_")[1])

    with db_connect() as db:
        numbers = db.execute("""
            SELECT * FROM shop_numbers
            WHERE country_id=? AND status='free'
            ORDER BY id DESC LIMIT 30
        """, (country_id,)).fetchall()

    if not numbers:
        await call.message.answer("Свободных номеров для удаления нет.")
        await call.answer()
        return

    rows = [
        [InlineKeyboardButton(
            text=f"🗑 {number['phone']}",
            callback_data=f"delnumber_{number['id']}"
        )]
        for number in numbers
    ]

    rows.append([
        InlineKeyboardButton(
            text="⬅️ Назад",
            callback_data="admin"
        )
    ])

    await call.message.answer(
        "Выберите номер для удаления:",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows)
    )
    await call.answer()


@router.callback_query(F.data.startswith("delnumber_"))
async def number_delete(call: CallbackQuery):
    if call.from_user.id not in ADMIN_IDS:
        await call.answer("Нет доступа", show_alert=True)
        return

    number_id = int(call.data.split("_")[1])

    with db_connect() as db:
        changed = db.execute("""
            DELETE FROM shop_numbers
            WHERE id=? AND status='free'
        """, (number_id,)).rowcount

    if changed:
        await call.message.answer(
            "✅ Номер удалён из наличия.",
            reply_markup=admin_keyboard()
        )
    else:
        await call.message.answer(
            "Номер уже зарезервирован или продан. Удалить его нельзя."
        )

    await call.answer()


# ==================================================
# ПОСЛЕ ОПЛАТЫ: АДМИН ВВОДИТ НОМЕР
# ==================================================

@router.callback_query(F.data.startswith("deliver_"))
async def deliver_start(call: CallbackQuery, state: FSMContext):
    if call.from_user.id not in ADMIN_IDS:
        await call.answer("Нет доступа", show_alert=True)
        return

    order_id = int(call.data.split("_")[1])
    order = get_order(order_id)

    if not order or order["status"] != "paid":
        await call.answer("Заказ не найден или уже обрабатывается.", show_alert=True)
        return

    await state.update_data(deliver_order_id=order_id)
    await state.set_state(AdminStates.deliver_number)

    await call.message.answer(
        f"Заказ №{order_id}\n\n"
        "Введите номер, который нужно отправить покупателю:"
    )
    await call.answer()


@router.message(AdminStates.deliver_number)
async def deliver_number(message: Message, state: FSMContext, bot: Bot):
    if message.from_user.id not in ADMIN_IDS:
        return

    phone = (message.text or "").strip()

    if not phone or len(phone) > 100:
        await message.answer("Введите корректный номер.")
        return

    data = await state.get_data()
    order_id = data["deliver_order_id"]
    order = get_order(order_id)

    if not order or order["status"] != "paid":
        await state.clear()
        await message.answer("Заказ уже обработан или не найден.")
        return

    with db_connect() as db:
        reserved = db.execute("""
            SELECT * FROM shop_numbers
            WHERE id=? AND order_id=? AND status='reserved'
        """, (order["number_id"], order_id)).fetchone()

    if not reserved or reserved["phone"] != phone:
        await message.answer(
            "Этот номер не совпадает с номером, зарезервированным для заказа. "
            "Проверьте ввод."
        )
        return

    try:
        await bot.send_message(
            order["user_id"],
            f"📱 Ваш номер телефона:\n\n{phone}"
        )
    except Exception:
        await message.answer(
            "Не удалось отправить сообщение покупателю. "
            "Проверьте, что он не заблокировал бота."
        )
        return

    with db_connect() as db:
        db.execute("""
            UPDATE shop_numbers
            SET status='sold'
            WHERE id=? AND order_id=? AND status='reserved'
        """, (order["number_id"], order_id))

        db.execute("""
            UPDATE shop_orders
            SET status='number_sent', phone=?
            WHERE id=?
        """, (phone, order_id))

    await state.set_state(AdminStates.deliver_text)

    await message.answer(
        "✅ Номер отправлен покупателю!\n\n"
        "Теперь напишите слово или текст для покупателя:"
    )


# ==================================================
# АДМИН ВВОДИТ ТЕКСТ ДЛЯ ПОКУПАТЕЛЯ
# ==================================================

@router.message(AdminStates.deliver_text)
async def deliver_custom_text(
    message: Message,
    state: FSMContext,
    bot: Bot
):
    if message.from_user.id not in ADMIN_IDS:
        return

    custom_text = (message.text or "").strip()

    if not custom_text or len(custom_text) > 1500:
        await message.answer("Введите текст от 1 до 1500 символов.")
        return

    data = await state.get_data()
    order_id = data["deliver_order_id"]
    order = get_order(order_id)

    if not order or order["status"] != "number_sent":
        await state.clear()
        await message.answer("Заказ не найден или уже завершён.")
        return

    final_message = (
        "✅ Ваш заказ сделан!\n\n"
        f"{custom_text}\n\n"
        "Ждём вас ещё раз!"
    )

    try:
        await bot.send_message(order["user_id"], final_message)
    except Exception:
        await message.answer(
            "Не удалось отправить текст покупателю. Попробуйте ещё раз."
        )
        return

    with db_connect() as db:
        db.execute("""
            UPDATE shop_orders
            SET status='done', custom_text=?
            WHERE id=?
        """, (custom_text, order_id))

    await state.clear()

    await message.answer(
        f"✅ Заказ №{order_id} полностью выполнен!",
        reply_markup=admin_keyboard()
    )


# ==================================================
# СПИСОК ЗАКАЗОВ
# ==================================================

@router.callback_query(F.data == "orders")
async def orders_menu(call: CallbackQuery):
    if call.from_user.id not in ADMIN_IDS:
        await call.answer("Нет доступа", show_alert=True)
        return

    with db_connect() as db:
        orders = db.execute("""
            SELECT * FROM shop_orders
            ORDER BY id DESC LIMIT 20
        """).fetchall()

    if not orders:
        await call.message.answer("Заказов пока нет.")
        await call.answer()
        return

    lines = ["📦 Последние заказы:\n"]

    for order in orders:
        lines.append(
            f"№{order['id']} | {order['country_name']} | "
            f"{order['price']} ⭐ | {order['status']}"
        )

    await call.message.answer("\n".join(lines))
    await call.answer()


# ==================================================
# СТАТИСТИКА
# ==================================================

@router.callback_query(F.data == "stats")
async def stats_menu(call: CallbackQuery):
    if call.from_user.id not in ADMIN_IDS:
        await call.answer("Нет доступа", show_alert=True)
        return

    with db_connect() as db:
        total = db.execute("""
            SELECT COUNT(*) FROM shop_orders
        """).fetchone()[0]

        paid = db.execute("""
            SELECT COUNT(*) FROM shop_orders
            WHERE status IN ('paid', 'number_sent', 'done')
        """).fetchone()[0]

        completed = db.execute("""
            SELECT COUNT(*) FROM shop_orders
            WHERE status='done'
        """).fetchone()[0]

        revenue = db.execute("""
            SELECT COALESCE(SUM(price), 0)
            FROM shop_orders
            WHERE status IN ('paid', 'number_sent', 'done')
        """).fetchone()[0]

        countries = db.execute("""
            SELECT COUNT(*) FROM shop_countries WHERE active=1
        """).fetchone()[0]

        free_numbers = db.execute("""
            SELECT COUNT(*) FROM shop_numbers WHERE status='free'
        """).fetchone()[0]

    await call.message.answer(
        "📊 Статистика\n\n"
        f"Всего заказов: {total}\n"
        f"Оплачено: {paid}\n"
        f"Выполнено: {completed}\n"
        f"Получено: {revenue} ⭐\n\n"
        f"Активных стран: {countries}\n"
        f"Свободных номеров: {free_numbers}",
        reply_markup=admin_keyboard()
    )
    await call.answer()


# ==================================================
# ЗАПУСК
# ==================================================

async def main():
    if not BOT_TOKEN:
        raise RuntimeError("Не задан BOT_TOKEN.")

    if not ADMIN_IDS:
        raise RuntimeError("Не задан ADMINS. Укажите Telegram ID администратора.")

    init_db()

    bot = Bot(BOT_TOKEN)
    dp = Dispatcher()
    dp.include_router(router)

    logging.info("Bot started")
    try:
        await dp.start_polling(bot)
    finally:
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
