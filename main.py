
import asyncio
import logging
import os
import sqlite3
from datetime import datetime

from aiogram import Bot, Dispatcher, F, Router
from aiogram.filters import CommandStart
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


# =====================================================
# НАСТРОЙКИ
# =====================================================

BOT_TOKEN = os.getenv("BOT_TOKEN", "")
ADMIN_IDS = {7021717575}

CHANNEL = "@NumberShop_Official"
CHANNEL_LINK = "https://t.me/NumberShop_Official"

DB_NAME = "shop.db"

logging.basicConfig(level=logging.INFO)
router = Router()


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


class UserStates(StatesGroup):
    support_message = State()
    promo_input = State()


# =====================================================
# БАЗА ДАННЫХ
# =====================================================

def db():
    conn = sqlite3.connect(DB_NAME, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=30000")
    return conn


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

    # Миграция старой базы: добавляем stock, если его ещё нет.
    columns = [
        row["name"]
        for row in conn.execute(
            "PRAGMA table_info(shop_countries)"
        ).fetchall()
    ]

    if "stock" not in columns:
        conn.execute(
            "ALTER TABLE shop_countries ADD COLUMN stock INTEGER DEFAULT 0"
        )

    conn.commit()
    conn.close()


# =====================================================
# ОБЩИЕ ФУНКЦИИ
# =====================================================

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


def stars(amount):
    return f"{amount} ⭐"


def main_keyboard(user_id):
    builder = InlineKeyboardBuilder()

    builder.button(text="🛍 Каталог", callback_data="catalog")
    builder.button(text="📦 Мои заказы", callback_data="my_orders")
    builder.button(text="🎟 Промокод", callback_data="promo")
    builder.button(text="💬 Поддержка", callback_data="support")
    builder.button(text="📢 Наш канал", url=CHANNEL_LINK)

    if is_admin(user_id):
        builder.button(
            text="⚙️ Админ-панель",
            callback_data="admin"
        )

    builder.adjust(2, 2, 1, 1)
    return builder.as_markup()


def back_keyboard():
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(
                text="⬅️ Назад",
                callback_data="home"
            )
        ]
    ])


def admin_keyboard():
    builder = InlineKeyboardBuilder()

    builder.button(text="📦 Заказы", callback_data="admin_orders")
    builder.button(text="🌍 Страны", callback_data="admin_countries")
    builder.button(text="➕ Добавить страну", callback_data="country_add")
    builder.button(text="💰 Изменить цену", callback_data="price_edit")
    builder.button(text="🎟 Промокоды", callback_data="admin_promos")
    builder.button(text="📊 Статистика", callback_data="stats")
    builder.button(text="⬅️ Назад", callback_data="home")

    builder.adjust(2, 1, 2, 1, 1)
    return builder.as_markup()


async def check_subscription(bot, user_id):
    try:
        member = await bot.get_chat_member(CHANNEL, user_id)
        return member.status in (
            "member",
            "administrator",
            "creator"
        )
    except Exception:
        return False


# =====================================================
# СТАРТ
# =====================================================

@router.message(CommandStart())
async def start(message: Message, state: FSMContext):
    await state.clear()

    if not await check_subscription(
        message.bot,
        message.from_user.id
    ):
        keyboard = InlineKeyboardMarkup(inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="📢 Подписаться",
                    url=CHANNEL_LINK
                )
            ],
            [
                InlineKeyboardButton(
                    text="✅ Проверить подписку",
                    callback_data="check_sub"
                )
            ]
        ])

        await message.answer(
            "Для использования магазина подпишитесь на наш канал:",
            reply_markup=keyboard
        )
        return

    await message.answer(
        "👋 Добро пожаловать в магазин!\n\nВыберите раздел:",
        reply_markup=main_keyboard(message.from_user.id)
    )


