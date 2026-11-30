
import asyncio
import os
import sqlite3

from aiogram import Bot, Dispatcher, F
from aiogram.filters import CommandStart, Command
from aiogram.types import (
    Message, CallbackQuery,
    InlineKeyboardMarkup, InlineKeyboardButton
)

BOT_TOKEN = (
    os.getenv("BOT_TOKEN")
    or os.getenv("TELEGRAM_BOT_TOKEN")
    or ""
)

ADMIN_ID = int(os.getenv("ADMIN_ID", "7021717575"))

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()

db = sqlite3.connect("shop.db")
db.execute("""
CREATE TABLE IF NOT EXISTS orders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER,
    username TEXT,
    product TEXT,
    status TEXT
)
""")
db.commit()

PRODUCTS = {
    "canada": "🇨🇦 Канада",
    "usa": "🇺🇸 США",
    "brazil": "🇧🇷 Бразилия",
    "india": "🇮🇳 Индия"
}


def main_keyboard():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(
            text="🛍 Каталог",
            callback_data="catalog"
        )],
        [InlineKeyboardButton(
            text="📦 Мои заказы",
            callback_data="my_orders"
        )],
        [InlineKeyboardButton(
            text="🆘 Поддержка",
            url="https://t.me/gempip"
        )]
    ])


def catalog_keyboard():
    buttons = []
    for key, name in PRODUCTS.items():
        buttons.append([
            InlineKeyboardButton(
                text=name,
                callback_data=f"product:{key}"
            )
        ])

    buttons.append([
        InlineKeyboardButton(
            text="⬅️ Назад",
            callback_data="home"
        )
    ])
    return InlineKeyboardMarkup(inline_keyboard=buttons)


@dp.message(CommandStart())
async def start(message: Message):
    await message.answer(
        "🛍 Добро пожаловать в NUMBER SHOP!\n\n"
        "Выберите нужный раздел:",
        reply_markup=main_keyboard()
    )


@dp.callback_query(F.data == "home")
async def home(callback: CallbackQuery):
    await callback.message.edit_text(
        "🏠 Главное меню",
        reply_markup=main_keyboard()
    )
    await callback.answer()


@dp.callback_query(F.data == "catalog")
async def catalog(callback: CallbackQuery):
    await callback.message.edit_text(
        "🌍 Выберите страну:",
        reply_markup=catalog_keyboard()
    )
    await callback.answer()


@dp.callback_query(F.data.startswith("product:"))
async def product(callback: CallbackQuery):
    key = callback.data.split(":")[1]

    if key not in PRODUCTS:
        await callback.answer("Товар не найден", show_alert=True)
        return

    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(
            text="🛒 Оставить заявку",
            callback_data=f"order:{key}"
        )],
        [InlineKeyboardButton(
            text="⬅️ Назад",
            callback_data="catalog"
        )]
    ])

    await callback.message.edit_text(
        f"📦 Товар: {PRODUCTS[key]}\n\n"
        "Нажмите кнопку ниже, чтобы проверить наличие.",
        reply_markup=keyboard
    )
    await callback.answer()


@dp.callback_query(F.data.startswith("order:"))
async def order(callback: CallbackQuery):
    key = callback.data.split(":")[1]

    if key not in PRODUCTS:
        await callback.answer("Товар не найден", show_alert=True)
        return

    cursor = db.execute(
        "INSERT INTO orders (user_id, username, product, status) "
        "VALUES (?, ?, ?, ?)",
        (
            callback.from_user.id,
            callback.from_user.username or "",
            PRODUCTS[key],
            "pending"
        )
    )
    db.commit()

    order_id = cursor.lastrowid

    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(
                text="✅ Есть",
                callback_data=f"approve:{order_id}"
            ),
            InlineKeyboardButton(
                text="❌ Нет",
                callback_data=f"reject:{order_id}"
            )
        ]
    ])

    await bot.send_message(
        ADMIN_ID,
        f"🔔 Новая заявка №{order_id}\n\n"
        f"Товар: {PRODUCTS[key]}\n"
        f"Покупатель: @{callback.from_user.username or 'без username'}\n"
        f"ID: {callback.from_user.id}\n\n"
        "Есть товар в наличии?",
        reply_markup=keyboard
    )

    await callback.message.edit_text(
        "✅ Заявка отправлена!\n\n"
        "Проверяем наличие товара. "
        "Мы сообщим вам результат."
    )
    await callback.answer("Заявка создана!")


