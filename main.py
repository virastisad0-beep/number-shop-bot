import asyncio
import os
import sqlite3
from datetime import datetime, timezone

from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command, CommandStart
from aiogram.types import (
    Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton,
    LabeledPrice, PreCheckoutQuery
)
from aiogram.utils.keyboard import InlineKeyboardBuilder
from dotenv import load_dotenv

load_dotenv()
BOT_TOKEN = os.getenv("BOT_TOKEN", "")
ADMIN_ID = int(os.getenv("ADMIN_ID", "0"))
DB_PATH = os.getenv("DB_PATH", "shop.db")

# Demo catalogue: replace with real, authorized SIM/eSIM products from a provider.
# This starter intentionally does not sell Telegram verification/activation codes.
PRODUCTS = {
    "canada": {"country": "🇨🇦 Канада", "name": "SIM/eSIM-план Канада", "price": 50, "stock": 0},
    "usa": {"country": "🇺🇸 США", "name": "SIM/eSIM-план США", "price": 50, "stock": 0},
    "brazil": {"country": "🇧🇷 Бразилия", "name": "SIM/eSIM-план Бразилия", "price": 50, "stock": 0},
    "india": {"country": "🇮🇳 Индия", "name": "SIM/eSIM-план Индия", "price": 40, "stock": 0},
}

bot = Bot(BOT_TOKEN)
dp = Dispatcher()


def db():
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    return con


def init_db():
    with db() as con:
        con.execute("""CREATE TABLE IF NOT EXISTS orders (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            username TEXT,
            product_key TEXT NOT NULL,
            product_name TEXT NOT NULL,
            price INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'paid',
            telegram_charge_id TEXT,
            created_at TEXT NOT NULL
        )""")


def is_admin(user_id: int) -> bool:
    return ADMIN_ID != 0 and user_id == ADMIN_ID


def catalog_keyboard():
    kb = InlineKeyboardBuilder()
    for key, item in PRODUCTS.items():
        kb.button(
            text=f"{item['country']} — {item['price']} ⭐",
            callback_data=f"product:{key}"
        )
    kb.adjust(1)
    return kb.as_markup()


def main_keyboard():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🛍 Каталог", callback_data="catalog")],
        [InlineKeyboardButton(text="📦 Мои заказы", callback_data="orders")],
        [InlineKeyboardButton(text="👨‍💻 Поддержка", url="https://t.me/gempip")]
    ])


@dp.message(CommandStart())
async def start(message: Message):
    await message.answer(
        "🟣 <b>NUMBER SHOP</b>\n\n"
        "Магазин легальных SIM/eSIM-планов для личной связи.\n"
        "Выбери раздел ниже:",
        reply_markup=main_keyboard(),
        parse_mode="HTML"
    )


@dp.callback_query(F.data == "catalog")
async def catalog(call: CallbackQuery):
    await call.message.edit_text(
        "🌍 <b>Каталог SIM/eSIM-планов</b>\n"
        "Наличие и цены указаны в карточках. Оплата — Telegram Stars.",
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
    if item["stock"] <= 0:
        await call.answer("Пока нет в наличии", show_alert=True)
        return

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=f"Оплатить {item['price']} ⭐", callback_data=f"buy:{key}")],
        [InlineKeyboardButton(text="⬅️ Назад", callback_data="catalog")]
    ])
    await call.message.edit_text(
        f"{item['country']}\n<b>{item['name']}</b>\n"
        f"Цена: <b>{item['price']} ⭐</b>\n"
        "Предназначено для обычной мобильной связи. Не для получения кодов входа в сторонние аккаунты.",
        reply_markup=kb,
        parse_mode="HTML"
    )
    await call.answer()


@dp.callback_query(F.data.startswith("buy:"))
async def buy(call: CallbackQuery):
    key = call.data.split(":", 1)[1]
    item = PRODUCTS.get(key)
    if not item or item["stock"] <= 0:
        await call.answer("Товар сейчас недоступен", show_alert=True)
        return

    await bot.send_invoice(
        chat_id=call.from_user.id,
        title=item["name"],
        description="Легальный SIM/eSIM-план для личной мобильной связи.",
        payload=f"sim_esim:{key}:{call.from_user.id}",
        provider_token="",
        currency="XTR",
        prices=[LabeledPrice(label=item["name"], amount=item["price"])],
        start_parameter=f"order_{key}"
    )
    await call.answer()


@dp.pre_checkout_query()
async def pre_checkout(query: PreCheckoutQuery):
    parts = query.invoice_payload.split(":")
    key = parts[1] if len(parts) == 3 else ""
    item = PRODUCTS.get(key)
    if not item or item["stock"] <= 0:
        await query.answer(ok=False, error_message="Товар закончился. Выберите другой.")
        return
    await query.answer(ok=True)


