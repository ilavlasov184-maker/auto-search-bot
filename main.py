import os
import logging

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel
from openai import AsyncOpenAI

logging.basicConfig(level=logging.INFO)

app = FastAPI()

client = AsyncOpenAI(
    api_key=os.environ["OPENAI_API_KEY"]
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
            model=os.getenv(
                "OPENAI_MODEL",
                "gpt-4.1-mini"
            ),
            instructions=(
                "Ты дружелюбный ИИ-консультант "
                "по подбору автомобилей. "
                "Помогай выбирать японские, "
                "корейские и отечественные машины. "
                "Уточняй бюджет, год и город. "
                "Не выдумывай реальные объявления."
            ),
            input=data.message
        )

        return {
            "answer": response.output_text
        }

except Exception:
        logging.exception("Ошибка OpenAI API")

        raise HTTPException(
            status_code=500,
            detail="Ошибка обработки запроса. "
                   "Проверьте журналы сервера."
        )
