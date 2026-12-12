"""Маленький сервер: берёт данные из МЭШ и отдаёт их приложению.

Переменные окружения (задаются на хостинге, в код их не пишем):
  ACCESS_KEY  секретный ключ, который ты придумываешь сам; без него сервер ничего не отдаёт
  MOS_TOKEN   (необязательно) готовый aupd_token; если нет, войдёшь через /login
  PORT        ставит сам хостинг
"""
import asyncio
import hmac
import html
import os
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from aiohttp import web
from mosdiary import MOSDiaryClient
from mosdiary.exceptions import APIException, TokenExpired

ACCESS_KEY = os.environ.get("ACCESS_KEY", "")
TZ = ZoneInfo("Europe/Moscow")
MONTHS = ["янв", "фев", "мар", "апр", "мая", "июн", "июл", "авг", "сен", "окт", "ноя", "дек"]
DAYS = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"]

# Токен хранится только в памяти сервера и нигде не печатается
state = {"token": os.environ.get("MOS_TOKEN", ""), "task": None}


def check_key(request):
    key = request.query.get("key", "")
    if not ACCESS_KEY or not hmac.compare_digest(key, ACCESS_KEY):
        raise web.HTTPUnauthorized(text="bad key")


def short_date(d):
    return f"{d.day} {MONTHS[d.month - 1]}"


@web.middleware
async def cors(request, handler):
    if request.method == "OPTIONS":
        resp = web.Response()
    else:
        try:
            resp = await handler(request)
        except web.HTTPException as e:
            resp = e
    resp.headers["Access-Control-Allow-Origin"] = "*"
    resp.headers["Access-Control-Allow-Headers"] = "*"
    return resp


async def index(request):
    return web.Response(text="ok")


async def data(request):
    check_key(request)
    if not state["token"]:
        return web.json_response({"error": "login_required"}, status=401)

    today = datetime.now(TZ).date()
    try:
        async with MOSDiaryClient(aupd_token=state["token"]) as diary:
            homework = await diary.get_homework(today, today + timedelta(days=7))
            marks = await diary.get_date_marks(today - timedelta(days=30), today)
            events = await diary.get_schedule_events(today, today)
    except TokenExpired:
        state["token"] = ""
        return web.json_response({"error": "login_required"}, status=401)
    except APIException:
        return web.json_response({"error": "mesh_unavailable"}, status=502)

    out_hw = [
        {
            "id": i,
            "subject": h.subject_name,
            "text": h.homework,
            "due": f"{DAYS[h.date.weekday()]}, {short_date(h.date)}",
        }
        for i, h in enumerate(homework)
    ]

    out_marks = []
    for m in sorted(marks, key=lambda x: x.date, reverse=True):
        try:
            value = int(float(str(m.value).replace(",", ".")))
        except ValueError:
            continue  # не числовые отметки (например "н") пропускаем
        out_marks.append({
            "subject": m.subject_name,
            "mark": value,
            "date": short_date(m.date),
            "what": getattr(m, "control_form_name", "") or "Оценка",
        })

    out_schedule = []
    for e in events:
        out_schedule.append({
            "time": e.start_at.strftime("%H:%M"),
            "subject": getattr(e, "subject_name", None) or getattr(e, "title", "Событие"),
            "room": str(getattr(e, "room_number", "") or getattr(e, "room", "") or ""),
        })

    return web.json_response({"homework": out_hw, "grades": out_marks, "schedule": out_schedule})


async def login(request):
    """Вход в МЭШ без пароля: открываешь ссылку и подтверждаешь вход в Mos ID."""
    check_key(request)
    client = MOSDiaryClient()
    url, expires = await client.start_qr_login()

    async def finish():
        try:
            token, _ = await client.wait_qr_login(expires)
            state["token"] = token
        except Exception:
            pass
        finally:
            await client.close()

    state["task"] = asyncio.create_task(finish())
    page = (
        "<meta name=viewport content='width=device-width,initial-scale=1'>"
        "<body style='font-family:sans-serif;padding:24px;font-size:18px'>"
        "<p>1. Открой ссылку и подтверди вход:</p>"
        f"<p><a href='{html.escape(url)}'>Войти через Mos ID</a></p>"
        "<p>2. Потом вернись в приложение и обнови его.</p></body>"
    )
    return web.Response(text=page, content_type="text/html")


app = web.Application(middlewares=[cors])
app.add_routes([
    web.get("/", index),
    web.get("/api/data", data),
    web.get("/login", login),
])

if __name__ == "__main__":
    web.run_app(app, port=int(os.environ.get("PORT", "8080")))
