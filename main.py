
import asyncio
import os
import sqlite3
import logging

from aiogram import Bot, Dispatcher, F
from aiogram.filters import CommandStart, Command
from aiogram.types import (
    Message, CallbackQuery,
    InlineKeyboardMarkup, InlineKeyboardButton
)

BOT_TOKEN = os.getenv("BOT_TOKEN") or os.getenv("TELEGRAM_BOT_TOKEN", "")
ADMIN_ID = int(os.getenv("ADMIN_ID", "7021717575"))

logging.basicConfig(level=logging.INFO)

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()

db = sqlite3.connect("shop.db")
db.row_factory = sqlite3.Row

# Создание и обновление базы
db.execute("""
CREATE TABLE IF NOT EXISTS products (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    price INTEGER NOT NULL DEFAULT 0,
    active INTEGER NOT NULL DEFAULT 1
)
""")

db.execute("""
CREATE TABLE IF NOT EXISTS orders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    product_id INTEGER,
    product_name TEXT,
    status TEXT NOT NULL DEFAULT 'pending'
)
""")

db.execute("""
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT
)
""")

columns = [
    row["name"] for row in
    db.execute("PRAGMA table_info(orders)").fetchall()
]

if "product_id" not in columns:
    db.execute("ALTER TABLE orders ADD COLUMN product_id INTEGER")

if "product_name" not in columns:
    db.execute("ALTER TABLE orders ADD COLUMN product_name TEXT")

if "status" not in columns:
    db.execute("ALTER TABLE orders ADD COLUMN status TEXT DEFAULT 'pending'")

db.execute(
    "INSERT OR IGNORE INTO settings VALUES ('sales_open', '1')"
)

if db.execute("SELECT COUNT(*) FROM products").fetchone()[0] == 0:
    db.executemany(
        "INSERT INTO products (name, price) VALUES (?, ?)",
        [
            ("SIM/eSIM Канада", 500),
            ("SIM/eSIM США", 500),
            ("SIM/eSIM Бразилия", 450),
            ("SIM/eSIM Индия", 400)
        ]
    )

db.commit()


def sales_open():
    row = db.execute(
        "SELECT value FROM settings WHERE key='sales_open'"
    ).fetchone()
    return row["value"] == "1"


def main_menu():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🛍 Каталог", callback_data="catalog")],
        [InlineKeyboardButton(text="📦 Мои заказы", callback_data="orders")],
        [InlineKeyboardButton(text="🆘 Поддержка", url="https://t.me/gempip")]
    ])


def admin_menu():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="➕ Добавить товар", callback_data="add")],
        [InlineKeyboardButton(text="💰 Изменить цену", callback_data="prices")],
        [InlineKeyboardButton(text="🗑 Удалить товар", callback_data="delete")],
        [InlineKeyboardButton(text="📦 Заказы", callback_data="allorders")],
        [InlineKeyboardButton(text="🔒 / 🔓 Продажи", callback_data="toggle")],
        [InlineKeyboardButton(text="🏠 Главное меню", callback_data="home")]
    ])


def is_admin(user_id):
    return user_id == ADMIN_ID


@dp.message(CommandStart())
async def start(message: Message):
    await message.answer(
        "🛍 NUMBER SHOP\n\nДобро пожаловать!",
        reply_markup=main_menu()
    )


@dp.message(Command("admin"))
async def admin(message: Message):
    if not is_admin(message.from_user.id):
        return

    await message.answer(
        "⚙️ АДМИН-ПАНЕЛЬ",
        reply_markup=admin_menu()
    )


@dp.callback_query(F.data == "home")
async def home(c: CallbackQuery):
    await c.answer()
    await c.message.edit_text(
        "🛍 NUMBER SHOP",
        reply_markup=main_menu()
    )


@dp.callback_query(F.data == "catalog")
async def catalog(c: CallbackQuery):
    await c.answer()

    if not sales_open():
        await c.message.edit_text("🔒 Продажи временно закрыты.")
        return

    products = db.execute(
        "SELECT * FROM products WHERE active=1 ORDER BY id"
    ).fetchall()

    buttons = []
    for p in products:
        buttons.append([
            InlineKeyboardButton(
                text=f"{p['name']} — {p['price']} грн",
                callback_data=f"item:{p['id']}"
            )
        ])

    buttons.append([
        InlineKeyboardButton(text="⬅️ Назад", callback_data="home")
    ])

    await c.message.edit_text(
        "🌍 КАТАЛОГ",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons)
    )