@router.callback_query(F.data == "check_sub")
async def check_sub_callback(callback: CallbackQuery):
    if await check_subscription(
        callback.bot,
        callback.from_user.id
    ):
        await callback.message.edit_text(
            "✅ Подписка подтверждена!\n\nГлавное меню:",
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

    if not await check_subscription(
        callback.bot,
        callback.from_user.id
    ):
        await callback.message.edit_text(
            "Сначала подпишитесь на канал:",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [
                    InlineKeyboardButton(
                        text="📢 Подписаться",
                        url=CHANNEL_LINK
                    )
                ],
                [
                    InlineKeyboardButton(
                        text="✅ Проверить",
                        callback_data="check_sub"
                    )
                ]
            ])
        )
        return

    await callback.message.edit_text(
        "🏠 Главное меню:",
        reply_markup=main_keyboard(callback.from_user.id)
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
            text=(
                f'{country["flag"]} {country["name"]} — '
                f'{stars(country["price"])} | '
                f'{country["stock"]} шт.'
            ),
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
        await callback.answer(
            "Страна недоступна.",
            show_alert=True
        )
        return

    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(
                text="⭐ Купить",
                callback_data=f"buy_{country_id}"
            )
        ],
        [
            InlineKeyboardButton(
                text="⬅️ Назад",
                callback_data="catalog"
            )
        ]
    ])

    await callback.message.edit_text(
        f'{country["flag"]} {country["name"]}\n\n'
        f'Цена: {stars(country["price"])}\n'
        f'В наличии: {country["stock"]} шт.',
        reply_markup=keyboard
    )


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

    if not promo:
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
        f"Скидка: {stars(promo['discount'])}",
        reply_markup=main_keyboard(message.from_user.id)
    )


# =====================================================
# ПОКУПКА
# =====================================================

