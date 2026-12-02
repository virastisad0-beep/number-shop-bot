
import asyncio
import logging
import os
import sqlite3
from datetime import datetime

from aiogram import Bot, Dispatcher, F, Router
from aiogram.filters import CommandStart, Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    Message,
    CallbackQuery,
    InlineKeyboardMarkup,
    InlineKeyboardButton,
    LabeledPrice,
    PreCheckoutQuery,
)
from aiogram.utils.keyboard import InlineKeyboardBuilder


# ==================================================
# НАСТРОЙКИ
# ==================================================

BOT_TOKEN = os.getenv("BOT_TOKEN", "")
ADMIN_IDS = {7021717575}
CHANNEL = "@NumberShop_Official"
CHANNEL_LINK = "https://t.me/NumberShop_Official"
DB_NAME = "shop.db"

logging.basicConfig(level=logging.INFO)

router = Router()


# ==================================================
# СОСТОЯНИЯ
# ==================================================

class UserStates(StatesGroup):
    support_message = State()
    promo_input = State()


class AdminStates(StatesGroup):
    country_name = State()
    country_flag = State()
    country_price = State()

    number_phone = State()
    price_edit = State()

    delivery_phone = State()
    delivery_text = State()

    support_reply = State()

    promo_code = State()
    promo_discount = State()
    promo_limit = State()


# ==================================================
# БАЗА ДАННЫХ
# ==================================================

def db():
    conn = sqlite3.connect(DB_NAME)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    conn = db()
    cur = conn.cursor()

    cur.execute("""
    CREATE TABLE IF NOT EXISTS shop_countries (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL,
        flag TEXT DEFAULT '🌍',
        price INTEGER NOT NULL,
        active INTEGER DEFAULT 1
    )
    """)

    cur.execute("""
    CREATE TABLE IF NOT EXISTS shop_numbers (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        country_id INTEGER NOT NULL,
        phone TEXT NOT NULL,
        status TEXT DEFAULT 'available',
        order_id INTEGER,
        reserved_at TEXT
    )
    """)

    cur.execute("""
    CREATE TABLE IF NOT EXISTS shop_orders (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        country_id INTEGER,
        country_name TEXT,
        price INTEGER NOT NULL,
        status TEXT DEFAULT 'pending_payment',
        number_id INTEGER,
        phone TEXT,
        custom_text TEXT,
        charge_id TEXT,
        created_at TEXT
    )
    """)

    cur.execute("""
    CREATE TABLE IF NOT EXISTS promo_codes (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        code TEXT UNIQUE NOT NULL,
        discount INTEGER NOT NULL,
        max_uses INTEGER NOT NULL,
        used INTEGER DEFAULT 0,
        active INTEGER DEFAULT 1
    )
    """)

    cur.execute("""
    CREATE TABLE IF NOT EXISTS promo_uses (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        promo_id INTEGER NOT NULL,
        user_id INTEGER NOT NULL,
        order_id INTEGER NOT NULL,
        UNIQUE(promo_id, user_id)
    )
    """)

    cur.execute("""
    CREATE TABLE IF NOT EXISTS user_discounts (
        user_id INTEGER PRIMARY KEY,
        promo_id INTEGER,
        discount INTEGER DEFAULT 0
    )
    """)

    cur.execute("""
    CREATE TABLE IF NOT EXISTS support_messages (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        message TEXT NOT NULL,
        created_at TEXT
    )
    """)

    conn.commit()
    conn.close()


# ==================================================
# ВСПОМОГАТЕЛЬНЫЕ ФУНКЦИИ
# ==================================================

def is_admin(user_id):
    return user_id in ADMIN_IDS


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


def money(value):
    return f"{value} ⭐"


def main_keyboard(user_id):
    builder = InlineKeyboardBuilder()

    builder.button(text="🛍 Каталог", callback_data="catalog")
    builder.button(text="📦 Мои заказы", callback_data="my_orders")
    builder.button(text="🎟 Промокод", callback_data="promo")
    builder.button(text="💬 Поддержка", callback_data="support")
    builder.button(text="📢 Наш канал", url=CHANNEL_LINK)

    if is_admin(user_id):
        builder.button(text="⚙️ Админ-панель", callback_data="admin")

    builder.adjust(2, 2, 1, 1)
    return builder.as_markup()


def back_keyboard():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="⬅️ Назад", callback_data="home")]
    ])


def admin_keyboard():
    builder = InlineKeyboardBuilder()

    builder.button(text="📦 Заказы", callback_data="admin_orders")
    builder.button(text="🌍 Страны", callback_data="admin_countries")
    builder.button(text="➕ Добавить страну", callback_data="country_add")
    builder.button(text="➕ Добавить номер", callback_data="number_add")
    builder.button(text="💰 Изменить цену", callback_data="price_edit")
    builder.button(text="🎟 Промокоды", callback_data="admin_promos")
    builder.button(text="📊 Статистика", callback_data="stats")
    builder.button(text="⬅️ Назад", callback_data="home")

    builder.adjust(2, 2, 2, 1, 1)
    return builder.as_markup()