@dp.callback_query(F.data.startswith("item:"))
async def item(c: CallbackQuery):
    await c.answer()

    product_id = int(c.data.split(":")[1])

    p = db.execute(
        "SELECT * FROM products WHERE id=? AND active=1",
        (product_id,)
    ).fetchone()

    if not p or not sales_open():
        await c.message.edit_text("Товар недоступен.")
        return

    await c.message.edit_text(
        f"📦 {p['name']}\n"
        f"💰 Цена: {p['price']} грн\n\n"
        "Нажмите, чтобы оставить заявку.",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(
                text="🛒 Заказать",
                callback_data=f"buy:{product_id}"
            )],
            [InlineKeyboardButton(
                text="⬅️ Назад",
                callback_data="catalog"
            )]
        ])
    )


@dp.callback_query(F.data.startswith("buy:"))
async def buy(c: CallbackQuery):
    await c.answer("Создаю заявку...")

    product_id = int(c.data.split(":")[1])

    p = db.execute(
        "SELECT * FROM products WHERE id=? AND active=1",
        (product_id,)
    ).fetchone()

    if not p or not sales_open():
        await c.message.answer("Товар сейчас недоступен.")
        return

    cur = db.execute(
        """
        INSERT INTO orders (user_id, product_id, product_name, status)
        VALUES (?, ?, ?, 'pending')
        """,
        (c.from_user.id, p["id"], p["name"])
    )
    db.commit()

    order_id = cur.lastrowid

    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(
                text="✅ Есть",
                callback_data=f"yes:{order_id}"
            ),
            InlineKeyboardButton(
                text="❌ Нет",
                callback_data=f"no:{order_id}"
            )
        ]
    ])

    try:
        await bot.send_message(
            ADMIN_ID,
            f"🔔 ЗАЯВКА №{order_id}\n\n"
            f"📦 {p['name']}\n"
            f"💰 {p['price']} грн\n"
            f"👤 ID покупателя: {c.from_user.id}",
            reply_markup=keyboard
        )
    except Exception:
        logging.exception("Не удалось отправить заявку админу")
        await c.message.answer(
            "Не удалось отправить заявку администратору. "
            "Попробуйте позже."
        )
        return

    await c.message.edit_text(
        f"✅ Заявка №{order_id} отправлена!\n"
        "Ожидайте проверки наличия."
    )


@dp.callback_query(F.data.startswith("yes:"))
async def yes(c: CallbackQuery):
    if not is_admin(c.from_user.id):
        await c.answer("Нет доступа", show_alert=True)
        return

    order_id = int(c.data.split(":")[1])

    row = db.execute(
        "SELECT * FROM orders WHERE id=?",
        (order_id,)
    ).fetchone()

    if not row or row["status"] != "pending":
        await c.answer("Заявка уже обработана")
        return

    db.execute(
        "UPDATE orders SET status='approved' WHERE id=?",
        (order_id,)
    )
    db.commit()

    await bot.send_message(
        row["user_id"],
        f"✅ Товар есть в наличии!\n"
        f"📦 {row['product_name']}\n"
        "Для оформления обратитесь в @gempip."
    )

    await c.message.edit_text(
        f"✅ Заявка №{order_id}: наличие подтверждено."
    )
    await c.answer()


@dp.callback_query(F.data.startswith("no:"))
async def no(c: CallbackQuery):
    if not is_admin(c.from_user.id):
        await c.answer("Нет доступа", show_alert=True)
        return

    order_id = int(c.data.split(":")[1])

    row = db.execute(
        "SELECT * FROM orders WHERE id=?",
        (order_id,)
    ).fetchone()

    if not row or row["status"] != "pending":
        await c.answer("Заявка уже обработана")
        return

    db.execute(
        "UPDATE orders SET status='rejected' WHERE id=?",
        (order_id,)
    )
    db.commit()

    await bot.send_message(
        row["user_id"],
        f"❌ Товара нет в наличии:\n{row['product_name']}"
    )

    await c.message.edit_text(
        f"❌ Заявка №{order_id}: товара нет."
    )
    await c.answer()


@dp.callback_query(F.data == "orders")
async def my_orders(c: CallbackQuery):
    await c.answer()

    rows = db.execute(
        "SELECT * FROM orders WHERE user_id=? ORDER BY id DESC LIMIT 10",
        (c.from_user.id,)
    ).fetchall()

    text = "📦 МОИ ЗАКАЗЫ\n\n"

    if not rows:
        text += "Заказов пока нет."
    else:
        for r in rows:
            text += (
                f"№{r['id']} — {r['product_name']}\n"
                f"Статус: {r['status']}\n\n"
            )

    await c.message.edit_text(
        text,
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="⬅️ Назад", callback_data="home")]
        ])
    )