@dp.message(F.successful_payment)
async def successful_payment(message: Message):
    payment = message.successful_payment
    parts = payment.invoice_payload.split(":")
    key = parts[1] if len(parts) == 3 else ""
    item = PRODUCTS.get(key)
    if not item:
        await message.answer("Платёж получен, но заказ требует проверки. Напиши в поддержку.")
        return

    with db() as con:
        cur = con.execute(
            """INSERT INTO orders
            (user_id, username, product_key, product_name, price, status, telegram_charge_id, created_at)
            VALUES (?, ?, ?, ?, ?, 'paid', ?, ?)""",
            (
                message.from_user.id,
                message.from_user.username or "",
                key,
                item["name"],
                payment.total_amount,
                payment.telegram_payment_charge_id,
                datetime.now(timezone.utc).isoformat()
            )
        )
        order_id = cur.lastrowid
        con.execute("UPDATE orders SET status='paid — ожидает выдачи' WHERE id=?", (order_id,))

    await message.answer(
        f"✅ Оплата получена!\nНомер заказа: <b>#{order_id}</b>\n"
        "Заказ ожидает обработки поставщиком. Это не код подтверждения Telegram.",
        parse_mode="HTML"
    )
    if ADMIN_ID:
        await bot.send_message(
            ADMIN_ID,
            f"🛒 Новый оплаченный заказ #{order_id}\n"
            f"Товар: {item['name']}\nЦена: {payment.total_amount} ⭐\n"
            f"Покупатель: {message.from_user.id} (@{message.from_user.username or 'нет'})"
        )


@dp.callback_query(F.data == "orders")
async def orders(call: CallbackQuery):
    with db() as con:
        rows = con.execute(
            "SELECT id, product_name, price, status, created_at FROM orders "
            "WHERE user_id=? ORDER BY id DESC LIMIT 10",
            (call.from_user.id,)
        ).fetchall()
    if not rows:
        text = "У тебя пока нет заказов."
    else:
        text = "📦 <b>Твои последние заказы</b>\n\n"
        for row in rows:
            text += f"#{row['id']} — {row['product_name']}\n{row['price']} ⭐ · {row['status']}\n\n"
    await call.message.edit_text(text, reply_markup=main_keyboard(), parse_mode="HTML")
    await call.answer()


@dp.callback_query(F.data == "help")
async def help_callback(call: CallbackQuery):
    await call.message.edit_text(
        "ℹ️ <b>Поддержка</b>\n"
        "Если возник вопрос по заказу, напиши администратору магазина.\n"
        "Покупай только SIM/eSIM у легальных поставщиков. Не передавай никому коды входа.",
        reply_markup=main_keyboard(),
        parse_mode="HTML"
    )
    await call.answer()


@dp.message(Command("admin"))
async def admin_help(message: Message):
    if not is_admin(message.from_user.id):
        return
    await message.answer(
        "🔐 <b>Команды администратора</b>\n"
        "/stock canada 5 — установить остаток\n"
        "/price canada 50 — установить цену в Stars\n"
        "/orders — последние 20 заказов\n"
        "/deliver 12 Текст с инструкцией по активации SIM/eSIM — отметить заказ выданным",
        parse_mode="HTML"
    )


@dp.message(Command("stock"))
async def set_stock(message: Message):
    if not is_admin(message.from_user.id):
        return
    args = (message.text or "").split()
    if len(args) != 3 or args[1] not in PRODUCTS or not args[2].isdigit():
        await message.answer("Формат: /stock canada 5")
        return
    PRODUCTS[args[1]]["stock"] = int(args[2])
    await message.answer(f"Остаток {args[1]}: {args[2]}")


@dp.message(Command("price"))
async def set_price(message: Message):
    if not is_admin(message.from_user.id):
        return
    args = (message.text or "").split()
    if len(args) != 3 or args[1] not in PRODUCTS or not args[2].isdigit() or int(args[2]) < 1:
        await message.answer("Формат: /price canada 50")
        return
    PRODUCTS[args[1]]["price"] = int(args[2])
    await message.answer(f"Цена {args[1]}: {args[2]} ⭐")


@dp.message(Command("orders"))
async def admin_orders(message: Message):
    if not is_admin(message.from_user.id):
        return
    with db() as con:
        rows = con.execute("SELECT id, user_id, product_name, price, status FROM orders ORDER BY id DESC LIMIT 20").fetchall()
    if not rows:
        await message.answer("Заказов пока нет.")
        return
    text = "📋 <b>Последние заказы</b>\n\n"
    for row in rows:
        text += f"#{row['id']} | user {row['user_id']} | {row['product_name']} | {row['price']}⭐ | {row['status']}\n"
    await message.answer(text, parse_mode="HTML")


@dp.message(Command("deliver"))
async def deliver(message: Message):
    if not is_admin(message.from_user.id):
        return
    parts = (message.text or "").split(maxsplit=2)
    if len(parts) < 3 or not parts[1].isdigit():
        await message.answer("Формат: /deliver 12 Инструкция по активации")
        return
    order_id = int(parts[1])
    delivery_text = parts[2]
    with db() as con:
        row = con.execute("SELECT user_id FROM orders WHERE id=?", (order_id,)).fetchone()
        if not row:
            await message.answer("Заказ не найден.")
            return
        con.execute("UPDATE orders SET status='выдан' WHERE id=?", (order_id,))
    await bot.send_message(
        row["user_id"],
        f"📬 Информация по заказу #{order_id}:\n\n{delivery_text}\n\n"
        "Не отправляй коды подтверждения и пароли другим людям."
    )
    await message.answer(f"Заказ #{order_id} отмечен как выданный.")


async def main():
    if not BOT_TOKEN:
        raise RuntimeError("Укажи BOT_TOKEN в файле .env")
    if ADMIN_ID == 0:
        raise RuntimeError("Укажи свой ADMIN_ID в файле .env")
    init_db()
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
