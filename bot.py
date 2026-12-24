import asyncio
import logging
import os
import asyncpg
from aiohttp import web
from aiogram import Bot, Dispatcher, types, F
from aiogram.filters import CommandStart, CommandObject, Command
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
                current_count INT DEFAULT 12,
                target_count INT DEFAULT 100
            );
        """)
        await conn.execute("""
            INSERT INTO arena_pool (id, current_count, target_count)
            VALUES (1, 12, 100)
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
    ref_link = f"https://t.me{me.username}?start=ref_{message.from_user.id}"

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🏗 Играть в Gift Tower", web_app=WebAppInfo(url=WEBAPP_URL))],
        [InlineKeyboardButton(text="👥 Пригласить друга (+1 попытка)", url="https://" + f"t.me/share/url?url={ref_link}&text=Построй самую высокую башню и забери NFT-подарок в ТГ!")]
    ])

    await message.answer(
        f"🐸 <b>Добро пожаловать в Gift Arena, {message.from_user.first_name}!</b>\n\n"
        f"🏆 На кону Раунда #1: <b>Plush Pepe (NFT Gift)</b>\n"
        f"🏗 Задача: построить самую высокую башню из блоков и набрать максимум очков.\n"
        f"⚡️ Твои попытки: <b>{user['attempts']}</b>\n\n"
        f"Приглашай друзей по своей ссылке и получай <b>+1 попытку</b> за каждого:\n"
        f"<code>{ref_link}</code>",
        reply_markup=kb,
        parse_mode="HTML"
    )

@dp.message(Command("admin"))
async def cmd_admin(message: types.Message):
    if message.from_user.id != ADMIN_ID:
        return
    async with db_pool.acquire() as conn:
        total_users = await conn.fetchval("SELECT COUNT(*) FROM arena_users")
        total_stars = await conn.fetchval("SELECT COALESCE(SUM(stars_spent), 0) FROM arena_users")
        pool = await conn.fetchrow("SELECT current_count, target_count FROM arena_pool WHERE id = 1")
        top_user = await conn.fetchrow("SELECT first_name, username, best_diff, user_id FROM arena_users WHERE best_diff IS NOT NULL ORDER BY best_diff DESC LIMIT 1")

    leader_text = f"{top_user['first_name']} (@{top_user['username'] or 'без_ника'}, ID: <code>{top_user['user_id']}</code>) — <b>{int(top_user['best_diff'])} очк.</b>" if top_user else "Пока нет рекордов"

    await message.answer(
        f"👑 <b>Админ-панель Gift Arena</b>\n\n"
        f"👥 Всего игроков: <b>{total_users}</b>\n"
        f"⭐️ Собрано Stars: <b>{total_stars} XTR</b>\n"
        f"📊 Шкала пула: <b>{pool['current_count']} / {pool['target_count']}</b>\n"
        f"🏆 Текущий лидер: {leader_text}\n\n"
        f"<b>Команды управления:</b>\n"
        f"• <code>/setpool 15</code> — изменить число в шкале пула\n"
        f"• <code>/newround</code> — сбросить рекорды и начать новый раунд\n"
        f"• <code>/addattempts ID 5</code> — начислить попытки\n"
        f"• <code>/send Текст</code> — рассылка игрокам",
        parse_mode="HTML"
    )

@dp.message(Command("setpool"))
async def cmd_setpool(message: types.Message, command: CommandObject):
    if message.from_user.id != ADMIN_ID or not command.args:
        return
    try:
        val = int(command.args.strip())
        async with db_pool.acquire() as conn:
            await conn.execute("UPDATE arena_pool SET current_count = $1 WHERE id = 1", val)
        await message.answer(f"✅ Шкала пула обновлена: <b>{val} / 100</b>", parse_mode="HTML")
    except ValueError:
        await message.answer("Укажи число, например: /setpool 15")

@dp.message(Command("newround"))
async def cmd_newround(message: types.Message):
    if message.from_user.id != ADMIN_ID:
        return
    async with db_pool.acquire() as conn:
        await conn.execute("UPDATE arena_users SET best_diff = NULL")
        await conn.execute("UPDATE arena_pool SET current_count = 0 WHERE id = 1")
    await message.answer("🔄 <b>Новый раунд запущен!</b> Рекорды очищены, шкала сброшена на 0/100.", parse_mode="HTML")