@router.callback_query(F.data.regexp(r"^buy_[0-9]+$"))
async def buy_country(callback: CallbackQuery):
    country_id = int(callback.data.split("_")[1])
    conn = db()

    country = conn.execute("""
        SELECT * FROM shop_countries
        WHERE id = ? AND active = 1
    """, (country_id,)).fetchone()

    if not country:
        conn.close()
        await callback.answer("Страна недоступна.", show_alert=True)
        return

    if country["stock"] <= 0:
        conn.close()
        await callback.answer(
            "❌ Товара нет в наличии.",
            show_alert=True
        )
        return

    price = country["price"]
    promo_id = 0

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
                price = max(1, price - promo["discount"])
                promo_id = promo["id"]

    cursor = conn.execute("""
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

    order_id = cursor.lastrowid

    conn.commit()
    conn.close()

    try:
        await callback.bot.send_invoice(
            chat_id=callback.from_user.id,
            title=f'Покупка: {country["name"]}',
            description=f"Оплата заказа #{order_id}",
            payload=f"order_{order_id}_{promo_id}",
            provider_token="",
            currency="XTR",
            prices=[
                LabeledPrice(
                    label=country["name"],
                    amount=price
                )
            ]
        )

        await callback.answer()

    except Exception:
        logging.exception("Ошибка создания счёта")

        conn = db()
        conn.execute("""
            UPDATE shop_orders
            SET status = 'payment_error'
            WHERE id = ?
        """, (order_id,))
        conn.commit()
        conn.close()

        await callback.answer(
            "Не удалось создать оплату.",
            show_alert=True
        )


# =====================================================
# ПРОВЕРКА ОПЛАТЫ
# =====================================================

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
                error_message="Заказ недоступен."
            )
            return

        country = get_country(order["country_id"])

        if not country or not country["active"] or country["stock"] <= 0:
            await pre_checkout.answer(
                ok=False,
                error_message="Товар закончился."
            )
            return

        await pre_checkout.answer(ok=True)

    except Exception:
        logging.exception("Ошибка проверки оплаты")
        await pre_checkout.answer(
            ok=False,
            error_message="Ошибка заказа."
        )


# =====================================================
# УСПЕШНАЯ ОПЛАТА
# =====================================================

@router.message(F.successful_payment)
async def successful_payment(message: Message):
    payment = message.successful_payment

    try:
        parts = payment.invoice_payload.split("_")
        order_id = int(parts[1])
        promo_id = int(parts[2])
    except Exception:
        await message.answer(
            "Оплата получена. Напишите в поддержку, чтобы проверить заказ."
        )
        return

    conn = db()

    try:
        conn.execute("BEGIN IMMEDIATE")

        order = conn.execute("""
            SELECT * FROM shop_orders
            WHERE id = ?
        """, (order_id,)).fetchone()

        if (
            not order
            or order["user_id"] != message.from_user.id
            or order["status"] != "pending_payment"
        ):
            conn.rollback()
            conn.close()

            await message.answer(
                "Оплата получена, но заказ уже обработан. "
                "Обратитесь в поддержку."
            )
            return

        # Уменьшаем остаток только после успешной оплаты.
        updated = conn.execute("""
            UPDATE shop_countries
            SET stock = stock - 1
            WHERE id = ? AND stock > 0
        """, (order["country_id"],))

        if updated.rowcount == 0:
            conn.execute("""
                UPDATE shop_orders
                SET status = 'paid_stock_issue',
                    charge_id = ?
                WHERE id = ?
            """, (
                payment.telegram_payment_charge_id,
                order_id
            ))

            conn.commit()
            conn.close()

            await message.answer(
                "Оплата получена, но товар закончился. "
                "Администратор должен проверить ваш заказ."
            )

            for admin_id in ADMIN_IDS:
                await message.bot.send_message(
                    admin_id,
                    f"⚠️ Оплаченный заказ #{order_id} не удалось "
                    "обеспечить остатком товара. Проверьте его вручную."
                )
            return

        conn.execute("""
            UPDATE shop_orders
            SET status = 'paid_waiting_number',
                charge_id = ?
            WHERE id = ?
        """, (
            payment.telegram_payment_charge_id,
            order_id
        ))

        if promo_id:
            promo = conn.execute("""
                SELECT * FROM promo_codes
                WHERE id = ? AND active = 1
            """, (promo_id,)).fetchone()

            if promo:
                try:
                    conn.execute("""
                        INSERT INTO promo_uses
                        (promo_id, user_id, order_id)
                        VALUES (?, ?, ?)
                    """, (
                        promo_id,
                        message.from_user.id,
                        order_id
                    ))

                    conn.execute("""
                        UPDATE promo_codes
                        SET used = used + 1
                        WHERE id = ?
                    """, (promo_id,))

                except sqlite3.IntegrityError:
                    pass

        conn.execute("""
            DELETE FROM user_discounts
            WHERE user_id = ?
        """, (message.from_user.id,))

        conn.commit()

    except Exception:
        conn.rollback()
        logging.exception("Ошибка обработки оплаты")
        await message.answer(
            "Оплата получена, но возникла ошибка обработки. "
            "Обратитесь в поддержку."
        )
        return

    finally:
        conn.close()

    await message.answer(
        f"✅ Оплата получена!\n\n"
        f"Заказ: #{order_id}\n"
        "Администратор скоро отправит вам номер."
    )

    for admin_id in ADMIN_IDS:
        try:
            await message.bot.send_message(
                admin_id,
                f"💰 НОВЫЙ ОПЛАЧЕННЫЙ ЗАКАЗ\n\n"
                f"Заказ: #{order_id}\n"
                f"Покупатель: {message.from_user.full_name}\n"
                f"ID: {message.from_user.id}\n"
                f"Страна: {order['country_name']}\n"
                f"Сумма: {stars(order['price'])}",
                reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                    [
                        InlineKeyboardButton(
                            text="📦 Открыть заказ",
                            callback_data=f"order_view_{order_id}"
                        )
                    ]
                ])
            )
        except Exception:
            logging.exception("Не удалось уведомить администратора")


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

    await callback.message.edit_text(
        text,
        reply_markup=builder.as_markup()
    )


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

    await callback.message.edit_text(
        text,
        reply_markup=back_keyboard()
    )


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
        INSERT INTO support_messages
        (user_id, message, created_at)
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
                    [
                        InlineKeyboardButton(
                            text="✉️ Ответить",
                            callback_data=f"support_reply_{ticket_id}"
                        )
                    ]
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
    ticket = conn.execute("""
        SELECT * FROM support_messages
        WHERE id = ?
    """, (ticket_id,)).fetchone()
    conn.close()

    if not ticket:
        await callback.answer("Обращение не найдено.", show_alert=True)
        return

    await state.update_data(
        support_user_id=ticket["user_id"]
    )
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
# АДМИН-ПАНЕЛЬ
# =====================================================

@router.callback_query(F.data == "admin")
async def admin_panel(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        return

    await callback.message.edit_text(
        "⚙️ Админ-панель:",
        reply_markup=admin_keyboard()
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
            reply_markup=admin_keyboard()
        )
        return

    builder = InlineKeyboardBuilder()

    for order in orders:
        builder.button(
            text=(
                f'#{order["id"]} | '
                f'{order["country_name"]} | '
                f'{order["status"]}'
            ),
            callback_data=f'order_view_{order["id"]}'
        )

    builder.button(text="⬅️ Назад", callback_data="admin")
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
        f'Статус: {order["status"]}\n'
        f'Номер: {order["phone"] or "Ещё не выдан"}\n'
        f'Сообщение: {order["custom_text"] or "Не отправлено"}\n'
        f'Дата: {order["created_at"]}'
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

    if order["status"] not in (
        "cancelled",
        "completed",
        "paid_stock_issue"
    ):
        builder.button(
            text="❌ Отменить заказ",
            callback_data=f"cancel_{order_id}"
        )

    builder.button(
        text="⬅️ Все заказы",
        callback_data="admin_orders"
    )
    builder.adjust(1)

    await callback.message.edit_text(
        text,
        reply_markup=builder.as_markup()
    )


# =====================================================
# ВЫДАЧА НОМЕРА ПОСЛЕ ПОКУПКИ
# =====================================================

@router.callback_query(F.data.regexp(r"^deliver_[0-9]+$"))
async def deliver_start(callback: CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id):
        return

    order_id = int(callback.data.split("_")[1])
    order = get_order(order_id)

    if not order or order["status"] != "paid_waiting_number":
        await callback.answer(
            "Заказ уже обработан.",
            show_alert=True
        )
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

    if not message.text or len(message.text.strip()) < 5:
        await message.answer("Введите корректный номер.")
        return

    data = await state.get_data()
    order_id = data["deliver_order_id"]
    phone = message.text.strip()

    conn = db()

    order = conn.execute("""
        SELECT * FROM shop_orders
        WHERE id = ?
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
            f"📱 Ваш номер по заказу #{order_id}:\n\n{phone}"
        )
    except Exception:
        await message.answer(
            "Не удалось отправить номер покупателю."
        )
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

    order = conn.execute("""
        SELECT * FROM shop_orders
        WHERE id = ?
    """, (order_id,)).fetchone()

    if not order or order["status"] != "delivered":
        conn.close()
        await state.clear()
        await message.answer("Заказ не найден или уже закрыт.")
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
            f"✅ Сообщение отправлено по заказу #{order_id}."
        )

    except Exception:
        await message.answer(
            "Не удалось отправить сообщение покупателю."
        )

    await state.clear()


