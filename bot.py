import os
import logging
import sqlite3
import html
from datetime import datetime, timezone

from dotenv import load_dotenv
from telegram import (
    Update, InlineKeyboardButton, InlineKeyboardMarkup,
)
from telegram.ext import (
    Application, CommandHandler, CallbackQueryHandler, MessageHandler,
    ConversationHandler, ContextTypes, filters,
)

load_dotenv()
TOKEN = os.getenv("BOT_TOKEN", "").strip()
ADMIN_ID = int(os.getenv("ADMIN_ID", "0"))
CARD_NUMBER = os.getenv("CARD_NUMBER", "شماره کارت هنوز تنظیم نشده")
CARD_OWNER = os.getenv("CARD_OWNER", "نام صاحب کارت")
DB_PATH = os.getenv("DB_PATH", "daneshmand.sqlite3")

logging.basicConfig(
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    level=logging.INFO,
)
log = logging.getLogger("daneshmand")

P_TITLE, P_KIND, P_UNIT, P_PRICE, P_DESC = range(5)
C_PRODUCT, C_TEXT = range(5, 7)


def db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db():
    with db() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS products (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            kind TEXT NOT NULL,
            unit TEXT NOT NULL,
            price INTEGER NOT NULL,
            description TEXT DEFAULT '',
            active INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS inventory (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            product_id INTEGER NOT NULL REFERENCES products(id),
            config_text TEXT NOT NULL,
            sold INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS orders (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            username TEXT DEFAULT '',
            product_id INTEGER NOT NULL REFERENCES products(id),
            status TEXT NOT NULL DEFAULT 'awaiting_receipt',
            receipt_file_id TEXT DEFAULT '',
            inventory_id INTEGER REFERENCES inventory(id),
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        """)


def now():
    return datetime.now(timezone.utc).isoformat()


def is_admin(user_id: int) -> bool:
    return ADMIN_ID != 0 and user_id == ADMIN_ID


def money(n):
    return f"{int(n):,}"


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    keyboard = [
        [InlineKeyboardButton("🛒 مشاهده کانفیگ‌ها", callback_data="catalog")],
        [InlineKeyboardButton("📦 سفارش‌های من", callback_data="myorders")],
        [InlineKeyboardButton("🆘 پشتیبانی", callback_data="support")],
    ]
    await update.message.reply_text(
        "👑 به فروشگاه DANESHMAND CONFIG خوش آمدید.\n\n"
        "برای مشاهده محصولات و ثبت سفارش از منوی زیر استفاده کنید.",
        reply_markup=InlineKeyboardMarkup(keyboard),
    )


async def catalog(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    with db() as c:
        products = c.execute(
            """SELECT p.*,
               (SELECT COUNT(*) FROM inventory i WHERE i.product_id=p.id AND i.sold=0) AS stock
               FROM products p WHERE p.active=1 ORDER BY p.id DESC"""
        ).fetchall()

    if not products:
        await query.edit_message_text("فعلاً محصولی برای فروش ثبت نشده است.")
        return

    rows = []
    for p in products:
        label = f"{p['title']} | {money(p['price'])} تومان | موجودی: {p['stock']}"
        rows.append([InlineKeyboardButton(label, callback_data=f"product:{p['id']}")])
    rows.append([InlineKeyboardButton("🏠 منوی اصلی", callback_data="home")])
    await query.edit_message_text(
        "🛍 محصولات موجود:\nیکی از محصولات را انتخاب کنید:",
        reply_markup=InlineKeyboardMarkup(rows),
    )


async def show_product(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    product_id = int(query.data.split(":")[1])
    with db() as c:
        p = c.execute(
            """SELECT p.*,
               (SELECT COUNT(*) FROM inventory i WHERE i.product_id=p.id AND i.sold=0) AS stock
               FROM products p WHERE p.id=? AND p.active=1""", (product_id,)
        ).fetchone()
    if not p:
        await query.edit_message_text("این محصول در دسترس نیست.")
        return
    text = (
        f"📌 {p['title']}\n"
        f"نوع: {p['kind']}\n"
        f"حجم/مدت: {p['unit']}\n"
        f"قیمت: {money(p['price'])} تومان\n"
        f"موجودی: {p['stock']}\n\n"
        f"{p['description'] or 'بدون توضیحات'}"
    )
    buttons = []
    if p["stock"] > 0:
        buttons.append([InlineKeyboardButton("💳 ثبت سفارش", callback_data=f"buy:{product_id}")])
    buttons.append([InlineKeyboardButton("⬅️ بازگشت به محصولات", callback_data="catalog")])
    await query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(buttons))


async def buy(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    product_id = int(query.data.split(":")[1])
    user = query.from_user
    with db() as c:
        p = c.execute(
            """SELECT p.*,
               (SELECT COUNT(*) FROM inventory i WHERE i.product_id=p.id AND i.sold=0) AS stock
               FROM products p WHERE p.id=? AND p.active=1""", (product_id,)
        ).fetchone()
        if not p or p["stock"] < 1:
            await query.edit_message_text("موجودی این محصول تمام شده است.")
            return
        cur = c.execute(
            """INSERT INTO orders(user_id, username, product_id, status, created_at, updated_at)
               VALUES(?,?,?,'awaiting_receipt',?,?)""",
            (user.id, user.username or "", product_id, now(), now()),
        )
        order_id = cur.lastrowid

    await query.edit_message_text(
        f"🧾 سفارش شماره #{order_id} ثبت شد.\n"
        f"محصول: {p['title']}\nمبلغ: {money(p['price'])} تومان\n\n"
        f"💳 اطلاعات کارت:\n"
        f"شماره کارت: {CARD_NUMBER}\n"
        f"به نام: {CARD_OWNER}\n\n"
        "پس از واریز، تصویر رسید را همین‌جا به‌صورت عکس ارسال کنید.\n"
        "سفارش پس از بررسی مدیر تأیید و کانفیگ برای شما ارسال می‌شود."
    )


async def receipt_photo(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    with db() as c:
        order = c.execute(
            """SELECT o.*, p.title, p.price FROM orders o
               JOIN products p ON p.id=o.product_id
               WHERE o.user_id=? AND o.status='awaiting_receipt'
               ORDER BY o.id DESC LIMIT 1""", (user.id,)
        ).fetchone()
        if not order:
            await update.message.reply_text("سفارش منتظر رسیدی برای شما پیدا نشد. ابتدا محصولی سفارش دهید.")
            return
        file_id = update.message.photo[-1].file_id
        c.execute(
            "UPDATE orders SET receipt_file_id=?, status='pending_review', updated_at=? WHERE id=?",
            (file_id, now(), order["id"]),
        )

    keyboard = InlineKeyboardMarkup([[
        InlineKeyboardButton("✅ تأیید و ارسال کانفیگ", callback_data=f"approve:{order['id']}"),
        InlineKeyboardButton("❌ رد رسید", callback_data=f"reject:{order['id']}"),
    ]])
    caption = (
        f"🧾 رسید سفارش #{order['id']}\n"
        f"مشتری: {user.full_name}\n"
        f"شناسه: {user.id}\n"
        f"نام کاربری: @{user.username or 'ندارد'}\n"
        f"محصول: {order['title']}\n"
        f"مبلغ: {money(order['price'])} تومان"
    )
    await context.bot.send_photo(
        chat_id=ADMIN_ID, photo=file_id, caption=caption, reply_markup=keyboard
    )
    await update.message.reply_text("رسید شما برای مدیر ارسال شد. پس از بررسی نتیجه اعلام می‌شود.")


async def approve_order(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    if not is_admin(query.from_user.id):
        await query.answer("اجازه دسترسی ندارید.", show_alert=True)
        return
    await query.answer()
    order_id = int(query.data.split(":")[1])

    # Claim the order and reserve one unsold configuration in a single transaction.
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        order = c.execute(
            "SELECT * FROM orders WHERE id=? AND status='pending_review'", (order_id,)
        ).fetchone()
        if not order:
            await query.edit_message_caption((query.message.caption or "") + "\n\nاین سفارش قبلاً بررسی شده است.")
            return
        item = c.execute(
            "SELECT * FROM inventory WHERE product_id=? AND sold=0 ORDER BY id LIMIT 1",
            (order["product_id"],),
        ).fetchone()
        if not item:
            c.execute("UPDATE orders SET status='approved_no_stock', updated_at=? WHERE id=?", (now(), order_id))
            await query.edit_message_caption((query.message.caption or "") + "\n\nموجودی کانفیگ تمام شده؛ تحویل انجام نشد.")
            return
        c.execute("UPDATE inventory SET sold=1 WHERE id=? AND sold=0", (item["id"],))
        c.execute(
            "UPDATE orders SET status='approved', inventory_id=?, updated_at=? WHERE id=?",
            (item["id"], now(), order_id),
        )
        customer_id = order["user_id"]

    try:
        await context.bot.send_message(
            customer_id,
            f"✅ پرداخت سفارش #{order_id} تأیید شد.\n\n"
            f"🔐 کانفیگ شما:\n<code>{html.escape(item['config_text'])}</code>\n\n"
            "با تشکر از خرید شما از DANESHMAND CONFIG 👑",
            parse_mode="HTML",
        )
        await query.edit_message_caption((query.message.caption or "") + "\n\n✅ تأیید شد و کانفیگ ارسال شد.")
    except Exception:
        log.exception("Could not deliver configuration for order %s", order_id)
        await query.edit_message_caption((query.message.caption or "") + "\n\nپرداخت تأیید شد؛ ارسال خودکار ناموفق بود. از پنل پیگیری کنید.")


async def reject_order(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    if not is_admin(query.from_user.id):
        await query.answer("اجازه دسترسی ندارید.", show_alert=True)
        return
    await query.answer()
    order_id = int(query.data.split(":")[1])
    with db() as c:
        order = c.execute(
            "SELECT user_id FROM orders WHERE id=? AND status='pending_review'", (order_id,)
        ).fetchone()
        if not order:
            await query.edit_message_caption((query.message.caption or "") + "\n\nاین سفارش قبلاً بررسی شده است.")
            return
        c.execute("UPDATE orders SET status='rejected', updated_at=? WHERE id=?", (now(), order_id))
    await context.bot.send_message(
        order["user_id"],
        f"❌ رسید سفارش #{order_id} تأیید نشد. لطفاً با پشتیبانی تماس بگیرید."
    )
    await query.edit_message_caption((query.message.caption or "") + "\n\n❌ رسید رد شد.")


async def my_orders(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    with db() as c:
        rows = c.execute(
            """SELECT o.id,o.status,p.title,p.price FROM orders o
               JOIN products p ON p.id=o.product_id
               WHERE o.user_id=? ORDER BY o.id DESC LIMIT 10""",
            (query.from_user.id,),
        ).fetchall()
    if not rows:
        msg = "هنوز سفارشی ثبت نکرده‌اید."
    else:
        status_map = {
            "awaiting_receipt": "منتظر رسید",
            "pending_review": "در انتظار بررسی مدیر",
            "approved": "تأیید و تحویل شده",
            "rejected": "رسید رد شده",
            "approved_no_stock": "تأیید شده؛ موجودی نیازمند پیگیری",
        }
        msg = "📦 آخرین سفارش‌های شما:\n\n" + "\n".join(
            f"#{r['id']} | {r['title']} | {money(r['price'])} تومان | {status_map.get(r['status'], r['status'])}"
            for r in rows
        )
    await query.edit_message_text(msg, reply_markup=InlineKeyboardMarkup(
        [[InlineKeyboardButton("🏠 منوی اصلی", callback_data="home")]]
    ))


async def support(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    await query.edit_message_text(
        "برای پشتیبانی، لطفاً از طریق مدیر فروشگاه اقدام کنید.",
        reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🏠 منوی اصلی", callback_data="home")]])
    )


async def home(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    await query.edit_message_text(
        "👑 فروشگاه DANESHMAND CONFIG\nیکی از گزینه‌ها را انتخاب کنید:",
        reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton("🛒 مشاهده کانفیگ‌ها", callback_data="catalog")],
            [InlineKeyboardButton("📦 سفارش‌های من", callback_data="myorders")],
            [InlineKeyboardButton("🆘 پشتیبانی", callback_data="support")],
        ])
    )


async def admin_panel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        await update.message.reply_text("اجازه دسترسی ندارید.")
        return
    await update.message.reply_text(
        "👑 پنل مدیریت\n\n"
        "/addproduct - افزودن محصول\n"
        "/addconfig - افزودن کانفیگ به موجودی محصول\n"
        "/products - مشاهده محصولات و موجودی\n"
        "/orders - آخرین سفارش‌ها\n"
        "/setcard - راهنمای تنظیم کارت (در فایل .env)"
    )


async def addproduct_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        return ConversationHandler.END
    await update.message.reply_text("نام محصول را بفرستید:")
    return P_TITLE


async def p_title(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data["p_title"] = update.message.text.strip()
    await update.message.reply_text("نوع فروش را بنویسید: گیگابایتی یا مدت‌دار")
    return P_KIND


async def p_kind(update: Update, context: ContextTypes.DEFAULT_TYPE):
    kind = update.message.text.strip()
    if kind not in ("گیگابایتی", "مدت‌دار"):
        await update.message.reply_text("لطفاً دقیقاً «گیگابایتی» یا «مدت‌دار» بنویسید:")
        return P_KIND
    context.user_data["p_kind"] = kind
    await update.message.reply_text("حجم یا مدت را بنویسید؛ مثلاً ۳۰ گیگ یا یک ماه:")
    return P_UNIT


async def p_unit(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data["p_unit"] = update.message.text.strip()
    await update.message.reply_text("قیمت را فقط به تومان و به‌صورت عدد وارد کنید:")
    return P_PRICE


async def p_price(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        price = int(update.message.text.replace(",", "").replace("٬", "").strip())
        if price <= 0:
            raise ValueError
    except ValueError:
        await update.message.reply_text("قیمت باید عدد صحیحِ بیشتر از صفر باشد. دوباره وارد کنید:")
        return P_PRICE
    context.user_data["p_price"] = price
    await update.message.reply_text("توضیحات محصول را بفرستید؛ اگر توضیحی ندارید یک خط تیره (-) بفرستید:")
    return P_DESC


async def p_desc(update: Update, context: ContextTypes.DEFAULT_TYPE):
    desc = update.message.text.strip()
    if desc == "-":
        desc = ""
    with db() as c:
        cur = c.execute(
            """INSERT INTO products(title,kind,unit,price,description,created_at)
               VALUES(?,?,?,?,?,?)""",
            (context.user_data["p_title"], context.user_data["p_kind"],
             context.user_data["p_unit"], context.user_data["p_price"], desc, now()),
        )
        product_id = cur.lastrowid
    context.user_data.clear()
    await update.message.reply_text(
        f"✅ محصول با شناسه #{product_id} ثبت شد.\n"
        "برای اضافه کردن کانفیگ‌های قابل تحویل، دستور /addconfig را بفرستید."
    )
    return ConversationHandler.END


async def addconfig_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        return ConversationHandler.END
    with db() as c:
        rows = c.execute("SELECT id,title FROM products WHERE active=1 ORDER BY id DESC").fetchall()
    if not rows:
        await update.message.reply_text("ابتدا با /addproduct یک محصول بسازید.")
        return ConversationHandler.END
    keyboard = [[InlineKeyboardButton(f"#{r['id']} {r['title']}", callback_data=f"chooseconfig:{r['id']}")] for r in rows]
    await update.message.reply_text("کانفیگ را به کدام محصول اضافه کنم؟", reply_markup=InlineKeyboardMarkup(keyboard))
    return C_PRODUCT


async def choose_config_product(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    if not is_admin(query.from_user.id):
        await query.answer("اجازه دسترسی ندارید.", show_alert=True)
        return ConversationHandler.END
    await query.answer()
    context.user_data["config_product_id"] = int(query.data.split(":")[1])
    await query.edit_message_text("متن کامل کانفیگ را بفرستید. آن را دقیقاً همان‌طور که باید به مشتری تحویل شود ارسال کنید:")
    return C_TEXT


async def save_config(update: Update, context: ContextTypes.DEFAULT_TYPE):
    config_text = update.message.text.strip()
    product_id = context.user_data.get("config_product_id")
    if not product_id or not config_text:
        await update.message.reply_text("اطلاعات کانفیگ دریافت نشد؛ دوباره /addconfig را اجرا کنید.")
        return ConversationHandler.END
    with db() as c:
        c.execute(
            "INSERT INTO inventory(product_id,config_text,created_at) VALUES(?,?,?)",
            (product_id, config_text, now()),
        )
    context.user_data.clear()
    await update.message.reply_text("✅ کانفیگ به موجودی محصول اضافه شد.")
    return ConversationHandler.END


async def products_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        return
    with db() as c:
        rows = c.execute(
            """SELECT p.id,p.title,p.price,
               (SELECT COUNT(*) FROM inventory i WHERE i.product_id=p.id AND i.sold=0) stock
               FROM products p ORDER BY p.id DESC"""
        ).fetchall()
    if not rows:
        await update.message.reply_text("محصولی ثبت نشده است.")
        return
    await update.message.reply_text(
        "📋 محصولات:\n" + "\n".join(
            f"#{r['id']} {r['title']} | {money(r['price'])} تومان | موجودی: {r['stock']}"
            for r in rows
        )
    )


async def orders_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        return
    with db() as c:
        rows = c.execute(
            """SELECT o.id,o.user_id,o.status,p.title,p.price FROM orders o
               JOIN products p ON p.id=o.product_id ORDER BY o.id DESC LIMIT 15"""
        ).fetchall()
    if not rows:
        await update.message.reply_text("هنوز سفارشی ثبت نشده است.")
        return
    await update.message.reply_text(
        "🧾 آخرین سفارش‌ها:\n" + "\n".join(
            f"#{r['id']} | {r['title']} | {money(r['price'])} تومان | مشتری {r['user_id']} | {r['status']}"
            for r in rows
        )
    )


async def cancel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data.clear()
    await update.message.reply_text("عملیات لغو شد.")
    return ConversationHandler.END


async def unknown_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("از دکمه‌های منو استفاده کنید یا /start را بزنید.")


def main():
    if not TOKEN:
        raise RuntimeError("BOT_TOKEN در فایل .env تنظیم نشده است.")
    if not ADMIN_ID:
        raise RuntimeError("ADMIN_ID در فایل .env تنظیم نشده است.")
    init_db()
    app = Application.builder().token(TOKEN).build()

    product_conv = ConversationHandler(
        entry_points=[CommandHandler("addproduct", addproduct_start)],
        states={
            P_TITLE: [MessageHandler(filters.TEXT & ~filters.COMMAND, p_title)],
            P_KIND: [MessageHandler(filters.TEXT & ~filters.COMMAND, p_kind)],
            P_UNIT: [MessageHandler(filters.TEXT & ~filters.COMMAND, p_unit)],
            P_PRICE: [MessageHandler(filters.TEXT & ~filters.COMMAND, p_price)],
            P_DESC: [MessageHandler(filters.TEXT & ~filters.COMMAND, p_desc)],
        },
        fallbacks=[CommandHandler("cancel", cancel)],
    )
    config_conv = ConversationHandler(
        entry_points=[CommandHandler("addconfig", addconfig_start)],
        states={
            C_PRODUCT: [CallbackQueryHandler(choose_config_product, pattern=r"^chooseconfig:\d+$")],
            C_TEXT: [MessageHandler(filters.TEXT & ~filters.COMMAND, save_config)],
        },
        fallbacks=[CommandHandler("cancel", cancel)],
    )

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("admin", admin_panel))
    app.add_handler(CommandHandler("products", products_cmd))
    app.add_handler(CommandHandler("orders", orders_cmd))
    app.add_handler(product_conv)
    app.add_handler(config_conv)
    app.add_handler(CallbackQueryHandler(catalog, pattern=r"^catalog$"))
    app.add_handler(CallbackQueryHandler(show_product, pattern=r"^product:\d+$"))
    app.add_handler(CallbackQueryHandler(buy, pattern=r"^buy:\d+$"))
    app.add_handler(CallbackQueryHandler(my_orders, pattern=r"^myorders$"))
    app.add_handler(CallbackQueryHandler(support, pattern=r"^support$"))
    app.add_handler(CallbackQueryHandler(home, pattern=r"^home$"))
    app.add_handler(CallbackQueryHandler(approve_order, pattern=r"^approve:\d+$"))
    app.add_handler(CallbackQueryHandler(reject_order, pattern=r"^reject:\d+$"))
    app.add_handler(MessageHandler(filters.PHOTO, receipt_photo))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, unknown_text))

    log.info("DANESHMAND CONFIG bot is starting")
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
