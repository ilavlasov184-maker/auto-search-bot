import os
import logging

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel
from openai import AsyncOpenAI

logging.basicConfig(level=logging.INFO)

app = FastAPI()

client = AsyncOpenAI(
    api_key=os.environ["GROQ_API_KEY"],
    base_url="https://api.groq.com/openai/v1"
)


class Message(BaseModel):
    message: str


@app.get("/health")
async def health():
    return {"status": "ok"}


@app.post("/chat")
async def chat(data: Message):
    try:
        response = await client.responses.create(
            model="openai/gpt-oss-20b",
            instructions=(
                "Ты дружелюбный ИИ-консультант по подбору автомобилей. "
                "Помогай выбирать японские, корейские и отечественные машины. "
                "Уточняй бюджет, год выпуска и город. "
                "Не выдумывай реальные объявления. "
                "Отвечай на русском языке."
            ),
            input=data.message
        )

        return {"answer": response.output_text}

    except Exception:
        logging.exception("Ошибка Groq API")
        raise HTTPException(
            status_code=500,
            detail="Ошибка обработки запроса. Проверьте журналы сервера."
        )
