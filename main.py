
import os
import re
import html
import asyncio
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, Request, HTTPException

from aiogram import Bot, Dispatcher
from aiogram.filters import CommandStart, Command
from aiogram.types import Message, Update
from aiogram.enums import ParseMode
from aiogram.client.default import DefaultBotProperties


# =========================
# CONFIGURATION
# =========================

BOT_TOKEN = os.getenv("BOT_TOKEN")
WEBHOOK_URL = os.getenv("WEBHOOK_URL", "").rstrip("/")
WEBHOOK_SECRET = os.getenv("WEBHOOK_SECRET", "")

SPOTIFY_ID = os.getenv("SPOTIFY_CLIENT_ID")
SPOTIFY_SECRET = os.getenv("SPOTIFY_CLIENT_SECRET")

SC_ID = os.getenv("SOUNDCLOUD_CLIENT_ID")
SC_SECRET = os.getenv("SOUNDCLOUD_CLIENT_SECRET")


bot = Bot(
    token=BOT_TOKEN,
    default=DefaultBotProperties(
        parse_mode=ParseMode.HTML
    )
)

dp = Dispatcher()


# =========================
# SPOTIFY
# =========================

async def spotify_token():
    if not SPOTIFY_ID or not SPOTIFY_SECRET:
        return None

    async with httpx.AsyncClient(timeout=15) as client:
        response = await client.post(
            "https://accounts.spotify.com/api/token",
            data={"grant_type": "client_credentials"},
            auth=(SPOTIFY_ID, SPOTIFY_SECRET)
        )
        response.raise_for_status()
        return response.json()["access_token"]


async def search_spotify(query):
    token = await spotify_token()

    if not token:
        return []

    track_id = re.search(
        r"open\.spotify\.com/track/([a-zA-Z0-9]+)",
        query
    )

    headers = {"Authorization": f"Bearer {token}"}

    async with httpx.AsyncClient(timeout=20) as client:

        if track_id:
            response = await client.get(
                f"https://api.spotify.com/v1/tracks/{track_id.group(1)}",
                headers=headers
            )
            response.raise_for_status()
            tracks = [response.json()]
        else:
            response = await client.get(
                "https://api.spotify.com/v1/search",
                headers=headers,
                params={
                    "q": query,
                    "type": "track",
                    "limit": 5
                }
            )
            response.raise_for_status()
            tracks = response.json()["tracks"]["items"]

    results = []

    for track in tracks:
        artists = ", ".join(
            artist["name"] for artist in track["artists"]
        )

        results.append({
            "source": "Spotify",
            "title": track["name"],
            "artist": artists,
            "url": track["external_urls"]["spotify"]
        })

    return results


# =========================
# SOUNDCLOUD
# =========================

async def soundcloud_token():
    if not SC_ID or not SC_SECRET:
        return None

    async with httpx.AsyncClient(timeout=15) as client:
        response = await client.post(
            "https://secure.soundcloud.com/oauth/token",
            data={"grant_type": "client_credentials"},
            auth=(SC_ID, SC_SECRET)
        )
        response.raise_for_status()
        return response.json()["access_token"]


async def search_soundcloud(query):
    token = await soundcloud_token()

    if not token:
        return []

    headers = {
        "Authorization": f"OAuth {token}"
    }

    async with httpx.AsyncClient(timeout=20) as client:

        if "soundcloud.com/" in query:
            response = await client.get(
                "https://api.soundcloud.com/resolve",
                headers=headers,
                params={"url": query}
            )
            response.raise_for_status()
            tracks = [response.json()]
        else:
            response = await client.get(
                "https://api.soundcloud.com/tracks",
                headers=headers,
                params={
                    "q": query,
                    "access": "playable",
                    "limit": 5
                }
            )
            response.raise_for_status()
            data = response.json()
            tracks = data.get("collection", [])

    results = []

    for track in tracks:
        if track.get("kind") != "track":
            continue

        results.append({
            "source": "SoundCloud",
            "title": track.get("title", "Unknown"),
            "artist": (
                track.get("user") or {}
            ).get("username", "Unknown"),
            "url": track.get("permalink_url", "")
        })

    return results


