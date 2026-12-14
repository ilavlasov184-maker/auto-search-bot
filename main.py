import os
import logging
import json

from fastapi import FastAPI, Request, HTTPException
from openai import AsyncOpenAI

logging.basicConfig(level=logging.INFO)

app = FastAPI()

client = AsyncOpenAI(
    api_key=os.environ["GROQ_API_KEY"],
    base_url="https://api.groq.com/openai/v1"
)


@app.get("/health")
async def health():
    return {"status": "ok"}


@app.post("/chat")
async def chat(request: Request):
    try:
        data = await request.json()

        # Временно изучаем структуру запроса PuzzleBot
        safe_data = {
            key: ("<текст сообщения скрыт>" if key.lower() in
                  ["message", "text"] else value)
            for key, value in data.items()
        }
        logging.info("PUZZLEBOT DATA: %s", json.dumps(
            safe_data, ensure_ascii=False
        ))

        message = data.get("message") or data.get("text")

        if not message:
            raise HTTPException(
                status_code=400,
                detail="В запросе не найден текст сообщения"
            )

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

        return {"answer": response.output_text}

    except HTTPException:
        raise
    except Exception:
        logging.exception("Ошибка обработки запроса")
        raise HTTPException(
            status_code=500,
            detail="Ошибка обработки запроса"
        )
            detail="Ошибка обработки запроса. Проверьте журналы сервера."
        )