# =====================================================
# ОТМЕНА ЗАКАЗА
# =====================================================

@router.callback_query(F.data.regexp(r"^cancel_[0-9]+$"))
async def cancel_order(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        return

    order_id = int(callback.data.split("_")[1])

    conn = db()

    order = conn.execute("""
        SELECT * FROM shop_orders
        WHERE id = ?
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
        UPDATE shop_orders
        SET status = 'cancelled'
        WHERE id = ?
    """, (order_id,))

    conn.commit()
    conn.close()

    try:
        await callback.bot.send_message(
            order["user_id"],
            f"❌ Заказ #{order_id} отменён администратором.\n"
            "Если у вас есть вопросы, напишите в поддержку."
        )
    except Exception:
        pass

    await callback.answer("Заказ отменён.")

    await callback.message.edit_text(
        f"❌ Заказ #{order_id} отменён.",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="⬅️ Все заказы",
                    callback_data="admin_orders"
                )
            ]
        ])
    )


# =====================================================
# ЗАВЕРШЕНИЕ ЗАКАЗА
# =====================================================

@router.callback_query(F.data.regexp(r"^complete_[0-9]+$"))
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

    await callback.message.edit_text(
        f"✅ Заказ #{order_id} завершён.",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="⬅️ Все заказы",
                    callback_data="admin_orders"
                )
            ]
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

    await callback.message.answer(
        "🌍 Введите название страны:"
    )