async def check_subscription(bot, user_id):
    try:
        member = await bot.get_chat_member(CHANNEL, user_id)
        return member.status in ("member", "administrator", "creator")
    except Exception:
        return False


# ==================================================
# СТАРТ И ГЛАВНОЕ МЕНЮ
# ==================================================

@router.message(CommandStart())
async def start(message: Message, state: FSMContext):
    await state.clear()

    subscribed = await check_subscription(
        message.bot,
        message.from_user.id
    )

    if not subscribed:
        keyboard = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(
                text="📢 Подписаться",
                url=CHANNEL_LINK
            )],
            [InlineKeyboardButton(
                text="✅ Проверить подписку",
                callback_data="check_sub"
            )]
        ])

        await message.answer(
            "Для использования магазина подпишитесь на наш канал:",
            reply_markup=keyboard
        )
        return

    await message.answer(
        "👋 Добро пожаловать в магазин!\n\n"
        "Выберите нужный раздел:",
        reply_markup=main_keyboard(message.from_user.id)
    )


@router.callback_query(F.data == "check_sub")
async def check_sub_callback(callback: CallbackQuery):
    if await check_subscription(callback.bot, callback.from_user.id):
        await callback.message.edit_text(
            "✅ Подписка подтверждена!\n\nВыберите раздел:",
            reply_markup=main_keyboard(callback.from_user.id)
        )
    else:
        await callback.answer(
            "Вы ещё не подписались на канал.",
            show_alert=True
        )


@router.callback_query(F.data == "home")
async def home(callback: CallbackQuery, state: FSMContext):
    await state.clear()

    if not await check_subscription(callback.bot, callback.from_user.id):
        await callback.message.edit_text(
            "Сначала подпишитесь на канал:",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(
                    text="📢 Подписаться",
                    url=CHANNEL_LINK
                )],
                [InlineKeyboardButton(
                    text="✅ Проверить",
                    callback_data="check_sub"
                )]
            ])
        )
        return

    await callback.message.edit_text(
        "🏠 Главное меню:",
        reply_markup=main_keyboard(callback.from_user.id)
    )


# ==================================================
# КАТАЛОГ
# ==================================================

@router.callback_query(F.data == "catalog")
async def catalog(callback: CallbackQuery):
    conn = db()
    countries = conn.execute("""
        SELECT * FROM shop_countries
        WHERE active = 1
        ORDER BY id DESC
    """).fetchall()

    builder = InlineKeyboardBuilder()

    for country in countries:
        stock = conn.execute("""
            SELECT COUNT(*) FROM shop_numbers
            WHERE country_id = ? AND status = 'available'
        """, (country["id"],)).fetchone()[0]

        builder.button(
            text=f'{country["flag"]} {country["name"]} — {money(country["price"])} | {stock} шт.',
            callback_data=f'country_{country["id"]}'
        )

    conn.close()

    builder.button(text="⬅️ Назад", callback_data="home")
    builder.adjust(1)

    await callback.message.edit_text(
        "🌍 Выберите страну:",
        reply_markup=builder.as_markup()
    )


@router.callback_query(F.data.startswith("country_"))
async def country_info(callback: CallbackQuery):
    country_id = int(callback.data.split("_")[1])
    country = get_country(country_id)

    if not country or not country["active"]:
        await callback.answer("Страна недоступна.", show_alert=True)
        return

    conn = db()
    stock = conn.execute("""
        SELECT COUNT(*) FROM shop_numbers
        WHERE country_id = ? AND status = 'available'
    """, (country_id,)).fetchone()[0]
    conn.close()

    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(
            text="⭐ Купить",
            callback_data=f"buy_{country_id}"
        )],
        [InlineKeyboardButton(
            text="⬅️ Назад",
            callback_data="catalog"
        )]
    ])

    await callback.message.edit_text(
        f'{country["flag"]} **{country["name"]}**\n\n'
        f'Цена: {money(country["price"])}\n'
        f'В наличии: {stock} шт.\n\n'
        "После оплаты администратор отправит вам номер.",
        reply_markup=keyboard,
        parse_mode="Markdown"
    )


# ==================================================
# ПРОМОКОДЫ
# ==================================================

@router.callback_query(F.data == "promo")
async def promo_start(callback: CallbackQuery, state: FSMContext):
    await state.set_state(UserStates.promo_input)

    await callback.message.edit_text(
        "🎟 Отправьте промокод сообщением:",
        reply_markup=back_keyboard()
    )


