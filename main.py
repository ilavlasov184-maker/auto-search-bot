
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


async def send_message(chat_id, text, reply_markup=None):
    payload = {
        "chat_id": chat_id,
        "text": text
    }

    if reply_markup:
        payload["reply_markup"] = reply_markup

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

    return None, {}


async def save_user_state(user_id, step, data):
    async with db_pool.acquire() as conn:
        await conn.execute("""
            INSERT INTO user_search (user_id, step, data)
            VALUES ($1, $2, $3::jsonb)
            ON CONFLICT (user_id)
            DO UPDATE SET step = $2, data = $3::jsonb
        """, user_id, step, json.dumps(data, ensure_ascii=False))


async def delete_user_state(user_id):
    async with db_pool.acquire() as conn:
        await conn.execute(
            "DELETE FROM user_search WHERE user_id = $1",
            user_id
        )


def parse_max_price(value):
    text = value.lower().replace(" ", "").replace(",", ".")
    numbers = re.findall(r"\d+(?:\.\d+)?", text)

    if not numbers:
        return None

    number = float(numbers[-1])

    if "млн" in text or "миллион" in text:
        number *= 1_000_000
    elif "тыс" in text or "тысяч" in text:
        number *= 1_000

    return int(number)


def city_slug(city):
    text = city.lower().strip()

    replacements = {
        "а": "a", "б": "b", "в": "v", "г": "g",
        "д": "d", "е": "e", "ё": "e", "ж": "zh",
        "з": "z", "и": "i", "й": "y", "к": "k",
        "л": "l", "м": "m", "н": "n", "о": "o",
        "п": "p", "р": "r", "с": "s", "т": "t",
        "у": "u", "ф": "f", "х": "kh", "ц": "ts",
        "ч": "ch", "ш": "sh", "щ": "shch", "ы": "y",
        "э": "e", "ю": "yu", "я": "ya", "ь": "",
        "ъ": ""
    }

    result = "".join(replacements.get(c, c) for c in text)
    return re.sub(r"[^a-z0-9]+", "-", result).strip("-")


async def search_avito(data, page=1):
    brand = data.get("brand", "").strip()
    model = data.get("model", "").strip()

    query = " ".join(dict.fromkeys([brand, model]))

    params = {
        "q": query,
        "location": data["city"].strip(),
        "category": "avtomobili",
        "page": page
    }

    max_price = parse_max_price(data.get("budget", ""))

    if max_price:
        params["price_max"] = max_price

    year = data.get("year", "").strip()
    years = re.findall(r"\d{4}", year)

    if len(years) >= 2:
        params["params[164669]"] = f"{years[0]}-{years[1]}"
    elif len(years) == 1:
        params["params[164669]"] = years[0]

    mileage = data.get("mileage", "").strip()
    numbers = re.findall(r"\d+", mileage)

    if numbers:
        params["params[2687]"] = f"-{''.join(numbers)}"

    logging.info("Avito search parameters: %s", params)

    async with httpx.AsyncClient(timeout=120) as client:
        response = await client.get(
            "https://api.api.sh/avito/v1/search",
            headers={"x-api-key": APISH_KEY},
            params=params
        )

    response.raise_for_status()

    result = response.json()

    logging.info(
        "Avito response: total=%s count=%s",
        result.get("total"),
        result.get("count")
    )

    return result


