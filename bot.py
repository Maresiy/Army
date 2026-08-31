import os
import random
import sqlite3
import threading
from datetime import date
from typing import Any, Dict, List, Optional, Tuple

import telebot
from dotenv import load_dotenv
from telebot import apihelper, types

# ---------- Загрузка конфигурации ----------
load_dotenv()
TOKEN = os.getenv("BOT_TOKEN")
if not TOKEN:
    raise ValueError("Токен не найден. Укажите BOT_TOKEN в файле .env")

PROXY = os.getenv("PROXY")
if PROXY:
    apihelper.proxy = {"http": PROXY, "https": PROXY}

bot = telebot.TeleBot(TOKEN)

# ---------- База данных ----------
DB_NAME = "parrot_army.db"
conn = sqlite3.connect(DB_NAME, check_same_thread=False)
cursor = conn.cursor()
db_lock = threading.Lock()

with db_lock:
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS players (
            user_id INTEGER PRIMARY KEY,
            residents INTEGER DEFAULT 20,
            warriors INTEGER DEFAULT 10,
            defense INTEGER DEFAULT 0
        )
    """)
    # Миграция: добавляем last_new, если колонки нет
    cursor.execute("PRAGMA table_info(players)")
    columns = [col[1] for col in cursor.fetchall()]
    if "last_new" not in columns:
        cursor.execute("ALTER TABLE players ADD COLUMN last_new TEXT")
    conn.commit()

# ---------- Временное хранилище ----------
pending_defend: Dict[int, int] = {}


# ---------- Функции БД ----------
def get_player(user_id: int) -> Dict[str, Any]:
    """Возвращает данные игрока, создавая запись при необходимости."""
    with db_lock:
        cursor.execute(
            "SELECT residents, warriors, defense, last_new FROM players WHERE user_id = ?",
            (user_id,),
        )
        row: Optional[Tuple[int, int, int, Optional[str]]] = cursor.fetchone()
        if row is None:
            cursor.execute("INSERT INTO players (user_id) VALUES (?)", (user_id,))
            conn.commit()
            return {"residents": 20, "warriors": 10, "defense": 0, "last_new": None}
        return {
            "residents": row[0],
            "warriors": row[1],
            "defense": row[2],
            "last_new": row[3],
        }


def update_player(
    user_id: int,
    residents: int,
    warriors: int,
    defense: int,
    last_new: Optional[str] = None,
) -> None:
    """Обновляет данные игрока. Если last_new не задан, берёт текущее из БД."""
    with db_lock:
        if last_new is None:
            cursor.execute("SELECT last_new FROM players WHERE user_id = ?", (user_id,))
            current: Optional[Tuple[Optional[str]]] = cursor.fetchone()
            last_new = current[0] if current else None
        cursor.execute(
            """
            UPDATE players
            SET residents = ?, warriors = ?, defense = ?, last_new = ?
            WHERE user_id = ?
            """,
            (residents, warriors, defense, last_new, user_id),
        )
        conn.commit()


def add_user_to_group(chat_id: int, user_id: int) -> None:
    """Добавляет пользователя в группу."""
    with db_lock:
        cursor.execute(
            "INSERT OR IGNORE INTO groups (chat_id, user_id) VALUES (?, ?)",
            (chat_id, user_id),
        )
        conn.commit()


def get_group_users(chat_id: int) -> List[int]:
    """Возвращает список user_id участников группы."""
    with db_lock:
        cursor.execute("SELECT user_id FROM groups WHERE chat_id = ?", (chat_id,))
        rows: List[Tuple[int]] = cursor.fetchall()
        return [row[0] for row in rows]


# ---------- Вспомогательные функции ----------
def get_settlement_title(residents: int) -> str:
    if residents <= 20:
        return "улочка"
    if residents <= 50:
        return "Большая улица"
    if residents <= 100:
        return "Сельцо"
    if residents <= 200:
        return "деревня"
    if residents <= 500:
        return "система деревень"
    if residents <= 1000:
        return "Малый город"
    if residents <= 5000:
        return "город"
    if residents <= 10000:
        return "крупный город"
    if residents <= 20000:
        return "очень крупный город"
    if residents <= 500000:
        return "система городов"
    if residents <= 1000000:
        return "Маленькая страна"
    if residents <= 5000000:
        return "страна"
    if residents <= 10000000:
        return "большая страна"
    if residents <= 100000000:
        return "великое царство"
    return "империя"


def player_info(user_id: int) -> str:
    p = get_player(user_id)
    residents = int(p["residents"])
    warriors = int(p["warriors"])
    defense = int(p["defense"])
    title = get_settlement_title(residents)
    total_warriors = warriors + defense
    return (
        f"🏰 Ваше поселение: {title}\n"
        f"👥 Жители: {residents}\n"
        f"⚔️ Всего воинов: {total_warriors}\n"
        f"🛡️ В обороне: {defense}\n"
        f"🗡️ Регулярные: {warriors}"
    )


def clear_pending(user_id: int) -> None:
    if user_id in pending_defend:
        del pending_defend[user_id]


# ---------- Обработчики команд ----------
@bot.message_handler(commands=["start"])
def handle_start(message: types.Message) -> None:
    if message.from_user is None:
        return
    user_id = message.from_user.id
    chat_id = message.chat.id
    clear_pending(user_id)
    add_user_to_group(chat_id, user_id)

    p = get_player(user_id)
    residents = int(p["residents"])
    warriors = int(p["warriors"])
    defense = int(p["defense"])
    markup = types.InlineKeyboardMarkup()

    key1 = types.InlineKeyboardButton(
        text="Добавить меня в группу",
        url=f"https://t.me/{bot.get_me().username}?startgroup=true",
    )

    markup.add(key1)
    text = (
        " Добро пожаловать в Армию!\n"
        f"Ваше поселение: {get_settlement_title(residents)}\n"
        f"👥 Жителей: {residents}\n"
        f"⚔️ Воинов: {warriors + defense}\n\n"
        "Доступные команды:\n"
        "/new — новый ход (раз в день)\n"
        "/attack — атаковать другого игрока\n"
        "/defend — управление обороной"
    )
    bot.reply_to(
        message,
        text,
        reply_markup=markup,
    )


@bot.message_handler(commands=["new"])
def handle_new(message: types.Message) -> None:
    if message.from_user is None:
        return
    user_id = message.from_user.id
    chat_id = message.chat.id
    clear_pending(user_id)
    add_user_to_group(chat_id, user_id)

    p = get_player(user_id)
    today = date.today().isoformat()

    if p["last_new"] == today:
        bot.reply_to(message, "❌ Вы уже использовали /new сегодня. Приходите завтра!")
        return

    residents = int(p["residents"])
    warriors = int(p["warriors"])
    defense = int(p["defense"])

    added_warriors = residents // 5
    warriors += added_warriors
    residents = int(residents * 1.1)

    retirement = random.randint(0, residents // 10)
    warriors = max(0, warriors - retirement)

    revolt_msg = ""
    if random.random() < 0.05:
        killed = residents // 10
        if killed > 0:
            residents -= killed
            revolt_msg = f"🔥 Восстание! Погибло {killed} жителей."

    update_player(user_id, residents, warriors, defense, last_new=today)

    title = get_settlement_title(residents)
    total_warriors = warriors + defense
    response = (
        "✅ Новый ход выполнен!\n"
        f"➕ Воинов добавлено: {added_warriors}\n"
        f"📈 Жителей стало: {residents}\n"
        f"👴 В отставку ушло воинов: {retirement}\n"
        f"⚔️ Всего воинов: {total_warriors}\n"
        f"🏰 Теперь это: {title}\n"
        f"{revolt_msg}"
    )
    bot.reply_to(message, response)


@bot.message_handler(commands=["attack"])
def handle_attack(message: types.Message) -> None:
    if message.from_user is None:
        return
    user_id = message.from_user.id
    chat_id = message.chat.id
    clear_pending(user_id)
    add_user_to_group(chat_id, user_id)

    p = get_player(user_id)
    warriors = int(p["warriors"])
    if warriors <= 0:
        bot.reply_to(message, "❌ У вас нет регулярных воинов для атаки!")
        return

    targets = [uid for uid in get_group_users(chat_id) if uid != user_id]
    if not targets:
        bot.reply_to(
            message,
            "😕 Некого атаковать. В группе пока нет других известных участников.",
        )
        return

    keyboard = types.InlineKeyboardMarkup(row_width=2)
    for target_id in targets:
        try:
            target_name = (
                bot.get_chat_member(chat_id, target_id).user.username
                or f"ID {target_id}"
            )
        except Exception:
            target_name = f"ID {target_id}"
        keyboard.add(
            types.InlineKeyboardButton(
                text=target_name, callback_data=f"attack:{target_id}"
            )
        )

    bot.send_message(chat_id, "⚔️ Выберите цель для атаки:", reply_markup=keyboard)


@bot.callback_query_handler(func=lambda call: call.data.startswith("attack:"))
def handle_attack_callback(call: types.CallbackQuery) -> None:
    if call.message is None or call.from_user is None or call.data is None:
        return
    attacker_id = call.from_user.id
    defender_id = int(call.data.split(":")[1])
    chat_id = call.message.chat.id

    if attacker_id == defender_id:
        bot.answer_callback_query(call.id, "Нельзя атаковать самого себя!")
        return

    result_message = perform_attack(attacker_id, defender_id)
    bot.edit_message_text(
        chat_id=chat_id, message_id=call.message.message_id, text=result_message
    )
    bot.answer_callback_query(call.id)


def perform_attack(attacker_id: int, defender_id: int) -> str:
    a = get_player(attacker_id)
    d = get_player(defender_id)

    a_warriors = int(a["warriors"])
    d_defense = int(d["defense"])
    a_residents = int(a["residents"])
    d_residents = int(d["residents"])
    d_warriors = int(d["warriors"])

    if a_warriors <= 0:
        return "❌ У вас нет воинов для атаки!"

    # Полная победа: нет обороны или преимущество > 3:1
    if d_defense == 0:
        # Без обороны — автоматическая победа
        killed_res = d_residents // 3
        captured_res = d_residents - killed_res
        a_residents += captured_res
        d_residents = 0
        d_defense = 0

        update_player(attacker_id, a_residents, a_warriors, int(a["defense"]))
        update_player(defender_id, d_residents, d_warriors, d_defense)

        return (
            "🏆 Полная победа! Защитник не оказал сопротивления.\n"
            f"☠️ Убито жителей: {killed_res}\n"
            f"🧑‍🤝‍🧑 Захвачено жителей: {captured_res}\n"
            f"Теперь у вас жителей: {a_residents}"
        )

    ratio = a_warriors / d_defense

    if ratio > 3:
        # Преимущество > 3:1 — полная победа
        killed_res = d_residents // 3
        captured_res = d_residents - killed_res
        a_residents += captured_res
        d_residents = 0
        d_defense = 0

        update_player(attacker_id, a_residents, a_warriors, int(a["defense"]))
        update_player(defender_id, d_residents, d_warriors, d_defense)

        return (
            "🏆 Полная победа! Защитник не оказал сопротивления.\n"
            f"☠️ Убито жителей: {killed_res}\n"
            f"🧑‍🤝‍🧑 Захвачено жителей: {captured_res}\n"
            f"Теперь у вас жителей: {a_residents}"
        )

    # Обычные исходы с вероятностями
    if ratio > 1.5:
        chance = 0.75
    elif ratio > 1:
        chance = 0.5
    elif ratio > 2 / 3:
        chance = 0.25
    else:
        chance = 0.0

    if random.random() > chance:
        lost_captured = a_warriors // 3
        lost_killed = a_warriors // 3
        a_warriors = max(0, a_warriors - lost_captured - lost_killed)

        update_player(attacker_id, a_residents, a_warriors, int(a["defense"]))

        return (
            "💔 Поражение!\n"
            f"⚔️ Ваши потери: убито {lost_killed}, взято в плен {lost_captured}\n"
            f"👥 У вас осталось воинов: {a_warriors}"
        )

    # Победа атакующего
    captured_war = d_defense // 3
    killed_war = d_defense // 3
    d_defense = max(0, d_defense - captured_war - killed_war)

    killed_res = d_residents // 3
    captured_res = d_residents // 3
    d_residents -= killed_res + captured_res

    a_residents += captured_res
    a_warriors += captured_war

    update_player(attacker_id, a_residents, a_warriors, int(a["defense"]))
    update_player(defender_id, d_residents, d_warriors, d_defense)

    return (
        "🏆 Победа!\n"
        f"🛡️ Потери защитника: воинов убито {killed_war}, взято в плен {captured_war}\n"
        f"☠️ Убито жителей: {killed_res}\n"
        f"🧑‍🤝‍🧑 Захвачено жителей: {captured_res}\n"
        f"👥 Теперь у вас жителей: {a_residents}, воинов: {a_warriors + int(a['defense'])}"
    )


@bot.message_handler(commands=["defend"])
def handle_defend(message: types.Message) -> None:
    if message.from_user is None:
        return
    user_id = message.from_user.id
    chat_id = message.chat.id
    clear_pending(user_id)
    add_user_to_group(chat_id, user_id)

    bot.send_message(chat_id, player_info(user_id))
    bot.send_message(
        chat_id,
        "🔁 Введите число воинов для перемещения:\n"
        "• Положительное число – перевести из регулярных в оборону\n"
        "• Отрицательное число – перевести из обороны в регулярные",
    )
    pending_defend[user_id] = chat_id


@bot.message_handler(
    func=lambda message: (
        message.from_user is not None
        and message.from_user.id in pending_defend
        and message.text is not None
        and not message.text.startswith("/")
    )
)
def handle_defend_move(message: types.Message) -> None:
    if message.from_user is None or message.text is None:
        return
    user_id = message.from_user.id
    chat_id = pending_defend[user_id]

    try:
        amount = int(message.text.strip())
    except ValueError:
        bot.send_message(chat_id, "❌ Нужно ввести целое число. Попробуйте ещё раз:")
        return

    p = get_player(user_id)
    residents = int(p["residents"])
    warriors = int(p["warriors"])
    defense = int(p["defense"])

    if amount > 0:
        if amount > warriors:
            bot.send_message(
                chat_id,
                f"❌ У вас только {warriors} регулярных воинов. Введите другое число:",
            )
            return
        warriors -= amount
        defense += amount
        bot.send_message(
            chat_id,
            f"✅ Переведено {amount} воинов в оборону.\n" + player_info(user_id),
        )
    elif amount < 0:
        need = -amount
        if need > defense:
            bot.send_message(
                chat_id,
                f"❌ У вас только {defense} воинов в обороне. Введите другое число:",
            )
            return
        defense -= need
        warriors += need
        bot.send_message(
            chat_id,
            f"✅ Переведено {need} воинов из обороны в регулярные.\n"
            + player_info(user_id),
        )
    else:
        bot.send_message(chat_id, "0 воинов – ничего не перемещено.")

    update_player(user_id, residents, warriors, defense)
    del pending_defend[user_id]


# ---------- Запуск ----------
if __name__ == "__main__":
    print("Бот запущен...")
    bot.polling(none_stop=True, interval=0)