@dp.message(Command("addattempts"))
async def cmd_addattempts(message: types.Message, command: CommandObject):
    if message.from_user.id != ADMIN_ID or not command.args:
        return
    try:
        uid_str, count_str = command.args.split()
        uid, count = int(uid_str), int(count_str)
        async with db_pool.acquire() as conn:
            await conn.execute("UPDATE arena_users SET attempts = attempts + $1 WHERE user_id = $2", count, uid)
        await message.answer(f"✅ Игроку <code>{uid}</code> начислено <b>+{count} попыток</b>.", parse_mode="HTML")
    except Exception:
        await message.answer("Формат: /addattempts 123456789 5")

@dp.message(Command("send"))
async def cmd_send(message: types.Message, command: CommandObject):
    if message.from_user.id != ADMIN_ID or not command.args:
        return
    async with db_pool.acquire() as conn:
        rows = await conn.fetch("SELECT user_id FROM arena_users")
    sent = 0
    for r in rows:
        try:
            await bot.send_message(r["user_id"], command.args, parse_mode="HTML")
            sent += 1
            await asyncio.sleep(0.05)
        except Exception:
            pass
    await message.answer(f"📢 Рассылка завершена! Доставлено: <b>{sent}</b> игрокам.", parse_mode="HTML")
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
        "✅ <b>Оплата прошла успешно!</b>\nТебе начислено <b>+3 попытки</b> в Gift Arena. Строй башню и бей рекорд!",
        parse_mode="HTML"
    )
    if ADMIN_ID and pool["current_count"] >= pool["target_count"]:
        try:
            await bot.send_message(ADMIN_ID, "🔥 <b>ПУЛ РАУНДА ЗАПОЛНЕН НА 100/100!</b> Проверь лидера в /admin!", parse_mode="HTML")
        except Exception:
            pass

def cors_headers():
    return {
        "Access-Control-Allow-Origin": "*",
        "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
        "Access-Control-Allow-Headers": "Content-Type",
    }

async def handle_options(request):
    return web.Response(status=200, headers=cors_headers())

async def get_leaderboard(conn):
    rows = await conn.fetch(
        "SELECT first_name, best_diff FROM arena_users WHERE best_diff IS NOT NULL ORDER BY best_diff DESC LIMIT 10"
    )
    return [{"name": r["first_name"] or "Игрок", "score": int(r["best_diff"])} for r in rows]

async def api_state(request):
    user_id = int(request.query.get("user_id", 0))
    first_name = request.query.get("first_name", "Игрок")
    if not user_id:
        return web.json_response({"error": "no user_id"}, status=400, headers=cors_headers())

    user = await get_or_create_user(user_id, first_name)
    async with db_pool.acquire() as conn:
        pool = await conn.fetchrow("SELECT current_count, target_count FROM arena_pool WHERE id = 1")
        leaders = await get_leaderboard(conn)

    return web.json_response({
        "attempts": user["attempts"],
        "best_score": int(user["best_diff"]) if user["best_diff"] is not None else 0,
        "pool_current": pool["current_count"],
        "pool_target": pool["target_count"],
        "leaders": leaders
    }, headers=cors_headers())

async def api_play(request):
    data = await request.json()
    user_id = int(data.get("user_id", 0))
    score = int(data.get("score", 0))

    async with db_pool.acquire() as conn:
        user = await conn.fetchrow("SELECT attempts, best_diff FROM arena_users WHERE user_id = $1", user_id)
        if not user or user["attempts"] <= 0:
            return web.json_response({"error": "no_attempts"}, status=400, headers=cors_headers())

        new_attempts = user["attempts"] - 1
        old_best = int(user["best_diff"]) if user["best_diff"] is not None else 0
        new_best = max(old_best, score)
        await conn.execute(
            "UPDATE arena_users SET attempts = $1, best_diff = $2 WHERE user_id = $3",
            new_attempts, new_best, user_id
        )
        leaders = await get_leaderboard(conn)

    return web.json_response({
        "attempts": new_attempts,
        "best_score": new_best,
        "leaders": leaders
    }, headers=cors_headers())

async def api_invoice(request):
    data = await request.json()
    user_id = int(data.get("user_id", 0))
    invoice_link = await bot.create_invoice_link(
        title="+3 попытки в Gift Tower",
        description="Дополнительные 3 попытки для постройки башни в текущем раунде",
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