@router.message(UserStates.promo_input)
async def promo_apply(message: Message, state: FSMContext):
    code = message.text.strip().upper()

    conn = db()
    promo = conn.execute("""
        SELECT * FROM promo_codes
        WHERE code = ? AND active = 1
    """, (code,)).fetchone()

    if not promo:
        conn.close()
        await message.answer("❌ Такого промокода нет.")
        return

    if promo["used"] >= promo["max_uses"]:
        conn.close()
        await message.answer("❌ Лимит активаций промокода закончился.")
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
    """, (
        message.from_user.id,
        promo["id"],
        promo["discount"]
    ))

    conn.commit()
    conn.close()

    await state.clear()

    await message.answer(
        f"✅ Промокод активирован!\n"
        f"Скидка: {money(promo['discount'])}",
        reply_markup=main_keyboard(message.from_user.id)
    )


# ==================================================
# ПОКУПКА И ОПЛАТА TELEGRAM STARS
# ==================================================

@router.callback_query(F.data.startswith("buy_"))
async def buy_country(callback: CallbackQuery):
    country_id = int(callback.data.split("_")[1])
    country = get_country(country_id)

    if not country or not country["active"]:
        await callback.answer("Страна недоступна.", show_alert=True)
        return

    price = country["price"]
    promo_id = None

    conn = db()

    discount_row = conn.execute("""
        SELECT * FROM user_discounts
        WHERE user_id = ?
    """, (callback.from_user.id,)).fetchone()

    if discount_row:
        promo = conn.execute("""
            SELECT * FROM promo_codes
            WHERE id = ? AND active = 1
        """, (discount_row["promo_id"],)).fetchone()

        if promo and promo["used"] < promo["max_uses"]:
            already_used = conn.execute("""
                SELECT id FROM promo_uses
                WHERE promo_id = ? AND user_id = ?
            """, (promo["id"], callback.from_user.id)).fetchone()

            if not already_used:
                price = max(1, price - discount_row["discount"])
                promo_id = promo["id"]

    stock = conn.execute("""
        SELECT COUNT(*) FROM shop_numbers
        WHERE country_id = ? AND status = 'available'
    """, (country_id,)).fetchone()[0]

    if stock < 1:
        conn.close()
        await callback.answer(
            "❌ Сейчас нет номеров в наличии.",
            show_alert=True
        )
        return

    cur = conn.execute("""
        INSERT INTO shop_orders
        (user_id, country_id, country_name, price, status, created_at)
        VALUES (?, ?, ?, ?, 'pending_payment', ?)
    """, (
        callback.from_user.id,
        country_id,
        country["name"],
        price,
        datetime.now().isoformat()
    ))

    order_id = cur.lastrowid
    conn.commit()
    conn.close()

    payload = f"order_{order_id}_{promo_id or 0}"

    try:
        await callback.bot.send_invoice(
            chat_id=callback.from_user.id,
            title=f'Покупка: {country["name"]}',
            description=f'Заказ №{order_id}. Оплата товара в магазине.',
            payload=payload,
            provider_token="",
            currency="XTR",
            prices=[LabeledPrice(
                label=f'{country["name"]}',
                amount=price
            )]
        )

        await callback.answer()
    except Exception as error:
        conn = db()
        conn.execute("""
            UPDATE shop_orders
            SET status = 'payment_error'
            WHERE id = ?
        """, (order_id,))
        conn.commit()
        conn.close()

        logging.exception("Invoice error: %s", error)
        await callback.answer(
            "Не удалось создать оплату. Попробуйте позже.",
            show_alert=True
        )


@router.pre_checkout_query()
async def pre_checkout(pre_checkout: PreCheckoutQuery):
    try:
        parts = pre_checkout.invoice_payload.split("_")
        order_id = int(parts[1])

        order = get_order(order_id)

        if (
            not order
            or order["user_id"] != pre_checkout.from_user.id
            or order["status"] != "pending_payment"
        ):
            await pre_checkout.answer(
                ok=False,
                error_message="Заказ уже недоступен."
            )
            return

        await pre_checkout.answer(ok=True)

    except Exception:
        await pre_checkout.answer(
            ok=False,
            error_message="Ошибка заказа."
        )


@router.message(F.successful_payment)
async def successful_payment(message: Message):
    payment = message.successful_payment
    payload = payment.invoice_payload

    try:
        parts = payload.split("_")
        order_id = int(parts[1])
        promo_id = int(parts[2])
    except Exception:
        await message.answer("Оплата получена, но возникла ошибка заказа. Напишите в поддержку.")
        return

    conn = db()

    order = conn.execute("""
        SELECT * FROM shop_orders WHERE id = ?
    """, (order_id,)).fetchone()

    if not order or order["user_id"] != message.from_user.id:
        conn.close()
        await message.answer("Оплата получена. Обратитесь в поддержку.")
        return

    if order["status"] != "pending_payment":
        conn.close()
        await message.answer("Этот заказ уже обработан.")
        return

    conn.execute("""
        UPDATE shop_orders
        SET status = 'paid_waiting_number', charge_id = ?
        WHERE id = ?
    """, (payment.telegram_payment_charge_id, order_id))

    if promo_id:
        promo = conn.execute("""
            SELECT * FROM promo_codes WHERE id = ?
        """, (promo_id,)).fetchone()

        if promo:
            try:
                conn.execute("""
                    INSERT INTO promo_uses (promo_id, user_id, order_id)
                    VALUES (?, ?, ?)
                """, (promo_id, message.from_user.id, order_id))

                conn.execute("""
                    UPDATE promo_codes
                    SET used = used + 1
                    WHERE id = ?
                """, (promo_id,))
            except sqlite3.IntegrityError:
                pass

    conn.execute("""
        DELETE FROM user_discounts WHERE user_id = ?
    """, (message.from_user.id,))

    conn.commit()
    conn.close()

    await message.answer(
        f"✅ Оплата получена!\n\n"
        f"Номер заказа: #{order_id}\n"
        "Администратор скоро отправит вам номер."
    )

    for admin_id in ADMIN_IDS:
        try:
            await message.bot.send_message(
                admin_id,
                f"💰 **Новый оплаченный заказ!**\n\n"
                f"Заказ: #{order_id}\n"
                f"Покупатель: {message.from_user.full_name}\n"
                f"ID: `{message.from_user.id}`\n"
                f"Страна: {order['country_name']}\n"
                f"Сумма: {money(order['price'])}\n\n"
                "Откройте заказ в админ-панели.",
                parse_mode="Markdown",
                reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                    [InlineKeyboardButton(
                        text="📦 Открыть заказ",
                        callback_data=f"order_{order_id}"
                    )]
                ])
            )
        except Exception:
            logging.exception("Не удалось уведомить администратора")


# ==================================================
# МОИ ЗАКАЗЫ
# ==================================================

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
    text = "📦 **Ваши заказы:**\n\n"

    for order in orders:
        text += (
            f'Заказ #{order["id"]}\n'
            f'Страна: {order["country_name"]}\n'
            f'Цена: {money(order["price"])}\n'
            f'Статус: {order["status"]}\n\n'
        )

        builder.button(
            text=f'Заказ #{order["id"]}',
            callback_data=f"user_order_{order['id']}"
        )

    builder.button(text="⬅️ Назад", callback_data="home")
    builder.adjust(1)

    await callback.message.edit_text(
        text,
        reply_markup=builder.as_markup(),
        parse_mode="Markdown"
    )


@router.callback_query(F.data.startswith("user_order_"))
async def user_order_details(callback: CallbackQuery):
    order_id = int(callback.data.split("_")[2])
    order = get_order(order_id)

    if not order or order["user_id"] != callback.from_user.id:
        await callback.answer("Заказ не найден.", show_alert=True)
        return

    text = (
        f'📦 Заказ #{order["id"]}\n\n'
        f'Страна: {order["country_name"]}\n'
        f'Цена: {money(order["price"])}\n'
        f'Статус: {order["status"]}\n'
    )

    if order["phone"]:
        text += f'\nНомер: {order["phone"]}'

    if order["custom_text"]:
        text += f'\n\n{order["custom_text"]}'

    await callback.message.edit_text(
        text,
        reply_markup=back_keyboard()
    )


# ==================================================
# ПОДДЕРЖКА
# ==================================================

@router.callback_query(F.data == "support")
async def support_start(callback: CallbackQuery, state: FSMContext):
    await state.set_state(UserStates.support_message)

    await callback.message.edit_text(
        "💬 Напишите сообщение для поддержки.\n"
        "Ваше сообщение будет отправлено администратору.",
        reply_markup=back_keyboard()
    )


@router.message(UserStates.support_message)
async def support_send(message: Message, state: FSMContext):
    if not message.text:
        await message.answer("Отправьте текстовое сообщение.")
        return

    conn = db()
    cur = conn.execute("""
        INSERT INTO support_messages (user_id, message, created_at)
        VALUES (?, ?, ?)
    """, (
        message.from_user.id,
        message.text,
        datetime.now().isoformat()
    ))
    ticket_id = cur.lastrowid
    conn.commit()
    conn.close()

    await state.clear()

    await message.answer(
        "✅ Сообщение отправлено в поддержку.",
        reply_markup=main_keyboard(message.from_user.id)
    )

    for admin_id in ADMIN_IDS:
        await message.bot.send_message(
            admin_id,
            f"💬 **Новое сообщение в поддержку**\n\n"
            f"Обращение: #{ticket_id}\n"
            f"Пользователь: {message.from_user.full_name}\n"
            f"ID: `{message.from_user.id}`\n\n"
            f"{message.text}",
            parse_mode="Markdown",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(
                    text="✉️ Ответить",
                    callback_data=f"support_reply_{ticket_id}"
                )]
            ])
        )


@router.callback_query(F.data.startswith("support_reply_"))
async def support_reply_start(callback: CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id):
        return

    ticket_id = int(callback.data.split("_")[2])

    conn = db()
    ticket = conn.execute("""
        SELECT * FROM support_messages WHERE id = ?
    """, (ticket_id,)).fetchone()
    conn.close()

    if not ticket:
        await callback.answer("Обращение не найдено.", show_alert=True)
        return

    await state.update_data(
        support_user_id=ticket["user_id"],
        ticket_id=ticket_id
    )
    await state.set_state(AdminStates.support_reply)

    await callback.message.answer(
        f"✉️ Напишите ответ пользователю ID {ticket['user_id']}:"
    )


@router.message(AdminStates.support_reply)
async def support_reply_send(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return

    data = await state.get_data()
    user_id = data.get("support_user_id")

    if not user_id:
        await state.clear()
        return

    try:
        await message.bot.send_message(
            user_id,
            f"💬 **Ответ поддержки:**\n\n{message.text}"
        )
        await message.answer("✅ Ответ отправлен.")
    except Exception:
        await message.answer("❌ Не удалось отправить сообщение пользователю.")

    await state.clear()


# ==================================================
# АДМИН-ПАНЕЛЬ
# ==================================================

@router.callback_query(F.data == "admin")
async def admin_panel(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        return

    await callback.message.edit_text(
        "⚙️ Админ-панель:",
        reply_markup=admin_keyboard()
    )


# ==================================================
# ЗАКАЗЫ АДМИНА
# ==================================================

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
            reply_markup=admin_keyboard()
        )
        return

    builder = InlineKeyboardBuilder()

    for order in orders:
        builder.button(
            text=f'#{order["id"]} | {order["country_name"]} | {order["status"]}',
            callback_data=f'order_{order["id"]}'
        )

    builder.button(text="⬅️ Назад", callback_data="admin")
    builder.adjust(1)

    await callback.message.edit_text(
        "📦 Все заказы:",
        reply_markup=builder.as_markup()
    )


@router.callback_query(F.data.startswith("order_"))
async def admin_order_details(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        return

    order_id = int(callback.data.split("_")[1])
    order = get_order(order_id)

    if not order:
        await callback.answer("Заказ не найден.", show_alert=True)
        return

    text = (
        f'📦 **Заказ #{order["id"]}**\n\n'
        f'Пользователь: `{order["user_id"]}`\n'
        f'Страна: {order["country_name"]}\n'
        f'Цена: {money(order["price"])}\n'
        f'Статус: {order["status"]}\n'
        f'Номер: {order["phone"] or "Ещё не выдан"}\n'
        f'Текст: {order["custom_text"] or "Не отправлен"}\n'
        f'Создан: {order["created_at"]}'
    )

    builder = InlineKeyboardBuilder()

    if order["status"] == "paid_waiting_number":
        builder.button(
            text="📱 Выдать номер",
            callback_data=f"deliver_{order_id}"
        )

    if order["status"] == "delivered":
        builder.button(
            text="✅ Завершить заказ",
            callback_data=f"complete_{order_id}"
        )

    if order["status"] not in ("cancelled", "completed"):
        builder.button(
            text="❌ Отменить заказ",
            callback_data=f"cancel_{order_id}"
        )

    builder.button(text="⬅️ Все заказы", callback_data="admin_orders")
    builder.adjust(1)

    await callback.message.edit_text(
        text,
        reply_markup=builder.as_markup(),
        parse_mode="Markdown"
    )


# ==================================================
# ВЫДАЧА НОМЕРА
# ==================================================

@router.callback_query(F.data.startswith("deliver_"))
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

    await callback.message.answer(
        f"📱 Введите номер для заказа #{order_id}:"
    )


@router.message(AdminStates.delivery_phone)
async def deliver_phone(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return

    phone = message.text.strip()

    if len(phone) < 5:
        await message.answer("❌ Слишком короткий номер. Попробуйте ещё раз.")
        return

    data = await state.get_data()
    order_id = data["deliver_order_id"]

    conn = db()
    order = conn.execute("""
        SELECT * FROM shop_orders WHERE id = ?
    """, (order_id,)).fetchone()

    if not order or order["status"] != "paid_waiting_number":
        conn.close()
        await state.clear()
        await message.answer("Заказ уже обработан.")
        return

    conn.execute("""
        UPDATE shop_orders
        SET phone = ?, status = 'delivered'
        WHERE id = ?
    """, (phone, order_id))

    conn.commit()
    conn.close()

    try:
        await message.bot.send_message(
            order["user_id"],
            f"📱 Ваш номер по заказу #{order_id}:\n\n"
            f"`{phone}`",
            parse_mode="Markdown"
        )
    except Exception:
        await message.answer("Не удалось отправить номер покупателю.")
        await state.clear()
        return

    await state.clear()

    await message.answer(
        "✅ Номер отправлен покупателю.\n\n"
        "Теперь отправьте текст для финального сообщения:"
    )

    await state.update_data(deliver_order_id=order_id)
    await state.set_state(AdminStates.delivery_text)


@router.message(AdminStates.delivery_text)
async def deliver_text(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return

    data = await state.get_data()
    order_id = data["deliver_order_id"]
    custom_text = message.text.strip()

    conn = db()
    order = conn.execute("""
        SELECT * FROM shop_orders WHERE id = ?
    """, (order_id,)).fetchone()

    if not order:
        conn.close()
        await state.clear()
        await message.answer("Заказ не найден.")
        return

    conn.execute("""
        UPDATE shop_orders
        SET custom_text = ?
        WHERE id = ?
    """, (custom_text, order_id))

    conn.commit()
    conn.close()

    try:
        await message.bot.send_message(
            order["user_id"],
            "✅ Ваш заказ сделан!\n\n"
            f"{custom_text}\n\n"
            "Ждём вас ещё раз!"
        )
        await message.answer(
            f"✅ Финальное сообщение отправлено по заказу #{order_id}."
        )
    except Exception:
        await message.answer("❌ Не удалось отправить сообщение.")

    await state.clear()


# ==================================================
# ОТМЕНА И ЗАВЕРШЕНИЕ
# ==================================================

@router.callback_query(F.data.startswith("cancel_"))
async def cancel_order(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        return

    order_id = int(callback.data.split("_")[1])

    conn = db()
    order = conn.execute("""
        SELECT * FROM shop_orders WHERE id = ?
    """, (order_id,)).fetchone()

    if not order:
        conn.close()
        await callback.answer("Заказ не найден.", show_alert=True)
        return

    if order["status"] in ("cancelled", "completed"):
        conn.close()
        await callback.answer("Заказ уже закрыт.", show_alert=True)
        return

    conn.execute("""
        UPDATE shop_orders SET status = 'cancelled'
        WHERE id = ?
    """, (order_id,))

    conn.commit()
    conn.close()

    try:
        await callback.bot.send_message(
            order["user_id"],
            f"❌ Ваш заказ #{order_id} отменён администратором.\n"
            "Если у вас есть вопросы, напишите в поддержку."
        )
    except Exception:
        pass

    await callback.answer("Заказ отменён.")
    await admin_order_details(callback)


@router.callback_query(F.data.startswith("complete_"))
async def complete_order(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        return

    order_id = int(callback.data.split("_")[1])

    conn = db()
    conn.execute("""
        UPDATE shop_orders
        SET status = 'completed'
        WHERE id = ? AND status = 'delivered'
    """, (order_id,))
    conn.commit()
    conn.close()

    await callback.answer("Заказ завершён.")
    await admin_order_details(callback)


# ==================================================
# СТРАНЫ
# ==================================================

@router.callback_query(F.data == "admin_countries")
async def admin_countries(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        return

    conn = db()
    countries = conn.execute("""
        SELECT * FROM shop_countries ORDER BY id DESC
    """).fetchall()
    conn.close()

    builder = InlineKeyboardBuilder()

    for country in countries:
        status = "🟢" if country["active"] else "🔴"

        builder.button(
            text=f'{status} {country["flag"]} {country["name"]} — {money(country["price"])}',
            callback_data=f'country_manage_{country["id"]}'
        )

    builder.button(text="⬅️ Назад", callback_data="admin")
    builder.adjust(1)

    await callback.message.edit_text(
        "🌍 Управление странами:",
        reply_markup=builder.as_markup()
    )


@router.callback_query(F.data.startswith("country_manage_"))
async def country_manage(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        return

    country_id = int(callback.data.split("_")[2])
    country = get_country(country_id)

    if not country:
        await callback.answer("Страна не найдена.")
        return

    builder = InlineKeyboardBuilder()

    builder.button(
        text="🔴 Удалить / отключить",
        callback_data=f"country_delete_{country_id}"
    )
    builder.button(
        text="🟢 Включить",
        callback_data=f"country_enable_{country_id}"
    )
    builder.button(text="⬅️ Назад", callback_data="admin_countries")
    builder.adjust(1)

    await callback.message.edit_text(
        f'{country["flag"]} {country["name"]}\n'
        f'Цена: {money(country["price"])}\n'
        f'Активна: {"Да" if country["active"] else "Нет"}',
        reply_markup=builder.as_markup()
    )


@router.callback_query(F.data.startswith("country_delete_"))
async def country_delete(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        return

    country_id = int(callback.data.split("_")[2])

    conn = db()
    conn.execute("""
        UPDATE shop_countries SET active = 0
        WHERE id = ?
    """, (country_id,))
    conn.commit()
    conn.close()

    await callback.answer("Страна отключена.")
    await admin_countries(callback)


@router.callback_query(F.data.startswith("country_enable_"))
async def country_enable(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        return

    country_id = int(callback.data.split("_")[2])

    conn = db()
    conn.execute("""
        UPDATE shop_countries SET active = 1
        WHERE id = ?
    """, (country_id,))
    conn.commit()
    conn.close()

    await callback.answer("Страна включена.")
    await admin_countries(callback)


# ==================================================
# ДОБАВЛЕНИЕ СТРАНЫ
# ==================================================

@router.callback_query(F.data == "country_add")
async def country_add_start(callback: CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id):
        return

    await state.set_state(AdminStates.country_name)

    await callback.message.answer("Введите название страны:")


@router.message(AdminStates.country_name)
async def country_add_name(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return

    await state.update_data(country_name=message.text.strip())
    await state.set_state(AdminStates.country_flag)

    await message.answer("Введите флаг страны (например 🇺🇦):")


@router.message(AdminStates.country_flag)
async def country_add_flag(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return

    await state.update_data(country_flag=message.text.strip())
    await state.set_state(AdminStates.country_price)

    await message.answer("Введите цену в Telegram Stars (только число):")


@router.message(AdminStates.country_price)
async def country_add_price(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return

    if not message.text.isdigit() or int(message.text) < 1:
        await message.answer("Введите положительное целое число.")
        return

    data = await state.get_data()

    conn = db()
    conn.execute("""
        INSERT INTO shop_countries (name, flag, price, active)
        VALUES (?, ?, ?, 1)
    """, (
        data["country_name"],
        data["country_flag"],
        int(message.text)
    ))
    conn.commit()
    conn.close()

    await state.clear()
    await message.answer(
        "✅ Страна добавлена!",
        reply_markup=admin_keyboard()
    )


# ==================================================
# ДОБАВЛЕНИЕ НОМЕРА В НАЛИЧИЕ
# ==================================================

@router.callback_query(F.data == "number_add")
async def number_add_start(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        return

    conn = db()
    countries = conn.execute("""
        SELECT * FROM shop_countries WHERE active = 1
    """).fetchall()
    conn.close()

    builder = InlineKeyboardBuilder()

    for country in countries:
        builder.button(
            text=f'{country["flag"]} {country["name"]}',
            callback_data=f"number_country_{country['id']}"
        )

    builder.button(text="⬅️ Назад", callback_data="admin")
    builder.adjust(1)

    await callback.message.edit_text(
        "Выберите страну для добавления номера:",
        reply_markup=builder.as_markup()
    )


@router.callback_query(F.data.startswith("number_country_"))
async def number_country(callback: CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id):
        return

    country_id = int(callback.data.split("_")[2])
    country = get_country(country_id)

    if not country:
        await callback.answer("Страна не найдена.")
        return

    await state.update_data(number_country_id=country_id)
    await state.set_state(AdminStates.number_phone)

    await callback.message.answer(
        f'Введите номер для страны {country["name"]}:'
    )


@router.message(AdminStates.number_phone)
async def number_add_finish(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return

    phone = message.text.strip()

    if len(phone) < 5:
        await message.answer("Введите корректный номер.")
        return

    data = await state.get_data()

    conn = db()
    conn.execute("""
        INSERT INTO shop_numbers (country_id, phone, status)
        VALUES (?, ?, 'available')
    """, (data["number_country_id"], phone))
    conn.commit()
    conn.close()

    await state.clear()

    await message.answer(
        "✅ Номер добавлен в наличие!",
        reply_markup=admin_keyboard()
    )


# ==================================================
# ИЗМЕНЕНИЕ ЦЕНЫ
# ==================================================

@router.callback_query(F.data == "price_edit")
async def price_edit_start(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        return

    conn = db()
    countries = conn.execute("""
        SELECT * FROM shop_countries
    """).fetchall()
    conn.close()

    builder = InlineKeyboardBuilder()

    for country in countries:
        builder.button(
            text=f'{country["flag"]} {country["name"]}',
            callback_data=f"edit_price_{country['id']}"
        )

    builder.button(text="⬅️ Назад", callback_data="admin")
    builder.adjust(1)

    await callback.message.edit_text(
        "Выберите страну:",
        reply_markup=builder.as_markup()
    )


@router.callback_query(F.data.startswith("edit_price_"))
async def price_edit_country(callback: CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id):
        return

    country_id = int(callback.data.split("_")[2])

    await state.update_data(edit_country_id=country_id)
    await state.set_state(AdminStates.price_edit)

    await callback.message.answer("Введите новую цену в Stars:")


@router.message(AdminStates.price_edit)
async def price_edit_finish(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return

    if not message.text.isdigit() or int(message.text) < 1:
        await message.answer("Введите положительное число.")
        return

    data = await state.get_data()

    conn = db()
    conn.execute("""
        UPDATE shop_countries SET price = ?
        WHERE id = ?
    """, (int(message.text), data["edit_country_id"]))
    conn.commit()
    conn.close()

    await state.clear()

    await message.answer(
        "✅ Цена изменена!",
        reply_markup=admin_keyboard()
    )


# ==================================================
# ПРОМОКОДЫ АДМИНА
# ==================================================

@router.callback_query(F.data == "admin_promos")
async def admin_promos(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        return

    conn = db()
    promos = conn.execute("""
        SELECT * FROM promo_codes ORDER BY id DESC
    """).fetchall()
    conn.close()

    builder = InlineKeyboardBuilder()

    for promo in promos:
        builder.button(
            text=f'{promo["code"]} | -{promo["discount"]} ⭐ | {promo["used"]}/{promo["max_uses"]}',
            callback_data=f"promo_delete_{promo['id']}"
        )

    builder.button(text="➕ Создать промокод", callback_data="promo_create")
    builder.button(text="⬅️ Назад", callback_data="admin")
    builder.adjust(1)

    await callback.message.edit_text(
        "🎟 Промокоды\n\nНажмите на промокод, чтобы отключить его:",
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

    code = message.text.strip().upper()

    if not code or len(code) > 30:
        await message.answer("Код должен содержать от 1 до 30 символов.")
        return

    await state.update_data(promo_code=code)
    await state.set_state(AdminStates.promo_discount)

    await message.answer("Введите размер скидки в Stars:")


@router.message(AdminStates.promo_discount)
async def promo_create_discount(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return

    if not message.text.isdigit() or int(message.text) < 1:
        await message.answer("Введите положительное число.")
        return

    await state.update_data(promo_discount=int(message.text))
    await state.set_state(AdminStates.promo_limit)

    await message.answer("Введите максимальное количество активаций:")


@router.message(AdminStates.promo_limit)
async def promo_create_limit(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return

    if not message.text.isdigit() or int(message.text) < 1:
        await message.answer("Введите положительное число.")
        return

    data = await state.get_data()

    conn = db()

    try:
        conn.execute("""
            INSERT INTO promo_codes
            (code, discount, max_uses, used, active)
            VALUES (?, ?, ?, 0, 1)
        """, (
            data["promo_code"],
            data["promo_discount"],
            int(message.text)
        ))
        conn.commit()
    except sqlite3.IntegrityError:
        conn.close()
        await message.answer("❌ Такой промокод уже существует.")
        await state.clear()
        return

    conn.close()
    await state.clear()

    await message.answer(
        "✅ Промокод создан!",
        reply_markup=admin_keyboard()
    )


@router.callback_query(F.data.startswith("promo_delete_"))
async def promo_delete(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        return

    promo_id = int(callback.data.split("_")[2])

    conn = db()
    conn.execute("""
        UPDATE promo_codes SET active = 0
        WHERE id = ?
    """, (promo_id,))
    conn.commit()
    conn.close()

    await callback.answer("Промокод отключён.")
    await admin_promos(callback)


# ==================================================
# СТАТИСТИКА
# ==================================================

@router.callback_query(F.data == "stats")
async def stats(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        return

    conn = db()

    total = conn.execute("""
        SELECT COUNT(*) FROM shop_orders
    """).fetchone()[0]

    paid = conn.execute("""
        SELECT COUNT(*) FROM shop_orders
        WHERE status IN ('paid_waiting_number', 'delivered', 'completed')
    """).fetchone()[0]

    revenue = conn.execute("""
        SELECT COALESCE(SUM(price), 0) FROM shop_orders
        WHERE status IN ('paid_waiting_number', 'delivered', 'completed')
    """).fetchone()[0]

    available = conn.execute("""
        SELECT COUNT(*) FROM shop_numbers
        WHERE status = 'available'
    """).fetchone()[0]

    conn.close()

    await callback.message.edit_text(
        "📊 **Статистика магазина**\n\n"
        f"Всего заказов: {total}\n"
        f"Оплачено заказов: {paid}\n"
        f"Сумма оплаченных заказов: {money(revenue)}\n"
        f"Номеров в наличии: {available}",
        reply_markup=admin_keyboard(),
        parse_mode="Markdown"
    )


# ==================================================
# ЗАПУСК
# ==================================================

async def main():
    if not BOT_TOKEN:
        raise RuntimeError(
            "Не задан BOT_TOKEN в переменных окружения хостинга."
        )

    init_db()

    bot = Bot(token=BOT_TOKEN)
    dp = Dispatcher()

    dp.include_router(router)

    logging.info("Бот запускается...")

    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
