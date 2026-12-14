import asyncio
import json
import os
import random
import secrets
import sqlite3
import string
from datetime import datetime, timezone

from aiogram import Bot, Dispatcher, F
from aiogram.filters import CommandStart, Command
from aiogram.types import Message, CallbackQuery
from aiogram.utils.keyboard import InlineKeyboardBuilder

TOKEN = os.getenv("BOT_TOKEN", "").strip()
DB_PATH = os.getenv("ZERO_CASE_DB", "zero_case.sqlite3")

if not TOKEN:
    raise RuntimeError("Не задан BOT_TOKEN. Добавьте токен в переменные окружения.")

dp = Dispatcher()

# Все дела создаются из проверенных шаблонов: у каждой истории есть однозначное решение.
FIRST_NAMES = ["Алексей", "Марина", "Денис", "Ирина", "Максим", "Ольга", "Павел", "Анна", "Роман", "Елена"]
LAST_NAMES = ["Соколов", "Орлова", "Кузнецов", "Волкова", "Морозов", "Петрова", "Лебедев", "Смирнова"]
LOCATIONS = ["офис компании", "небольшая галерея", "частная клиника", "склад магазина", "административное здание"]

CASE_TEMPLATES = [
    {
        "title": "Пропавший телефон",
        "intro": "Из кабинета компании исчез дорогой телефон. В помещении в течение дня находились три человека.",
        "object": "телефон",
        "motive": "Ему срочно нужны были деньги, и он знал стоимость телефона.",
        "innocent_motives": [
            "Он хотел получить повышение и боялся неприятностей.",
            "Она недавно спорила с руководителем из-за графика.",
            "Он был занят обычной работой и не имел доступа к кабинету."
        ],
        "clue": "В журнале доступа указано, что именно этот человек заходил в кабинет в период пропажи.",
        "extra": "На столе осталась записка с временем, совпадающим с записью доступа.",
        "witness": "Свидетель видел этого человека возле кабинета незадолго до обнаружения пропажи."
    },
    {
        "title": "Кража в офисе",
        "intro": "После рабочего дня из запертого офиса пропал конверт с наличными. Доступ к помещению имели три сотрудника.",
        "object": "конверт с деньгами",
        "motive": "У него был личный долг, о котором он недавно говорил коллеге.",
        "innocent_motives": [
            "Она готовила квартальный отчёт и задержалась по работе.",
            "Он забирал личные вещи и сразу ушёл домой.",
            "Она ждала курьера у главного входа."
        ],
        "clue": "В журнале электронного замка зафиксирован его вход в комнату в нужный промежуток времени.",
        "extra": "Его объяснение времени ухода не совпадает с отметкой охраны.",
        "witness": "Коллега подтвердил, что видел его возле комнаты с конвертом."
    },
    {
        "title": "Исчезновение документов",
        "intro": "Из архива пропала папка с важными договорами. Следов взлома не обнаружено.",
        "object": "папка с договорами",
        "motive": "Он хотел скрыть ошибку в документах, которая могла стоить ему работы.",
        "innocent_motives": [
            "Она пришла за копиями обычных документов.",
            "Он проводил плановую проверку архива.",
            "Она искала папку другого отдела."
        ],
        "clue": "Журнал выдачи архива показывает, что папку последним запрашивал именно этот человек.",
        "extra": "В его объяснении перепутан номер архивной полки.",
        "witness": "Сотрудник архива видел его с папкой незадолго до исчезновения."
    },
    {
        "title": "Подмена посылки",
        "intro": "В пункте выдачи обнаружили, что содержимое дорогой посылки заменили. В смене работали три человека.",
        "object": "содержимое посылки",
        "motive": "Он знал о высокой стоимости заказа и рассчитывал быстро продать вещь.",
        "innocent_motives": [
            "Она оформляла возвраты по инструкции.",
            "Он принимал обычные доставки.",
            "Она занималась уборкой помещения."
        ],
        "clue": "В системе учёта именно его учётная запись открывала ячейку с посылкой.",
        "extra": "Он назвал время открытия ячейки, которое не совпадает с журналом.",
        "witness": "Коллега видел его возле зоны хранения в нужный промежуток."
    }
]

