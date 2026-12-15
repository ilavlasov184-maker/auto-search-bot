import os
import re
import json
import logging
import httpx
import asyncpg

from fastapi import FastAPI, Request, HTTPException
from contextlib import asynccontextmanager

logging.basicConfig(level=logging.INFO)

TELEGRAM_BOT_TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
APISH_KEY = os.environ["APISH_KEY"]
DATABASE_URL = os.environ["DATABASE_URL"]

db_pool = None

QUESTIONS = {
    "brand": "Какую марку автомобиля ищем? Например, Toyota, Kia, Hyundai или Lada.",
    "model": "Какую модель рассматриваем?",
    "budget": "Какой максимальный бюджет? Например: 1 500 000 рублей.",
    "year": "Какой год выпуска подходит? Например: от 2018 до 2023.",
    "mileage": "Какой максимальный пробег допустим? Например: до 100 000 км.",
    "city": "В каком городе искать автомобиль?"
}

NEXT_FIELDS = {
    "brand": "model",
    "model": "budget",
    "budget": "year",
    "year": "mileage",
    "mileage": "city"
}


@asynccontextmanager
async def lifespan(app: FastAPI):
    global db_pool

    db_pool = await asyncpg.create_pool(DATABASE_URL)

    async with db_pool.acquire() as conn:
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS user_search (
                user_id BIGINT PRIMARY KEY,
                step TEXT NOT NULL,
                data JSONB NOT NULL DEFAULT '{}'::jsonb
            )
        """)

    yield
    await db_pool.close()


app = FastAPI(lifespan=lifespan)


async def telegram_request(method, payload):
    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/{method}"

    async with httpx.AsyncClient(timeout=30) as client:
        response = await client.post(url, json=payload)
        response.raise_for_status()

        result = response.json()

        if not result.get("ok"):
            raise Exception("Telegram API error")

        return result


async def send_message(chat_id, text):
    payload = {
        "chat_id": chat_id,
        "text": text
    }
    await telegram_request("sendMessage", payload)


async def get_user_state(user_id):
    async with db_pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT step, data FROM user_search WHERE user_id = $1",
            user_id
        )

    if row:
        saved_data = row["data"]

        if isinstance(saved_data, str):
            saved_data = json.loads(saved_data)

        return row["step"], saved_data
