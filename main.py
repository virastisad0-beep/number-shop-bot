
import asyncio
import os
import sqlite3
from datetime import datetime, timezone

from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command, CommandStart
from aiogram.types import (
    Message,
    CallbackQuery,
    InlineKeyboardMarkup,
    InlineKeyboardButton,
)
from aiogram.utils.keyboard import InlineKeyboardBuilder

BOT_TOKEN = (
    os.getenv("BOT_TOKEN")
    or os.getenv("TELEGRAM_BOT_TOKEN")
    or ""
)
ADMIN_ID = int(os.getenv("ADMIN_ID", "7021717575"))
DB_PATH = os.getenv("DB_PATH", "shop.db")

PRODUCTS = {
    "canada": {
        "country": "🇨🇦 Канада",
        "name": "SIM/eSIM-план Канада",
        "price": 50,
        "stock": 0,
    },
    "usa": {
        "country": "🇺🇸 США",
        "name": "SIM/eSIM-план США",
        "price": 50,
        "stock": 0,
    },
    "brazil": {
        "country": "🇧🇷 Бразилия",
        "name": "SIM/eSIM-план Бразилия",
        "price": 50,
        "stock": 0,
    },
    "india": {
        "country": "🇮🇳 Индия",
        "name": "SIM/eSIM-план Индия",
        "price": 40,
        "stock": 0,
    },
}

dp = Dispatcher()


def db():
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    return con


def init_db():
    with db() as con:
        con.execute("""
            CREATE TABLE IF NOT EXISTS orders (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                username TEXT,
                product_key TEXT NOT NULL,
                product_name TEXT NOT NULL,
                price INTEGER NOT NULL,
                status TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
        """)


def is_admin(user_id):
    return user_id == ADMIN_ID


def main_keyboard():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(
            text="🛍 Каталог",
            callback_data="catalog"
        )],
        [InlineKeyboardButton(
            text="📦 Мои заявки",
            callback_data="orders"
        )],
        [InlineKeyboardButton(
            text="👨‍💻 Поддержка",
            url="https://t.me/gempip"
        )],
    ])


def back_keyboard(destination="home"):
    callback = "home" if destination == "home" else "catalog"
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(
            text="⬅️ Назад",
            callback_data=callback
        )]
    ])


def catalog_keyboard():
    kb = InlineKeyboardBuilder()

    for key, item in PRODUCTS.items():
        kb.button(
            text=f"{item['country']} — {item['price']} ⭐",
            callback_data=f"product:{key}"
        )

    kb.button(
        text="⬅️ Назад",
        callback_data="home"
    )
    kb.adjust(1)
    return kb.as_markup()


@dp.message(CommandStart())
async def start(message: Message):
    await message.answer(
        "🟣 <b>NUMBER SHOP</b>\n\n"
        "Каталог обычных SIM/eSIM-планов.\n"
        "Выбери нужный раздел:",
        reply_markup=main_keyboard(),
        parse_mode="HTML"
    )


@dp.callback_query(F.data == "home")
async def home(call: CallbackQuery):
    await call.message.edit_text(
        "🟣 <b>NUMBER SHOP</b>\n\nВыбери раздел:",
        reply_markup=main_keyboard(),
        parse_mode="HTML"
    )
    await call.answer()


@dp.callback_query(F.data == "catalog")
async def catalog(call: CallbackQuery):
    await call.message.edit_text(
        "🌍 <b>Каталог</b>\n\nВыбери страну:",
        reply_markup=catalog_keyboard(),
        parse_mode="HTML"
    )
    await call.answer()


@dp.callback_query(F.data.startswith("product:"))
async def product(call: CallbackQuery):
    key = call.data.split(":", 1)[1]
    item = PRODUCTS.get(key)

    if not item:
        await call.answer("Товар не найден", show_alert=True)
        return

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(
            text="🛒 Оставить заявку",
            callback_data=f"buy:{key}"
        )],
        [InlineKeyboardButton(
            text="⬅️ Назад",
            callback_data="catalog"
        )]
    ])

    await call.message.edit_text(
        f"{item['country']}\n\n"
        f"<b>{item['name']}</b>\n"
        f"Цена: {item['price']} ⭐\n\n"
        "Наличие и возможность покупки уточняются. "
        "Заявка не является оплатой или подтверждением заказа.",
        reply_markup=kb,
        parse_mode="HTML"
    )
    await call.answer()