@router.message(AdminStates.country_name)
async def country_add_name(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return

    if not message.text:
        await message.answer("Введите название текстом.")
        return

    await state.update_data(
        country_name=message.text.strip()
    )

    await state.set_state(AdminStates.country_flag)

    await message.answer(
        "🏳️ Введите флаг страны:"
    )


@router.message(AdminStates.country_flag)
async def country_add_flag(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return

    if not message.text:
        await message.answer("Введите флаг.")
        return

    await state.update_data(
        country_flag=message.text.strip()
    )

    await state.set_state(AdminStates.country_price)

    await message.answer(
        "💰 Введите цену в Telegram Stars.\n"
        "Например: 100"
    )


@router.message(AdminStates.country_price)
async def country_add_price(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return

    if (
        not message.text
        or not message.text.isdigit()
        or int(message.text) < 1
    ):
        await message.answer("Введите цену числом, например 100.")
        return

    await state.update_data(
        country_price=int(message.text)
    )

    await state.set_state(AdminStates.country_stock)

    await message.answer(
        "📦 Сколько товара есть в наличии?\n"
        "Например: 1 или 100"
    )


@router.message(AdminStates.country_stock)
async def country_add_stock(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return

    if (
        not message.text
        or not message.text.isdigit()
        or int(message.text) < 1
    ):
        await message.answer(
            "Введите количество числом, например 50."
        )
        return

    data = await state.get_data()
    stock = int(message.text)

    conn = db()

    conn.execute("""
        INSERT INTO shop_countries
        (name, flag, price, active, stock)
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
        "✅ Страна добавлена в каталог!\n\n"
        f'{data["country_flag"]} {data["country_name"]}\n'
        f'Цена: {stars(data["country_price"])}\n'
        f'В наличии: {stock} шт.',
        reply_markup=admin_keyboard()
    )


# =====================================================
# УПРАВЛЕНИЕ СТРАНАМИ
# =====================================================

@router.callback_query(F.data == "admin_countries")
async def admin_countries(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        return

    conn = db()

    countries = conn.execute("""
        SELECT * FROM shop_countries
        ORDER BY id DESC
    """).fetchall()

    conn.close()

    builder = InlineKeyboardBuilder()

    for country in countries:
        status = "🟢" if country["active"] else "🔴"

        builder.button(
            text=(
                f'{status} {country["flag"]} '
                f'{country["name"]} | '
                f'{country["stock"]} шт.'
            ),
            callback_data=f'country_manage_{country["id"]}'
        )

    builder.button(text="⬅️ Назад", callback_data="admin")
    builder.adjust(1)

    await callback.message.edit_text(
        "🌍 Управление странами:",
        reply_markup=builder.as_markup()
    )


@router.callback_query(
    F.data.regexp(r"^country_manage_[0-9]+$")
)
async def country_manage(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        return

    country_id = int(callback.data.split("_")[2])
    country = get_country(country_id)

    if not country:
        await callback.answer("Страна не найдена.", show_alert=True)
        return

    builder = InlineKeyboardBuilder()

    builder.button(
        text="🔴 Отключить страну",
        callback_data=f"country_disable_{country_id}"
    )

    builder.button(
        text="🟢 Включить страну",
        callback_data=f"country_enable_{country_id}"
    )

    builder.button(
        text="📦 Изменить наличие",
        callback_data=f"stock_edit_{country_id}"
    )

    builder.button(
        text="⬅️ Назад",
        callback_data="admin_countries"
    )

    builder.adjust(1)

    await callback.message.edit_text(
        f'{country["flag"]} {country["name"]}\n\n'
        f'Цена: {stars(country["price"])}\n'
        f'В наличии: {country["stock"]}\n'
        f'Активна: {"Да" if country["active"] else "Нет"}',
        reply_markup=builder.as_markup()
    )


@router.callback_query(
    F.data.regexp(r"^country_disable_[0-9]+$")
)
async def country_disable(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        return

    country_id = int(callback.data.split("_")[2])

    conn = db()
    conn.execute("""
        UPDATE shop_countries
        SET active = 0
        WHERE id = ?
    """, (country_id,))
    conn.commit()
    conn.close()

    await callback.answer("Страна отключена.")
    await admin_countries(callback)


@router.callback_query(
    F.data.regexp(r"^country_enable_[0-9]+$")
)
async def country_enable(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        return

    country_id = int(callback.data.split("_")[2])

    conn = db()
    conn.execute("""
        UPDATE shop_countries
        SET active = 1
        WHERE id = ?
    """, (country_id,))
    conn.commit()
    conn.close()

    await callback.answer("Страна включена.")
    await admin_countries(callback)


# =====================================================
# ИЗМЕНЕНИЕ НАЛИЧИЯ
# =====================================================

@router.callback_query(
    F.data.regexp(r"^stock_edit_[0-9]+$")
)
async def stock_edit_start(callback: CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id):
        return

    country_id = int(callback.data.split("_")[2])

    await state.update_data(stock_country_id=country_id)
    await state.set_state(AdminStates.country_stock)

    await callback.message.answer(
        "Введите новое количество товара:"
    )


# =====================================================
# ИЗМЕНЕНИЕ ЦЕНЫ
# =====================================================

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
            callback_data=f'edit_price_{country["id"]}'
        )

    builder.button(text="⬅️ Назад", callback_data="admin")
    builder.adjust(1)

    await callback.message.edit_text(
        "Выберите страну для изменения цены:",
        reply_markup=builder.as_markup()
    )


@router.callback_query(
    F.data.regexp(r"^edit_price_[0-9]+$")
)
async def price_edit_country(callback: CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id):
        return

    country_id = int(callback.data.split("_")[2])

    await state.update_data(
        edit_country_id=country_id
    )

    await state.set_state(AdminStates.edit_price)

    await callback.message.answer(
        "Введите новую цену в Stars:"
    )


@router.message(AdminStates.edit_price)
async def price_edit_finish(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return

    if (
        not message.text
        or not message.text.isdigit()
        or int(message.text) < 1
    ):
        await message.answer("Введите положительное число.")
        return

    data = await state.get_data()

    conn = db()

    conn.execute("""
        UPDATE shop_countries
        SET price = ?
        WHERE id = ?
    """, (
        int(message.text),
        data["edit_country_id"]
    ))

    conn.commit()
    conn.close()

    await state.clear()

    await message.answer(
        "✅ Цена изменена!",
        reply_markup=admin_keyboard()
    )


# =====================================================
# ПРОМОКОДЫ АДМИНА
# =====================================================

@router.callback_query(F.data == "admin_promos")
async def admin_promos(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        return

    conn = db()

    promos = conn.execute("""
        SELECT * FROM promo_codes
        ORDER BY id DESC
    """).fetchall()

    conn.close()

    builder = InlineKeyboardBuilder()

    for promo in promos:
        status = "🟢" if promo["active"] else "🔴"

        builder.button(
            text=(
                f'{status} {promo["code"]} | '
                f'-{promo["discount"]} ⭐ | '
                f'{promo["used"]}/{promo["max_uses"]}'
            ),
            callback_data=f'promo_delete_{promo["id"]}'
        )

    builder.button(
        text="➕ Создать промокод",
        callback_data="promo_create"
    )

    builder.button(
        text="⬅️ Назад",
        callback_data="admin"
    )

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

    await callback.message.answer(
        "Введите название промокода:"
    )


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

    await message.answer(
        "Введите скидку в Stars:"
    )


@router.message(AdminStates.promo_discount)
async def promo_create_discount(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return

    if (
        not message.text
        or not message.text.isdigit()
        or int(message.text) < 1
    ):
        await message.answer("Введите положительное число.")
        return

    await state.update_data(
        promo_discount=int(message.text)
    )

    await state.set_state(AdminStates.promo_limit)

    await message.answer(
        "Введите максимальное количество активаций:"
    )


@router.message(AdminStates.promo_limit)
async def promo_create_limit(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return

    if (
        not message.text
        or not message.text.isdigit()
        or int(message.text) < 1
    ):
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
        await state.clear()
        await message.answer(
            "❌ Такой промокод уже существует."
        )
        return

    conn.close()
    await state.clear()

    await message.answer(
        "✅ Промокод создан!",
        reply_markup=admin_keyboard()
    )


@router.callback_query(
    F.data.regexp(r"^promo_delete_[0-9]+$")
)
async def promo_delete(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        return

    promo_id = int(callback.data.split("_")[2])

    conn = db()

    conn.execute("""
        UPDATE promo_codes
        SET active = 0
        WHERE id = ?
    """, (promo_id,))

    conn.commit()
    conn.close()

    await callback.answer("Промокод отключён.")
    await admin_promos(callback)


# =====================================================
# СТАТИСТИКА
# =====================================================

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
        WHERE status IN (
            'paid_waiting_number',
            'delivered',
            'completed'
        )
    """).fetchone()[0]

    revenue = conn.execute("""
        SELECT COALESCE(SUM(price), 0)
        FROM shop_orders
        WHERE status IN (
            'paid_waiting_number',
            'delivered',
            'completed'
        )
    """).fetchone()[0]

    stock = conn.execute("""
        SELECT COALESCE(SUM(stock), 0)
        FROM shop_countries
        WHERE active = 1
    """).fetchone()[0]

    conn.close()

    await callback.message.edit_text(
        "📊 Статистика магазина\n\n"
        f"Всего заказов: {total}\n"
        f"Оплачено заказов: {paid}\n"
        f"Сумма оплаченных заказов: {stars(revenue)}\n"
        f"Товаров в наличии: {stock}",
        reply_markup=admin_keyboard()
    )


# =====================================================
# ОБРАБОТЧИК ИЗМЕНЕНИЯ КОЛИЧЕСТВА
# =====================================================

@router.message(AdminStates.country_stock)
async def country_stock_handler(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return

    if (
        not message.text
        or not message.text.isdigit()
        or int(message.text) < 0
    ):
        await message.answer(
            "Введите количество числом. Можно указать 0."
        )
        return

    data = await state.get_data()
    stock = int(message.text)

    # Если это создание страны, country_name уже находится в состоянии.
    if "country_name" in data:
        conn = db()

        conn.execute("""
            INSERT INTO shop_countries
            (name, flag, price, active, stock)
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
            reply_markup=admin_keyboard()
        )
        return

    # Если это изменение количества существующей страны.
    country_id = data.get("stock_country_id")

    if country_id:
        conn = db()

        conn.execute("""
            UPDATE shop_countries
            SET stock = ?
            WHERE id = ?
        """, (stock, country_id))

        conn.commit()
        conn.close()

        await state.clear()

        await message.answer(
            f"✅ Остаток изменён: {stock} шт.",
            reply_markup=admin_keyboard()
        )
        return

    await state.clear()
    await message.answer(
        "Не удалось определить страну. Попробуйте снова.",
        reply_markup=admin_keyboard()
    )


# =====================================================
# ЗАПУСК
# =====================================================

async def main():
    if not BOT_TOKEN:
        raise RuntimeError(
            "Не задан BOT_TOKEN. Добавьте его в переменные окружения."
        )

    init_db()

    bot = Bot(token=BOT_TOKEN)
    dp = Dispatcher()

    dp.include_router(router)

    logging.info("Бот запущен.")

    try:
        await dp.start_polling(bot)
    finally:
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
