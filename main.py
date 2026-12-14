
import os
import logging
import httpx

from fastapi import FastAPI, Request, HTTPException
from openai import AsyncOpenAI

logging.basicConfig(level=logging.INFO)

app = FastAPI()
@app.get("/test-avito")
async def test_avito():
    import os
    import httpx

    api_key = os.environ["REEF_API_KEY"]

    async with httpx.AsyncClient(timeout=60) as client:
        response = await client.post(
            "https://api.reefapi.com/avito/v1/cars/search",
            headers={
                "x-api-key": api_key,
                "content-type": "application/json"
            },
            json={
                "make": "toyota",
                "location": "moskva",
                "page": 1
            }
        )

    return response.json()
client = AsyncOpenAI(
    api_key=os.environ["GROQ_API_KEY"],
    base_url="https://api.groq.com/openai/v1"
)

TELEGRAM_BOT_TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]


@app.get("/health")
async def health():
    return {"status": "ok"}


@app.post("/chat")
async def chat(request: Request):
    try:
        data = await request.json()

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

        response = await client.responses.create(
            model="openai/gpt-oss-20b",
            instructions=(
                "Ты дружелюбный ИИ-консультант по подбору автомобилей. "
                "Помогай выбирать японские, корейские и отечественные машины. "
                "Уточняй бюджет, год выпуска и город. "
                "Не выдумывай реальные объявления. "
                "Отвечай на русском языке."
            ),
            input=str(message)
        )

        answer = response.output_text

        telegram_url = (
            f"https://api.telegram.org/bot"
            f"{TELEGRAM_BOT_TOKEN}/sendMessage"
        )

        async with httpx.AsyncClient(timeout=20) as tg:
            result = await tg.post(
                telegram_url,
                json={
                    "chat_id": chat_id,
                    "text": answer[:4000]
                }
            )
            result.raise_for_status()

            telegram_result = result.json()

            if not telegram_result.get("ok"):
                logging.error("Telegram API rejected message")
                raise HTTPException(
                    status_code=502,
                    detail="Telegram не принял сообщение"
                )

        return {"ok": True}

    except HTTPException:
        raise
    except Exception:
        logging.exception("Ошибка обработки запроса")
        raise HTTPException(
            status_code=500,
            detail="Ошибка обработки запроса"
        )