@dp.callback_query(F.data.startswith("buy:"))
async def buy(call: CallbackQuery):
    key = call.data.split(":", 1)[1]
    item = PRODUCTS.get(key)

    if not item:
        await call.answer("Товар не найден", show_alert=True)
        return

    with db() as con:
        cur = con.execute(
            """
            INSERT INTO orders
            (user_id, username, product_key, product_name,
             price, status, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                call.from_user.id,
                call.from_user.username or "",
                key,
                item["name"],
                item["price"],
                "ожидает проверки",
                datetime.now(timezone.utc).isoformat()
            )
        )
        order_id = cur.lastrowid

    if ADMIN_ID:
        await call.bot.send_message(
            ADMIN_ID,
            f"📥 Новая заявка #{order_id}\n"
            f"Товар: {item['name']}\n"
            f"Пользователь: {call.from_user.id}\n"
            f"Цена в каталоге: {item['price']} ⭐"
        )

    await call.message.edit_text(
        f"✅ <b>Заявка создана!</b>\n\n"
        f"Номер заявки: #{order_id}\n"
        f"Товар: {item['name']}\n\n"
        "Это не оплата и не подтверждённая покупка. "
        "Администратор должен проверить наличие.",
        reply_markup=back_keyboard("home"),
        parse_mode="HTML"
    )
    await call.answer()


@dp.callback_query(F.data == "orders")
async def orders(call: CallbackQuery):
    with db() as con:
        rows = con.execute(
            """
            SELECT id, product_name, price, status
            FROM orders
            WHERE user_id=?
            ORDER BY id DESC
            LIMIT 10
            """,
            (call.from_user.id,)
        ).fetchall()

    if not rows:
        result = "У тебя пока нет заявок."
    else:
        result = "📦 <b>Твои заявки</b>\n\n"

        for row in rows:
            result += (
                f"#{row['id']} — {row['product_name']}\n"
                f"{row['price']} ⭐ · {row['status']}\n\n"
            )

    await call.message.edit_text(
        result,
        reply_markup=back_keyboard("home"),
        parse_mode="HTML"
    )
    await call.answer()


@dp.message(Command("admin"))
async def admin_help(message: Message):
    if not is_admin(message.from_user.id):
        return

    await message.answer(
        "🔐 <b>Админ-панель</b>\n\n"
        "/stock canada 5 — изменить остаток\n"
        "/price canada 50 — изменить цену\n"
        "/orders — все последние заявки\n"
        "/home — главное меню",
        reply_markup=back_keyboard("home"),
        parse_mode="HTML"
    )


@dp.message(Command("stock"))
async def set_stock(message: Message):
    if not is_admin(message.from_user.id):
        return

    args = (message.text or "").split()

    if (
        len(args) != 3
        or args[1] not in PRODUCTS
        or not args[2].isdigit()
    ):
        await message.answer("Формат: /stock canada 5")
        return

    PRODUCTS[args[1]]["stock"] = int(args[2])
    await message.answer(
        f"Остаток {args[1]}: {args[2]}"
    )


@dp.message(Command("price"))
async def set_price(message: Message):
    if not is_admin(message.from_user.id):
        return

    args = (message.text or "").split()

    if (
        len(args) != 3
        or args[1] not in PRODUCTS
        or not args[2].isdigit()
        or int(args[2]) < 1
    ):
        await message.answer("Формат: /price canada 50")
        return

    PRODUCTS[args[1]]["price"] = int(args[2])
    await message.answer(
        f"Цена {args[1]}: {args[2]} ⭐"
    )


@dp.message(Command("orders"))
async def admin_orders(message: Message):
    if not is_admin(message.from_user.id):
        return

    with db() as con:
        rows = con.execute(
            """
            SELECT id, user_id, product_name, price, status
            FROM orders
            ORDER BY id DESC
            LIMIT 20
            """
        ).fetchall()

    if not rows:
        await message.answer("Заявок пока нет.")
        return

    result = "📋 <b>Последние заявки</b>\n\n"

    for row in rows:
        result += (
            f"#{row['id']} | user {row['user_id']} | "
            f"{row['product_name']} | {row['price']} ⭐ | "
            f"{row['status']}\n"
        )

    await message.answer(
        result,
        parse_mode="HTML"
    )


@dp.message(Command("home"))
async def home_command(message: Message):
    await message.answer(
        "🟣 <b>NUMBER SHOP</b>\n\nВыбери раздел:",
        reply_markup=main_keyboard(),
        parse_mode="HTML"
    )


async def main():
    if not BOT_TOKEN:
        raise RuntimeError("Не задан BOT_TOKEN")

    init_db()
    bot = Bot(token=BOT_TOKEN)

    try:
        await dp.start_polling(bot)
    finally:
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