@dp.callback_query(F.data.startswith("approve:"))
async def approve(callback: CallbackQuery):
    if callback.from_user.id != ADMIN_ID:
        await callback.answer("Нет доступа", show_alert=True)
        return

    order_id = int(callback.data.split(":")[1])

    row = db.execute(
        "SELECT user_id, product, status FROM orders WHERE id=?",
        (order_id,)
    ).fetchone()

    if not row or row[2] != "pending":
        await callback.answer("Заявка уже обработана")
        return

    user_id, product_name, status = row

    db.execute(
        "UPDATE orders SET status='approved' WHERE id=?",
        (order_id,)
    )
    db.commit()

    await bot.send_message(
        user_id,
        f"✅ Товар есть в наличии!\n\n"
        f"Ваш заказ №{order_id}: {product_name}\n\n"
        "Свяжитесь с поддержкой для дальнейшего оформления."
    )

    await callback.message.edit_text(
        f"✅ Заказ №{order_id}\n"
        f"Товар: {product_name}\n"
        "Статус: есть в наличии."
    )
    await callback.answer("Подтверждено")


@dp.callback_query(F.data.startswith("reject:"))
async def reject(callback: CallbackQuery):
    if callback.from_user.id != ADMIN_ID:
        await callback.answer("Нет доступа", show_alert=True)
        return

    order_id = int(callback.data.split(":")[1])

    row = db.execute(
        "SELECT user_id, product, status FROM orders WHERE id=?",
        (order_id,)
    ).fetchone()

    if not row or row[2] != "pending":
        await callback.answer("Заявка уже обработана")
        return

    user_id, product_name, status = row

    db.execute(
        "UPDATE orders SET status='rejected' WHERE id=?",
        (order_id,)
    )
    db.commit()

    await bot.send_message(
        user_id,
        f"❌ К сожалению, товара нет в наличии:\n"
        f"{product_name}\n\n"
        "Попробуйте позже."
    )

    await callback.message.edit_text(
        f"❌ Заказ №{order_id}\n"
        f"Товар: {product_name}\n"
        "Статус: нет в наличии."
    )
    await callback.answer("Отклонено")


@dp.callback_query(F.data == "my_orders")
async def my_orders(callback: CallbackQuery):
    rows = db.execute(
        "SELECT id, product, status FROM orders "
        "WHERE user_id=? ORDER BY id DESC LIMIT 10",
        (callback.from_user.id,)
    ).fetchall()

    if not rows:
        text = "📦 У вас пока нет заказов."
    else:
        text = "📦 Ваши заказы:\n\n"
        for order_id, product_name, status in rows:
            text += (
                f"№{order_id} — {product_name}\n"
                f"Статус: {status}\n\n"
            )

    await callback.message.edit_text(
        text,
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(
                text="⬅️ Назад",
                callback_data="home"
            )]
        ])
    )
    await callback.answer()


@dp.message(Command("admin"))
async def admin(message: Message):
    if message.from_user.id != ADMIN_ID:
        return

    count = db.execute(
        "SELECT COUNT(*) FROM orders"
    ).fetchone()[0]

    await message.answer(
        f"⚙️ Админ-панель\n\n"
        f"Всего заявок: {count}\n"
        f"Ожидают проверки: "
        f"{db.execute('SELECT COUNT(*) FROM orders WHERE status=?', ('pending',)).fetchone()[0]}"
    )


async def main():
    if not BOT_TOKEN:
        raise RuntimeError("Не задан BOT_TOKEN")

    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