def db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    with db() as con:
        con.execute("""CREATE TABLE IF NOT EXISTS users(
            user_id INTEGER PRIMARY KEY, username TEXT, first_name TEXT,
            dollars INTEGER DEFAULT 0, xp INTEGER DEFAULT 0, level INTEGER DEFAULT 1,
            reputation INTEGER DEFAULT 0, solved INTEGER DEFAULT 0, active_case TEXT,
            created_at TEXT
        )""")
        con.execute("""CREATE TABLE IF NOT EXISTS rooms(
            code TEXT PRIMARY KEY, owner_id INTEGER, mode TEXT, case_json TEXT,
            status TEXT DEFAULT 'waiting', created_at TEXT
        )""")
        con.execute("""CREATE TABLE IF NOT EXISTS room_members(
            code TEXT, user_id INTEGER, score INTEGER DEFAULT 0,
            PRIMARY KEY(code, user_id)
        )""")

def ensure_user(user_id, username, first_name):
    with db() as con:
        con.execute("""INSERT OR IGNORE INTO users
            (user_id, username, first_name, created_at)
            VALUES (?, ?, ?, ?)""",
            (user_id, username or "", first_name or "Детектив", datetime.now(timezone.utc).isoformat()))
        con.execute("UPDATE users SET username=?, first_name=? WHERE user_id=?",
                    (username or "", first_name or "Детектив", user_id))

def get_user(user_id):
    with db() as con:
        return con.execute("SELECT * FROM users WHERE user_id=?", (user_id,)).fetchone()

def update_user(user_id, **fields):
    allowed = {"dollars", "xp", "level", "reputation", "solved", "active_case"}
    fields = {k: v for k, v in fields.items() if k in allowed}
    if not fields:
        return
    sql = ", ".join(f"{k}=?" for k in fields)
    with db() as con:
        con.execute(f"UPDATE users SET {sql} WHERE user_id=?", (*fields.values(), user_id))