async def show_listings(chat_id, data, page=1):
    result = await search_avito(data, page=page)
    listings = result.get("listings", [])

    if not listings:
        await send_message(
            chat_id,
            "На этой странице больше нет объявлений."
        )
        return

    if page == 1:
        await send_message(
            chat_id,
            f"Нашёл {result.get('total', len(listings))} объявлений. "
            f"Показываю первые {min(5, len(listings))}:"
        )
    else:
        await send_message(
            chat_id,
            f"Страница {page}. Показываю следующие объявления:"
        )

    for item in listings[:5]:
        title = item.get("title", "Автомобиль")
        price = item.get("price_text") or item.get("price", "Цена не указана")
        link = item.get("url", "")
        description = item.get("description", "")

        caption = (
            f"{title}\n"
            f"Цена: {price}\n"
            f"{description[:350]}\n"
            f"{link}"
        )[:1000]

        images = item.get("images") or []
        photo = None

        if images:
            first = images[0]
            photo = first if isinstance(first, str) else first.get("url")

        if photo:
            try:
                await telegram_request("sendPhoto", {
                    "chat_id": chat_id,
                    "photo": photo,
                    "caption": caption
                })
                continue
            except Exception:
                logging.exception("Не удалось отправить фотографию")

        await send_message(chat_id, caption)

    keyboard = {
        "inline_keyboard": [[
            {
                "text": "Показать ещё объявления",
                "callback_data": f"more:{page + 1}"
            }
        ]]
    }

    await send_message(
        chat_id,
        "Посмотреть следующие объявления?",
        reply_markup=keyboard
    )


@app.get("/health")
async def health():
    return {"status": "ok"}


@app.get("/test-avito")
async def test_avito():
    return await search_avito({
        "brand": "Toyota",
        "model": "",
        "city": "Москва",
        "budget": ""
    })


@app.post("/chat")
async def chat(request: Request):
    try:
        data = await request.json()

        # Обработка нажатия inline-кнопки
        callback = data.get("callback_query")

        if callback:
            callback_data = callback.get("data", "")
            callback_user = callback.get("from") or {}
            chat_id = callback_user.get("id")

            if callback_data.startswith("more:") and chat_id:
                try:
                    page = int(callback_data.split(":")[1])
                except (ValueError, IndexError):
                    return {"ok": False}

                step, answers = await get_user_state(chat_id)

                if step != "results":
                    await send_message(
                        chat_id,
                        "Поиск не найден. Отправьте /start."
                    )
                    return {"ok": True}

                await telegram_request("answerCallbackQuery", {
                    "callback_query_id": callback["id"]
                })

                await show_listings(chat_id, answers, page=page)
                return {"ok": True}

        message = data.get("message") or data.get("text")
        user = data.get("user") or {}
        chat_id = user.get("id")

        if not message or not chat_id:
            raise HTTPException(
                status_code=400,
                detail="Не найден текст сообщения или ID пользователя"
            )

        if user.get("is_bot"):
            return {"ok": True, "skipped": "bot message"}

        message = str(message).strip()

        if message.lower() in ["/start", "/reset", "начать заново"]:
            await delete_user_state(chat_id)
            await save_user_state(chat_id, "brand", {})

            await send_message(
                chat_id,
                "Привет! Я помогу подобрать автомобиль по объявлениям Avito.\n\n"
                + QUESTIONS["brand"]
            )

            return {"ok": True}

        step, answers = await get_user_state(chat_id)

                if step == "results":
            if message.lower() in ["/more", "показать ещё", "показать еще"]:
                page = answers.get("page", 1) + 1
                answers["page"] = page
                await save_user_state(chat_id, "results", answers)
                await show_listings(chat_id, answers, page=page)
            else:
                await send_message(
                    chat_id,
                    "Отправь /more, чтобы посмотреть следующие объявления, "
                    "или /start для нового поиска."
                )
            return {"ok": True}

        answers[step] = message

        if step == "city":
            await save_user_state(chat_id, "results", answers)

            await send_message(
                chat_id,
                "Ищу подходящие объявления. Подожди немного..."
            )

            try:
                await show_listings(chat_id, answers, page=1)
            except Exception:
                logging.exception("Ошибка поиска Avito")

                await send_message(
                    chat_id,
                    "Не удалось выполнить поиск. Попробуй позже."
                )

            return {"ok": True}

        next_step = NEXT_FIELDS[step]

        await save_user_state(chat_id, next_step, answers)
        await send_message(chat_id, QUESTIONS[next_step])

        return {"ok": True}

    except HTTPException:
        raise

    except Exception:
        logging.exception("Ошибка обработки сообщения")

        raise HTTPException(
            status_code=500,
            detail="Ошибка обработки сообщения"
        )
