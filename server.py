"""Production entry: aiohttp serves the Mini App + JSON API, aiogram answers /start.

Needs HTTPS in front (Mini Apps only load https URLs) - see README.
Env: BOT_TOKEN, WEBAPP_URL (public https URL), ADMIN_IDS, DB_PATH, PORT
"""
import asyncio
import io
import logging
import os

from aiohttp import web
from aiogram import Bot, Dispatcher
from aiogram.filters import CommandStart
from aiogram.types import (BufferedInputFile, InlineKeyboardButton, InlineKeyboardMarkup,
                           WebAppInfo)

import api
from bootstrap import HERE, open_db

logging.basicConfig(level=logging.INFO)
BOT_TOKEN = os.environ.get("BOT_TOKEN", "9284064820:AAGfSFhFfhdmTVVdDEr6zvHujU4vQqyvXlA").strip()  # ដាក់ token ថ្មី ឬកំណត់ Environment Variable
ADMIN_IDS = {485348660}   
WEBAPP_URL = "https://schoolminiappkc.vercel.app/".strip().rstrip("/")
PORT = int(os.getenv("PORT", "8080"))

app_ctx = api.App(open_db(os.getenv("DB_PATH", "school.db")), BOT_TOKEN, ADMIN_IDS)
bot = Bot(BOT_TOKEN)
dp = Dispatcher()


@dp.message(CommandStart())
async def start(m):
    markup = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="📋 បើកកម្មវិធីអវត្តមាន & ពិន្ទុ", web_app=WebAppInfo(url=WEBAPP_URL))]])
    await m.answer("សួស្តី! ចុចប៊ូតុងខាងក្រោមដើម្បីបើកកម្មវិធី 👇", reply_markup=markup)


async def api_handler(request: web.Request):
    body = {}
    if request.method == "POST":
        try:
            body = await request.json()
        except Exception:  # noqa: BLE001
            return web.json_response({"error": "bad json"}, status=400)
    init = request.headers.get("X-Init-Data", "")
    r = await asyncio.to_thread(api.handle, app_ctx, request.method, request.path,
                                dict(request.query), body, init)
    if r.filename:
        if request.query.get("send") == "1":       # push the file to the user's Telegram chat
            user = api.validate_init_data(init, BOT_TOKEN)
            await bot.send_document(user["id"], BufferedInputFile(r.body, filename=r.filename))
            return web.json_response({"ok": True, "sent": True})
        return web.Response(body=r.body, content_type=r.ctype,
                            headers={"Content-Disposition": f'attachment; filename="{r.filename}"'})
    return web.json_response(r.body, status=r.status)


async def index(request):
    return web.FileResponse(os.path.join(HERE, "webapp", "index.html"),
                            headers={"Cache-Control": "no-cache"})


async def on_startup(app):
    await bot.delete_webhook(drop_pending_updates=True)
    app["poll"] = asyncio.create_task(dp.start_polling(bot, handle_signals=False))


async def on_cleanup(app):
    app["poll"].cancel()
    await bot.session.close()


def make_app():
    app = web.Application()
    app.router.add_get("/", index)
    app.router.add_route("*", "/api/{tail:.*}", api_handler)
    app.on_startup.append(on_startup)
    app.on_cleanup.append(on_cleanup)
    return app


if __name__ == "__main__":
    web.run_app(make_app(), port=PORT)