@dp.callback_query(F.data == "toggle")
async def toggle(c: CallbackQuery):
    if not is_admin(c.from_user.id):
        await c.answer("Нет доступа", show_alert=True)
        return

    new_value = "0" if sales_open() else "1"

    db.execute(
        "UPDATE settings SET value=? WHERE key='sales_open'",
        (new_value,)
    )
    db.commit()

    await c.answer("Настройки изменены")
    await c.message.edit_text(
        f"Продажи: {'ОТКРЫТЫ' if new_value == '1' else 'ЗАКРЫТЫ'}",
        reply_markup=admin_menu()
    )


@dp.callback_query(F.data == "add")
async def add_start(c: CallbackQuery):
    if not is_admin(c.from_user.id):
        await c.answer("Нет доступа", show_alert=True)
        return

    await c.answer()
    await c.message.answer(
        "Чтобы добавить товар, отправь:\n"
        "/add Название товара | Цена\n\n"
        "Пример: /add SIM Канада | 500"
    )


@dp.message(Command("add"))
async def add_product(message: Message):
    if not is_admin(message.from_user.id):
        return

    try:
        data = message.text[4:].strip()
        name, price = data.rsplit("|", 1)

        db.execute(
            "INSERT INTO products (name, price) VALUES (?, ?)",
            (name.strip(), int(price.strip()))
        )
        db.commit()

        await message.answer("✅ Товар добавлен!")

    except Exception:
        await message.answer(
            "Формат:\n/add Название | Цена"
        )


@dp.callback_query(F.data == "prices")
async def prices(c: CallbackQuery):
    if not is_admin(c.from_user.id):
        await c.answer("Нет доступа", show_alert=True)
        return

    await c.answer()

    rows = db.execute(
        "SELECT * FROM products WHERE active=1"
    ).fetchall()

    buttons = [
        [InlineKeyboardButton(
            text=f"{p['name']} — {p['price']} грн",
            callback_data=f"price:{p['id']}"
        )]
        for p in rows
    ]

    await c.message.answer(
        "Выбери товар для изменения цены:",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons)
    )


@dp.callback_query(F.data.startswith("price:"))
async def price_select(c: CallbackQuery):
    if not is_admin(c.from_user.id):
        await c.answer("Нет доступа", show_alert=True)
        return

    await c.answer()
    product_id = int(c.data.split(":")[1])

    await c.message.answer(
        f"Отправь новую цену командой:\n"
        f"/price {product_id} 500"
    )


@dp.message(Command("price"))
async def change_price(message: Message):
    if not is_admin(message.from_user.id):
        return

    try:
        _, product_id, price = message.text.split()

        db.execute(
            "UPDATE products SET price=? WHERE id=?",
            (int(price), int(product_id))
        )
        db.commit()

        await message.answer("✅ Цена изменена!")

    except Exception:
        await message.answer(
            "Формат: /price ID ЦЕНА"
        )


@dp.callback_query(F.data == "delete")
async def delete_menu(c: CallbackQuery):
    if not is_admin(c.from_user.id):
        await c.answer("Нет доступа", show_alert=True)
        return

    await c.answer()

    rows = db.execute(
        "SELECT * FROM products WHERE active=1"
    ).fetchall()

    buttons = [
        [InlineKeyboardButton(
            text=f"🗑 {p['name']}",
            callback_data=f"del:{p['id']}"
        )]
        for p in rows
    ]

    await c.message.answer(
        "Выбери товар для удаления:",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons)
    )


@dp.callback_query(F.data.startswith("del:"))
async def delete_product(c: CallbackQuery):
    if not is_admin(c.from_user.id):
        await c.answer("Нет доступа", show_alert=True)
        return

    product_id = int(c.data.split(":")[1])

    db.execute(
        "UPDATE products SET active=0 WHERE id=?",
        (product_id,)
    )
    db.commit()

    await c.answer("Товар удалён")
    await c.message.edit_text("🗑 Товар удалён.")


@dp.callback_query(F.data == "allorders")
async def all_orders(c: CallbackQuery):
    if not is_admin(c.from_user.id):
        await c.answer("Нет доступа", show_alert=True)
        return

    await c.answer()

    rows = db.execute(
        "SELECT * FROM orders ORDER BY id DESC LIMIT 20"
    ).fetchall()

    text = "📦 ПОСЛЕДНИЕ ЗАКАЗЫ\n\n"

    if not rows:
        text += "Заказов нет."
    else:
        for r in rows:
            text += (
                f"№{r['id']} | {r['product_name']}\n"
                f"Покупатель: {r['user_id']}\n"
                f"Статус: {r['status']}\n\n"
            )

    await c.message.answer(text)


async def main():
    if not BOT_TOKEN:
        raise RuntimeError("Не задан BOT_TOKEN")

    logging.info("NUMBER SHOP запущен")

    try:
        await dp.start_polling(bot)
    finally:
        db.close()
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