def level_for_xp(xp):
    return max(1, xp // 100 + 1)

def make_case():
    template = random.choice(CASE_TEMPLATES)
    names = random.sample(FIRST_NAMES, 3)
    surnames = random.sample(LAST_NAMES, 3)
    people = []
    culprit_idx = random.randrange(3)
    for i in range(3):
        person = {
            "name": f"{names[i]} {surnames[i]}",
            "role": ["сотрудник", "менеджер", "охранник"][i],
            "motive": template["motive"] if i == culprit_idx else template["innocent_motives"][i],
            "statement": (
                "Я заходил туда в нужное время, но ничего не брал."
                if i == culprit_idx else
                random.choice([
                    "Я был занят своими обязанностями и ничего подозрительного не видел.",
                    "Я ненадолго выходил из здания, затем вернулся.",
                    "Я находился в другой части здания."
                ])
            )
        }
        people.append(person)

    case_id = secrets.token_hex(4).upper()
    evidence = [
        {"name": "Журнал доступа", "description": template["clue"], "points_to": culprit_idx},
        {"name": "Несовпадение в показаниях", "description": template["extra"], "points_to": culprit_idx},
        {"name": "Свидетель", "description": template["witness"], "points_to": culprit_idx},
    ]
    random.shuffle(evidence)
    return {
        "id": case_id, "title": template["title"], "intro": template["intro"],
        "location": random.choice(LOCATIONS), "object": template["object"],
        "suspects": people, "evidence": evidence, "culprit": culprit_idx,
        "found": [], "interviewed": [], "created_at": datetime.now(timezone.utc).isoformat()
    }

def main_menu():
    kb = InlineKeyboardBuilder()
    for text, data in [
        ("📁 Новое дело", "new_case"), ("👤 Профиль", "profile"),
        ("🤝 Кооператив", "coop"), ("⚖️ Соревнование", "competition"),
        ("🏆 Рейтинг", "rating"), ("❓ Помощь", "help")
    ]:
        kb.button(text=text, callback_data=data)
    kb.adjust(2, 2, 2)
    return kb.as_markup()

def case_keyboard(case):
    kb = InlineKeyboardBuilder()
    for i, item in enumerate(case["evidence"]):
        if i not in case["found"]:
            kb.button(text=f"🔍 Изучить: {item['name']}", callback_data=f"evidence:{i}")
    for i, person in enumerate(case["suspects"]):
        if i not in case["interviewed"]:
            kb.button(text=f"🗣 Допросить: {person['name']}", callback_data=f"interview:{i}")
    kb.button(text="⚖️ Выдвинуть обвинение", callback_data="accuse_menu")
    kb.button(text="🏠 Главное меню", callback_data="home")
    kb.adjust(1)
    return kb.as_markup()

def case_text(case):
    return (
        f"📁 <b>Дело №{case['id']}: {case['title']}</b>\n\n"
        f"{case['intro']}\n\n"
        f"📍 Место: {case['location']}\n"
        f"🔎 Пропало: {case['object']}\n\n"
        "<b>Подозреваемые:</b>\n" +
        "\n".join(f"{i+1}. {p['name']} — {p['role']}" for i, p in enumerate(case["suspects"])) +
        "\n\nИзучайте улики и опрашивайте подозреваемых. Затем выдвиньте обвинение."
    )

def save_active(user_id, case):
    update_user(user_id, active_case=json.dumps(case, ensure_ascii=False))

async def send_case(target, user_id, case):
    save_active(user_id, case)
    await target.answer(case_text(case), reply_markup=case_keyboard(case), parse_mode="HTML")

@dp.message(CommandStart())
async def start(message: Message):
    ensure_user(message.from_user.id, message.from_user.username, message.from_user.first_name)
    await message.answer(
        "🔎 <b>ZERO CASE</b>\nТвоя работа — раскрывать дела, проверять показания и доказывать выводы.\n\n"
        "Добро пожаловать в детективное агентство.",
        reply_markup=main_menu(), parse_mode="HTML"
    )

@dp.message(Command("menu"))
async def menu_cmd(message: Message):
    ensure_user(message.from_user.id, message.from_user.username, message.from_user.first_name)
    await message.answer("🔎 Главное меню", reply_markup=main_menu())

@dp.callback_query(F.data == "home")
async def home(call: CallbackQuery):
    await call.message.answer("🔎 Главное меню", reply_markup=main_menu())
    await call.answer()

@dp.callback_query(F.data == "new_case")
async def new_case(call: CallbackQuery):
    user = get_user(call.from_user.id)
    if not user:
        ensure_user(call.from_user.id, call.from_user.username, call.from_user.first_name)
    case = make_case()
    await send_case(call.message, call.from_user.id, case)
    await call.answer("Новое дело создано")

@dp.callback_query(F.data.startswith("evidence:"))
async def evidence(call: CallbackQuery):
    user = get_user(call.from_user.id)
    if not user or not user["active_case"]:
        await call.answer("Сначала начните новое дело.", show_alert=True)
        return
    case = json.loads(user["active_case"])
    idx = int(call.data.split(":")[1])
    if idx in case["found"] or idx not in range(len(case["evidence"])):
        await call.answer("Эта улика уже изучена.")
        return
    case["found"].append(idx)
    save_active(call.from_user.id, case)
    item = case["evidence"][idx]
    await call.message.answer(f"🔍 <b>{item['name']}</b>\n\n{item['description']}", parse_mode="HTML",
                              reply_markup=case_keyboard(case))
    await call.answer("Улика добавлена в материалы дела")

@dp.callback_query(F.data.startswith("interview:"))
async def interview(call: CallbackQuery):
    user = get_user(call.from_user.id)
    if not user or not user["active_case"]:
        await call.answer("Сначала начните новое дело.", show_alert=True)
        return
    case = json.loads(user["active_case"])
    idx = int(call.data.split(":")[1])
    if idx in case["interviewed"] or idx not in range(len(case["suspects"])):
        await call.answer("Этот человек уже опрошен.")
        return
    case["interviewed"].append(idx)
    save_active(call.from_user.id, case)
    person = case["suspects"][idx]
    text = (f"🗣 <b>Допрос: {person['name']}</b>\n\n"
            f"«{person['statement']}»\n\n"
            f"Мотив/обстоятельства: {person['motive']}")
    await call.message.answer(text, parse_mode="HTML", reply_markup=case_keyboard(case))
    await call.answer("Показания записаны")

@dp.callback_query(F.data == "accuse_menu")
async def accuse_menu(call: CallbackQuery):
    user = get_user(call.from_user.id)
    if not user or not user["active_case"]:
        await call.answer("Нет активного дела.", show_alert=True)
        return
    case = json.loads(user["active_case"])
    kb = InlineKeyboardBuilder()
    for i, p in enumerate(case["suspects"]):
        kb.button(text=p["name"], callback_data=f"accuse:{i}")
    kb.button(text="↩️ Назад", callback_data="back_case")
    kb.adjust(1)
    await call.message.answer("Кого обвиняешь? Выбери подозреваемого:", reply_markup=kb.as_markup())
    await call.answer()

@dp.callback_query(F.data == "back_case")
async def back_case(call: CallbackQuery):
    user = get_user(call.from_user.id)
    if user and user["active_case"]:
        case = json.loads(user["active_case"])
        await call.message.answer(case_text(case), reply_markup=case_keyboard(case), parse_mode="HTML")
    await call.answer()

@dp.callback_query(F.data.startswith("accuse:"))
async def accuse(call: CallbackQuery):
    user = get_user(call.from_user.id)
    if not user or not user["active_case"]:
        await call.answer("Нет активного дела.", show_alert=True)
        return
    case = json.loads(user["active_case"])
    idx = int(call.data.split(":")[1])
    if idx not in range(len(case["suspects"])):
        await call.answer("Некорректный выбор.")
        return
    if len(case["found"]) < 2 or len(case["interviewed"]) < 1:
        await call.answer("Сначала изучи хотя бы 2 улики и опроси 1 подозреваемого.", show_alert=True)
        return
    if idx == case["culprit"]:
        # Grade depends on how much evidence was gathered.
        grade = "S" if len(case["found"]) == 3 and len(case["interviewed"]) == 3 else "A"
        reward = 100 if grade == "S" else 70
        xp_gain = 50 if grade == "S" else 35
        update_user(call.from_user.id,
                    dollars=user["dollars"] + reward,
                    xp=user["xp"] + xp_gain,
                    level=level_for_xp(user["xp"] + xp_gain),
                    reputation=user["reputation"] + (10 if grade == "S" else 6),
                    solved=user["solved"] + 1,
                    active_case=None)
        result = (f"✅ <b>Дело раскрыто!</b>\nОценка: <b>{grade}</b>\n"
                  f"Награда: <b>${reward}</b>\nОпыт: <b>+{xp_gain}</b>\n"
                  f"Репутация: <b>+{10 if grade == 'S' else 6}</b>")
    else:
        update_user(call.from_user.id, reputation=max(0, user["reputation"] - 3), active_case=None)
        culprit = case["suspects"][case["culprit"]]["name"]
        result = f"❌ <b>Обвинение неверное.</b>\nВиновник: {culprit}\nРепутация: -3"
    await call.message.answer(result, reply_markup=main_menu(), parse_mode="HTML")
    await call.answer()

@dp.callback_query(F.data == "profile")
async def profile(call: CallbackQuery):
    user = get_user(call.from_user.id)
    if not user:
        ensure_user(call.from_user.id, call.from_user.username, call.from_user.first_name)
        user = get_user(call.from_user.id)
    text = (f"👤 <b>{user['first_name']}</b>\n\n"
            f"🏅 Уровень: {user['level']}\n⭐ Опыт: {user['xp']}\n"
            f"💵 Деньги: ${user['dollars']}\n"
            f"🎖 Репутация: {user['reputation']}\n"
            f"📁 Раскрыто дел: {user['solved']}")
    kb = InlineKeyboardBuilder()
    kb.button(text="↩️ Назад", callback_data="home")
    await call.message.answer(text, reply_markup=kb.as_markup(), parse_mode="HTML")
    await call.answer()

@dp.callback_query(F.data == "help")
async def help_cb(call: CallbackQuery):
    await call.message.answer(
        "❓ <b>Помощь ZERO CASE</b>\n\n"
        "1. Начни новое дело.\n2. Изучай все доступные улики.\n"
        "3. Опрашивай подозреваемых.\n4. Выдвигай обвинение.\n"
        "За полное расследование можно получить оценку S.",
        reply_markup=main_menu(), parse_mode="HTML"
    )
    await call.answer()

@dp.callback_query(F.data == "rating")
async def rating(call: CallbackQuery):
    with db() as con:
        rows = con.execute(
            "SELECT first_name, level, solved, reputation FROM users ORDER BY solved DESC, reputation DESC LIMIT 10"
        ).fetchall()
    lines = ["🏆 <b>ТОП детективов</b>\n"]
    for i, row in enumerate(rows, 1):
        lines.append(f"{i}. {row['first_name']} — ур. {row['level']} · дел: {row['solved']} · реп.: {row['reputation']}")
    await call.message.answer("\n".join(lines), parse_mode="HTML", reply_markup=main_menu())
    await call.answer()

def create_room(user_id, mode):
    code = ''.join(random.choices(string.ascii_uppercase + string.digits, k=6))
    case = make_case()
    with db() as con:
        con.execute("INSERT INTO rooms(code, owner_id, mode, case_json, created_at) VALUES(?,?,?,?,?)",
                    (code, user_id, mode, json.dumps(case, ensure_ascii=False), datetime.now(timezone.utc).isoformat()))
        con.execute("INSERT INTO room_members(code, user_id) VALUES(?,?)", (code, user_id))
    return code

@dp.callback_query(F.data == "coop")
async def coop(call: CallbackQuery):
    code = create_room(call.from_user.id, "coop")
    kb = InlineKeyboardBuilder()
    kb.button(text="▶️ Начать расследование", callback_data=f"roomstart:{code}")
    kb.button(text="🏠 Меню", callback_data="home")
    await call.message.answer(
        f"🤝 <b>Кооперативная комната создана</b>\nКод: <code>{code}</code>\n"
        "Отправь другу команду:\n/join " + code,
        reply_markup=kb.as_markup(), parse_mode="HTML"
    )
    await call.answer()

@dp.callback_query(F.data == "competition")
async def competition(call: CallbackQuery):
    code = create_room(call.from_user.id, "competition")
    kb = InlineKeyboardBuilder()
    kb.button(text="▶️ Начать соревнование", callback_data=f"roomstart:{code}")
    await call.message.answer(
        f"⚖️ <b>Комната соревнования создана</b>\nКод: <code>{code}</code>\n"
        f"Пригласи соперников командой /join {code}.",
        reply_markup=kb.as_markup(), parse_mode="HTML"
    )
    await call.answer()

@dp.message(Command("join"))
async def join_room(message: Message):
    parts = message.text.split(maxsplit=1)
    if len(parts) != 2:
        await message.answer("Использование: /join КОД")
        return
    code = parts[1].strip().upper()
    with db() as con:
        room = con.execute("SELECT * FROM rooms WHERE code=? AND status='waiting'", (code,)).fetchone()
        if not room:
            await message.answer("Комната не найдена или уже запущена.")
            return
        con.execute("INSERT OR IGNORE INTO room_members(code, user_id) VALUES(?,?)",
                    (code, message.from_user.id))
        count = con.execute("SELECT COUNT(*) FROM room_members WHERE code=?", (code,)).fetchone()[0]
    ensure_user(message.from_user.id, message.from_user.username, message.from_user.first_name)
    await message.answer(f"Ты присоединился к комнате {code}. Участников: {count}.")

@dp.callback_query(F.data.startswith("roomstart:"))
async def room_start(call: CallbackQuery):
    code = call.data.split(":", 1)[1]
    with db() as con:
        room = con.execute("SELECT * FROM rooms WHERE code=?", (code,)).fetchone()
        if not room or room["owner_id"] != call.from_user.id:
            await call.answer("Запустить комнату может только её создатель.", show_alert=True)
            return
        con.execute("UPDATE rooms SET status='active' WHERE code=?", (code,))
        members = con.execute("SELECT user_id FROM room_members WHERE code=?", (code,)).fetchall()
    case = json.loads(room["case_json"])
    for member in members:
        try:
            await call.bot.send_message(member["user_id"], case_text(case), parse_mode="HTML")
            await call.bot.send_message(member["user_id"],
                "Изучайте дело. Кооператив: обсуждайте улики вместе. Соревнование: каждый отправляет свой ответ боту через /answer имя_подозреваемого.")
        except Exception:
            pass
    await call.answer("Расследование запущено")

@dp.message(Command("answer"))
async def answer_room(message: Message):
    parts = message.text.split(maxsplit=1)
    if len(parts) != 2:
        await message.answer("Использование: /answer Имя_Фамилия")
        return
    guess = parts[1].replace("_", " ").strip().casefold()
    with db() as con:
        row = con.execute("""SELECT r.code, r.mode, r.case_json FROM rooms r
            JOIN room_members m ON m.code=r.code
            WHERE m.user_id=? AND r.status='active'
            ORDER BY r.created_at DESC LIMIT 1""", (message.from_user.id,)).fetchone()
    if not row:
        await message.answer("У тебя нет активного расследования в комнате.")
        return
    case = json.loads(row["case_json"])
    idx = next((i for i,p in enumerate(case["suspects"]) if p["name"].casefold() == guess), None)
    if idx is None:
        await message.answer("Не нашёл такого подозреваемого. Напиши имя и фамилию через подчёркивание.")
        return
    correct = idx == case["culprit"]
    with db() as con:
        con.execute("UPDATE room_members SET score=? WHERE code=? AND user_id=?",
                    (1 if correct else 0, row["code"], message.from_user.id))
    await message.answer("✅ Верно! Ты раскрыл дело." if correct else "❌ Неверное обвинение.")

async def main():
    init_db()
    bot = Bot(TOKEN)
    print("ZERO CASE запущен.")
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