# =========================
# SEARCH ENGINE
# =========================

async def search_music(query):

    jobs = [
        search_spotify(query),
        search_soundcloud(query)
    ]

    responses = await asyncio.gather(
        *jobs,
        return_exceptions=True
    )

    results = []

    for response in responses:
        if isinstance(response, list):
            results.extend(response)

    return results[:10]


def format_results(results):

    if not results:
        return (
            "Ничего не найдено.\n"
            "Попробуй изменить запрос."
        )

    text = "<b>Результаты поиска:</b>\n\n"

    for index, track in enumerate(results, 1):

        title = html.escape(track["title"])
        artist = html.escape(track["artist"])
        source = html.escape(track["source"])
        url = html.escape(track["url"], quote=True)

        text += (
            f"<b>{index}. {title}</b>\n"
            f"Исполнитель: {artist}\n"
            f"Источник: {source}\n"
            f'<a href="{url}">Открыть трек</a>\n\n'
        )

    return text


# =========================
# TELEGRAM COMMANDS
# =========================

@dp.message(CommandStart())
async def start(message: Message):

    await message.answer(
        "<b>MusicBot</b>\n\n"
        "Отправь название композиции "
        "или ссылку на трек.\n\n"
        "Доступные каталоги:\n"
        "• Spotify\n"
        "• SoundCloud\n\n"
        "Бот найдёт композицию "
        "и покажет ссылку на неё."
    )


@dp.message(Command("help"))
async def help_command(message: Message):

    await message.answer(
        "<b>Как пользоваться:</b>\n\n"
        "1. Напиши название трека.\n"
        "2. Или отправь ссылку Spotify/SoundCloud.\n"
        "3. Получи результаты поиска.\n\n"
        "Команды:\n"
        "/start — запуск\n"
        "/help — помощь"
    )


@dp.message()
async def handle_message(message: Message):

    query = (message.text or "").strip()

    if not query:
        await message.answer(
            "Отправь название трека или ссылку."
        )
        return

    if len(query) > 300:
        await message.answer("Слишком длинный запрос.")
        return

    if re.search(r"https?://(www\.)?(m\.)?vk\.com/", query):
        await message.answer(
            "Получена ссылка VK.\n"
            "Для поиска через VK потребуется "
            "официальный доступ к Audio API. "
            "Пока обработка этой платформы не подключена."
        )
        return

    status = await message.answer("Ищу композицию...")

    try:
        results = await search_music(query)

        await status.edit_text(
            format_results(results),
            disable_web_page_preview=True
        )

    except Exception:
        await status.edit_text(
            "Не удалось выполнить поиск.\n"
            "Проверь настройки API и попробуй позже."
        )


# =========================
# WEBHOOK SERVER
# =========================

@asynccontextmanager
async def lifespan(app: FastAPI):

    if not BOT_TOKEN:
        raise RuntimeError("BOT_TOKEN is missing")

    if not WEBHOOK_URL or not WEBHOOK_SECRET:
        raise RuntimeError("Webhook configuration is missing")

    await bot.set_webhook(
        url=f"{WEBHOOK_URL}/webhook",
        secret_token=WEBHOOK_SECRET,
        allowed_updates=dp.resolve_used_update_types()
    )

    yield

    await bot.session.close()


app = FastAPI(lifespan=lifespan)


@app.get("/")
async def home():
    return {"status": "MusicBot is running"}


@app.post("/webhook")
async def webhook(request: Request):

    secret = request.headers.get(
        "X-Telegram-Bot-Api-Secret-Token"
    )

    if secret != WEBHOOK_SECRET:
        raise HTTPException(
            status_code=403,
            detail="Forbidden"
        )

    data = await request.json()

    update = Update.model_validate(
        data,
        context={"bot": bot}
    )

    await dp.feed_update(bot, update)

    return {"ok": True}
