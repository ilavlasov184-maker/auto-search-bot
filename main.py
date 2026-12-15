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

        # PuzzleBot передаёт обычные сообщения через подписку
        # «Любое сообщение». Для продолжения поиска используется /more.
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
        command = message.lower()

        if command in ["/start", "/reset", "начать заново"]:
            await delete_user_state(chat_id)
            await save_user_state(chat_id, "brand", {})

            await send_message(
                chat_id,
                "Привет! Я помогу подобрать автомобиль по объявлениям Avito.\n\n"
                + QUESTIONS["brand"]
            )
            return {"ok": True}

        step, answers = await get_user_state(chat_id)

        # Показ следующей страницы объявлений
        if step == "results":
            if command in ["/more", "показать ещё", "показать еще"]:
                current_page = int(answers.get("page", 1))
                next_page = current_page + 1

                answers["page"] = next_page
                await save_user_state(chat_id, "results", answers)
                await show_listings(chat_id, answers, page=next_page)
            else:
                await send_message(
                    chat_id,
                    "Поиск уже выполнен. Отправь /more, чтобы посмотреть "
                    "следующие объявления, или /start для нового поиска."
                )

            return {"ok": True}

        if not step:
            await save_user_state(chat_id, "brand", {})
            await send_message(
                chat_id,
                "Привет! Давай подберём автомобиль.\n\n"
                + QUESTIONS["brand"]
            )
            return {"ok": True}

        answers[step] = message

        if step == "city":
            answers["page"] = 1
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
