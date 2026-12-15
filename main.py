
import os
import json
import logging
import httpx
import asyncpg

from contextlib import asynccontextmanager
from fastapi import FastAPI, Request, HTTPException

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
APISH_KEY = os.getenv("APISH_KEY")
DATABASE_URL = os.getenv("DATABASE_URL")

APISH_URL = "https://api.api.sh/avito/v1/search"

db_pool = None

QUESTIONS = {
    "brand": "Какую марку автомобиля ищем? Например: Toyota, Kia, Hyundai или Lada.",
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

    if not DATABASE_URL:
        raise RuntimeError("Не задан DATABASE_URL")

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


@app.get("/")
async def home():
    return {"status": "Авто подбор работает"}


@app.get("/health")
async def health():
    return {"status": "ok"}


async def telegram_request(method, payload):
    if not TELEGRAM_BOT_TOKEN:
        raise RuntimeError("Не задан TELEGRAM_BOT_TOKEN")

    url = (
        f"https://api.telegram.org/"
        f"bot{TELEGRAM_BOT_TOKEN}/{method}"
    )

    async with httpx.AsyncClient(timeout=60) as client:
        response = await client.post(url, json=payload)
        response.raise_for_status()
        result = response.json()

        if not result.get("ok"):
            raise RuntimeError("Ошибка Telegram API")

        return result


async def send_message(chat_id, text):
    await telegram_request("sendMessage", {
        "chat_id": chat_id,
        "text": text
    })


async def send_photo(chat_id, photo, caption):
    await telegram_request("sendPhoto", {
        "chat_id": chat_id,
        "photo": photo,
        "caption": caption
    })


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

    return None, {}


async def save_user_state(user_id, step, data):
    async with db_pool.acquire() as conn:
        await conn.execute("""
            INSERT INTO user_search (user_id, step, data)
            VALUES ($1, $2, $3::jsonb)
            ON CONFLICT (user_id)
            DO UPDATE SET
                step = EXCLUDED.step,
                data = EXCLUDED.data
        """, user_id, step, json.dumps(data, ensure_ascii=False))


async def reset_user(user_id):
    async with db_pool.acquire() as conn:
        await conn.execute(
            "DELETE FROM user_search WHERE user_id = $1",
            user_id
        )


def extract_number(value):
    digits = "".join(ch for ch in str(value) if ch.isdigit())
    return int(digits) if digits else None


def get_year_range(value):
    numbers = []
    current = ""

    for char in str(value):
        if char.isdigit():
            current += char
        elif current:
            numbers.append(int(current))
            current = ""

    if current:
        numbers.append(int(current))

    if len(numbers) >= 2:
        return numbers[0], numbers[1]

    if len(numbers) == 1:
        return numbers[0], numbers[0]

    return None, None


async def search_avito(data, page=1):
    if not APISH_KEY:
        raise RuntimeError("Не задан APISH_KEY")

    brand = str(data.get("brand", "")).strip()
    model = str(data.get("model", "")).strip()

    query_parts = []

    if brand:
        query_parts.append(brand)

    if model and model.lower() not in brand.lower():
        query_parts.append(model)

    params = {
        "q": " ".join(query_parts),
        "location": str(data.get("city", "")).strip(),
        "category": "avtomobili",
        "page": page
    }

    budget = extract_number(data.get("budget", ""))

    if budget:
        params["price_max"] = budget

    year_from, year_to = get_year_range(data.get("year", ""))

    if year_from:
        if year_from == year_to:
            params["params[164669]"] = str(year_from)
        else:
            params["params[164669]"] = f"{year_from}-{year_to}"

    mileage = extract_number(data.get("mileage", ""))

    if mileage:
        params["params[2687]"] = f"-{mileage}"

    headers = {
        "x-api-key": APISH_KEY
    }

    async with httpx.AsyncClient(timeout=120) as client:
        response = await client.get(
            APISH_URL,
            params=params,
            headers=headers
        )

        response.raise_for_status()
        result = response.json()

    if result.get("success") is False:
        raise RuntimeError("API.SH вернул ошибку поиска")

    return result


async def show_listings(chat_id, data, page=1):
    await send_message(
        chat_id,
        "Ищу подходящие автомобили на Авито. Подожди немного..."
    )

    try:
        result = await search_avito(data, page)
        listings = result.get("listings", [])

        if not listings:
            await send_message(
                chat_id,
                "На этой странице объявлений нет. "
                "Попробуй изменить параметры поиска."
            )
            return

        await send_message(
            chat_id,
            f"Нашёл объявления. Страница {page}. "
            f"Всего по запросу примерно: {result.get('total', 'неизвестно')}."
        )

        for item in listings[:5]:
            title = item.get("title", "Автомобиль")
            price = item.get("price_text") or (
                f"{item.get('price', 'Цена не указана')} ₽"
            )
            url = item.get("url", "")
            description = item.get("description", "")

            caption = (
                f"{title}\n"
                f"Цена: {price}\n\n"
                f"{description[:500]}\n\n"
                f"{url}"
            )

            images = item.get("images") or []

            if images:
                try:
                    await send_photo(
                        chat_id,
                        images[0],
                        caption[:1024]
                    )
                except Exception:
                    await send_message(chat_id, caption[:4000])
            else:
                await send_message(chat_id, caption[:4000])

        next_page = result.get("next_page")

        if next_page:
            await send_message(
                chat_id,
                "Чтобы посмотреть следующие объявления, "
                "отправь /more."
            )
        else:
            await send_message(
                chat_id,
                "Это все страницы найденных объявлений."
            )

    except httpx.HTTPStatusError as error:
        logger.error("API.SH HTTP error: %s", error.response.status_code)
        await send_message(
            chat_id,
            "Не удалось выполнить поиск. Попробуй немного позже."
        )

    except Exception:
        logger.exception("Ошибка поиска")
        await send_message(
            chat_id,
            "Произошла ошибка при поиске. Попробуй позже."
        )


@app.post("/chat")
async def chat(request: Request):
    try:
        data = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail="Некорректный JSON")

    user = data.get("user") or {}
    chat_id = user.get("id")

    message = data.get("message") or data.get("text") or ""

    if isinstance(message, dict):
        message = message.get("text", "")

    message = str(message).strip()

    if not chat_id or not message:
        return {"ok": True}

    try:
        if message.lower() in ["/start", "/reset", "начать заново"]:
            await reset_user(chat_id)

            await save_user_state(
                chat_id,
                "brand",
                {}
            )

            await send_message(
                chat_id,
                "Привет! Я бот Авто подбор.\n"
                "Помогу найти автомобиль на Авито.\n\n"
                + QUESTIONS["brand"]
            )

            return {"ok": True}

        step, answers = await get_user_state(chat_id)

        if message == "/more":
            if step != "results":
                await send_message(
                    chat_id,
                    "Сначала закончи заполнение параметров поиска."
                )
                return {"ok": True}

            page = int(answers.get("page", 1)) + 1
            answers["page"] = page

            await save_user_state(
                chat_id,
                "results",
                answers
            )

            await show_listings(chat_id, answers, page)

            return {"ok": True}

        if not step:
            await save_user_state(
                chat_id,
                "brand",
                {}
            )

            await send_message(
                chat_id,
                "Привет! Я бот Авто подбор.\n"
                + QUESTIONS["brand"]
            )

            return {"ok": True}

        if step == "results":
            await send_message(
                chat_id,
                "Поиск уже выполнен. Чтобы увидеть следующие "
                "объявления, отправь /more.\n"
                "Чтобы начать новый поиск, отправь /reset."
            )
            return {"ok": True}

        answers[step] = message

        if step in NEXT_FIELDS:
            next_step = NEXT_FIELDS[step]

            await save_user_state(
                chat_id,
                next_step,
                answers
            )

            await send_message(
                chat_id,
                QUESTIONS[next_step]
            )

            return {"ok": True}

        if step == "city":
            answers["page"] = 1

            await save_user_state(
                chat_id,
                "results",
                answers
            )

            await show_listings(chat_id, answers, 1)

            return {"ok": True}

        await send_message(
            chat_id,
            "Не понял ответ. Попробуй ещё раз."
        )

    except Exception:
        logger.exception("Ошибка обработки сообщения")
        try:
            await send_message(
                chat_id,
                "Произошла ошибка. Попробуй отправить сообщение ещё раз."
            )
        except Exception:
            pass

    return {"ok": True}


@app.get("/test-avito")
async def test_avito():
    try:
        result = await search_avito({
            "brand": "Toyota",
            "model": "Camry",
            "budget": "2000000",
            "year": "2018-2023",
            "mileage": "100000",
            "city": "Москва"
        })

        return {
            "ok": True,
            "total": result.get("total"),
            "listings_count": len(result.get("listings", []))
        }

    except Exception:
        logger.exception("Тест API.SH не прошёл")
        raise HTTPException(
            status_code=500,
            detail="Ошибка тестового поиска"
        )
