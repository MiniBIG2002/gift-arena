import asyncio
import logging
import os
import asyncpg
from aiohttp import web
from aiogram import Bot, Dispatcher, types, F
from aiogram.filters import CommandStart, CommandObject
from aiogram.types import (
    InlineKeyboardMarkup,
    InlineKeyboardButton,
    WebAppInfo,
    LabeledPrice,
    PreCheckoutQuery,
)

logging.basicConfig(level=logging.INFO)

BOT_TOKEN = os.getenv("BOT_TOKEN", "")
DATABASE_URL = os.getenv("DATABASE_URL", "")
ADMIN_ID = int(os.getenv("ADMIN_ID", "0"))
WEBAPP_URL = "https://" + "minibig2002.github.io/gift-arena/"


bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()
db_pool: asyncpg.Pool = None


async def init_db():
    global db_pool
    db_pool = await asyncpg.create_pool(DATABASE_URL)
    async with db_pool.acquire() as conn:
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS arena_users (
                user_id BIGINT PRIMARY KEY,
                username TEXT,
                first_name TEXT,
                attempts INT DEFAULT 1,
                best_diff DOUBLE PRECISION DEFAULT NULL,
                referrer_id BIGINT DEFAULT NULL,
                stars_spent INT DEFAULT 0
            );
        """)
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS arena_pool (
                id INT PRIMARY KEY DEFAULT 1,
                current_count INT DEFAULT 78,
                target_count INT DEFAULT 100
            );
        """)
        await conn.execute("""
            INSERT INTO arena_pool (id, current_count, target_count)
            VALUES (1, 78, 100)
            ON CONFLICT (id) DO NOTHING;
        """)


async def get_or_create_user(user_id: int, first_name: str = "Игрок", username: str = "", ref_id: int = None):
    async with db_pool.acquire() as conn:
        row = await conn.fetchrow("SELECT * FROM arena_users WHERE user_id = $1", user_id)
        if not row:
            valid_ref = ref_id if (ref_id and ref_id != user_id) else None
            await conn.execute(
                """
                INSERT INTO arena_users (user_id, username, first_name, attempts, referrer_id)
                VALUES ($1, $2, $3, 1, $4)
                """,
                user_id, username, first_name, valid_ref
            )
            if valid_ref:
                await conn.execute(
                    "UPDATE arena_users SET attempts = attempts + 1 WHERE user_id = $1",
                    valid_ref
                )
                try:
                    await bot.send_message(
                        valid_ref,
                        "🎉 <b>Твой друг зашёл в Gift Arena по твоей ссылке!</b>\nТебе начислена <b>+1 бесплатная попытка</b>!",
                        parse_mode="HTML"
                    )
                except Exception:
                    pass
            row = await conn.fetchrow("SELECT * FROM arena_users WHERE user_id = $1", user_id)
        return row


@dp.message(CommandStart())
async def cmd_start(message: types.Message, command: CommandObject):
    ref_id = None
    if command.args and command.args.startswith("ref_"):
        try:
            ref_id = int(command.args.replace("ref_", ""))
        except ValueError:
            pass

    user = await get_or_create_user(
        message.from_user.id,
        message.from_user.first_name or "Игрок",
        message.from_user.username or "",
        ref_id
    )
    me = await bot.get_me()
    ref_link = f"https://t.me/{me.username}?start=ref_{message.from_user.id}"

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🎮 Открыть Gift Arena", web_app=WebAppInfo(url=WEBAPP_URL))],
        [InlineKeyboardButton(text="👥 Пригласить друга (+1 попытка)", url="https://" + f"t.me/share/url?url={ref_link}&text=Попробуй остановить таймер на 07.77 и забрать NFT-подарок!")]

    ])

    await message.answer(
        f"🐸 <b>Добро пожаловать в Gift Arena, {message.from_user.first_name}!</b>\n\n"
        f"🏆 На кону Раунда #1: <b>Plush Pepe (NFT Gift)</b>\n"
        f"🎯 Задача: остановить таймер максимально близко к <b>07.77 сек</b>.\n"
        f"⚡️ Твои попытки: <b>{user['attempts']}</b>\n\n"
        f"Приглашай друзей по своей ссылке и получай <b>+1 попытку</b> за каждого:\n"
        f"<code>{ref_link}</code>",
        reply_markup=kb,
        parse_mode="HTML"
    )


@dp.pre_checkout_query()
async def process_pre_checkout(pre_checkout_query: PreCheckoutQuery):
    await bot.answer_pre_checkout_query(pre_checkout_query.id, ok=True)


@dp.message(F.successful_payment)
async def process_successful_payment(message: types.Message):
    user_id = message.from_user.id
    stars = message.successful_payment.total_amount
    async with db_pool.acquire() as conn:
        await conn.execute(
            "UPDATE arena_users SET attempts = attempts + 3, stars_spent = stars_spent + $1 WHERE user_id = $2",
            stars, user_id
        )
        await conn.execute(
            "UPDATE arena_pool SET current_count = LEAST(target_count, current_count + 1) WHERE id = 1"
        )
        pool = await conn.fetchrow("SELECT current_count, target_count FROM arena_pool WHERE id = 1")

    await message.answer(
        "✅ <b>Оплата прошла успешно!</b>\nТебе начислено <b>+3 попытки</b> в Gift Arena. Возвращайся в игру и бей рекорд!",
        parse_mode="HTML"
    )
    if ADMIN_ID and pool["current_count"] >= pool["target_count"]:
        try:
            await bot.send_message(ADMIN_ID, "🔥 <b>ПУЛ РАУНДА #1 ЗАПОЛНЕН НА 100/100!</b> Пора проводить финал!", parse_mode="HTML")
        except Exception:
            pass


# --- HTTP API для связи с Mini App ---
def cors_headers():
    return {
        "Access-Control-Allow-Origin": "*",
        "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
        "Access-Control-Allow-Headers": "Content-Type",
    }


async def handle_options(request):
    return web.Response(status=200, headers=cors_headers())


async def api_state(request):
    user_id = int(request.query.get("user_id", 0))
    first_name = request.query.get("first_name", "Игрок")
    if not user_id:
        return web.json_response({"error": "no user_id"}, status=400, headers=cors_headers())

    user = await get_or_create_user(user_id, first_name)
    async with db_pool.acquire() as conn:
        pool = await conn.fetchrow("SELECT current_count, target_count FROM arena_pool WHERE id = 1")
        leader = await conn.fetchrow("SELECT best_diff FROM arena_users WHERE best_diff IS NOT NULL ORDER BY best_diff ASC LIMIT 1")

    return web.json_response({
        "attempts": user["attempts"],
        "best_diff": user["best_diff"],
        "pool_current": pool["current_count"],
        "pool_target": pool["target_count"],
        "leader_diff": leader["best_diff"] if leader else 0.02
    }, headers=cors_headers())


async def api_play(request):
    data = await request.json()
    user_id = int(data.get("user_id", 0))
    diff = float(data.get("diff", 99.0))

    async with db_pool.acquire() as conn:
        user = await conn.fetchrow("SELECT attempts, best_diff FROM arena_users WHERE user_id = $1", user_id)
        if not user or user["attempts"] <= 0:
            return web.json_response({"error": "no_attempts"}, status=400, headers=cors_headers())

        new_attempts = user["attempts"] - 1
        new_best = diff if (user["best_diff"] is None or diff < user["best_diff"]) else user["best_diff"]
        await conn.execute(
            "UPDATE arena_users SET attempts = $1, best_diff = $2 WHERE user_id = $3",
            new_attempts, new_best, user_id
        )
        leader = await conn.fetchrow("SELECT best_diff FROM arena_users WHERE best_diff IS NOT NULL ORDER BY best_diff ASC LIMIT 1")

    return web.json_response({
        "attempts": new_attempts,
        "best_diff": new_best,
        "leader_diff": leader["best_diff"] if leader else 0.02
    }, headers=cors_headers())


async def api_invoice(request):
    data = await request.json()
    user_id = int(data.get("user_id", 0))
    invoice_link = await bot.create_invoice_link(
        title="+3 попытки в Gift Arena",
        description="Дополнительные 3 попытки для поимки тайминга 07.77 в Раунде #1",
        payload=f"attempts_3_{user_id}",
        provider_token="",
        currency="XTR",
        prices=[LabeledPrice(label="+3 попытки", amount=50)]
    )
    return web.json_response({"invoice_link": invoice_link}, headers=cors_headers())


async def health(request):
    return web.Response(text="Gift Arena API is running!")


async def main():
    await init_db()
    app = web.Application()
    app.router.add_get("/", health)
    app.router.add_route("OPTIONS", "/api/state", handle_options)
    app.router.add_route("OPTIONS", "/api/play", handle_options)
    app.router.add_route("OPTIONS", "/api/invoice", handle_options)
    app.router.add_get("/api/state", api_state)
    app.router.add_post("/api/play", api_play)
    app.router.add_post("/api/invoice", api_invoice)

    runner = web.AppRunner(app)
    await runner.setup()
    port = int(os.getenv("PORT", 10000))
    site = web.TCPSite(runner, "0.0.0.0", port)
    await site.start()

    await bot.delete_webhook(drop_pending_updates=True)
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
