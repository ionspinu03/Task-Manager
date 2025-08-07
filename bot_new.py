import json
import os
import asyncio
import logging
import time
from logging.handlers import RotatingFileHandler
from datetime import datetime
from collections import deque
from functools import lru_cache
from typing import List, Dict, Any, Optional, Tuple, Union
from contextlib import contextmanager
from tenacity import retry, stop_after_attempt, wait_exponential

from aiogram import Bot, Dispatcher, types
from aiogram.types import (ReplyKeyboardMarkup, KeyboardButton,
                           InlineKeyboardMarkup, InlineKeyboardButton)
from aiogram.utils import executor
from aiogram.dispatcher import FSMContext
from aiogram.contrib.fsm_storage.memory import MemoryStorage
from aiogram.dispatcher.filters.state import State, StatesGroup
from aiogram.types import CallbackQuery
from aiogram.dispatcher.middlewares import BaseMiddleware
from dowloandtask import refresh_tasks



TOKEN = "7239525848:AAEGNty429yNAzuLgvkX2OvlXH9fUlMPtv0"
HELPDESK_CHAT_ID = 706792232
LOG_FILE = 'bot.log'
AUDIT_LOG_FILE = os.path.join(os.path.dirname(__file__), 'audit_log.json')
TASKS_FILE = os.path.join(os.path.dirname(__file__), 'task.json')
USERS_FILE = 'users.json'


if os.path.exists(TASKS_FILE):
    if not os.access(TASKS_FILE, os.W_OK):
        (f"Nu am drepturi de scriere pentru {TASKS_FILE}")

else:
    (f"Fișierul {TASKS_FILE} nu există, va fi creat")


bot = Bot(token=TOKEN)
storage = MemoryStorage()
dp = Dispatcher(bot, storage=storage)



def setup_logging():
    logging.basicConfig(
        level=logging.INFO,
        format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
        handlers=[
            RotatingFileHandler(LOG_FILE, maxBytes=5 * 1024 * 1024, backupCount=3),
            logging.StreamHandler()
        ]
    )


setup_logging()
logger = logging.getLogger(__name__)



class TaskAssignment(StatesGroup):
    waiting_for_technician = State()
    waiting_for_task = State()


class TaskStatus:
    OPEN = "OPEN"
    ACCEPTED = "ACCEPTAT"
    IN_PROGRESS = "IN_PROGRESS"
    WAITING_CMAC = "WAITING_FOR_CMAC"
    COMPLETED = "FINALIZAT"
    REJECTED = "REFUZAT"



class JSONFileManager:
    @staticmethod
    def read_json(file_path: str) -> List[Dict]:
        if not os.path.exists(file_path):
            return []
        try:
            with open(file_path, 'r', encoding='utf-8') as f:
                content = f.read().strip()
                if not content:
                    return []


                try:
                    data = json.loads(content)
                    return [data] if isinstance(data, dict) else data
                except json.JSONDecodeError:

                    try:
                        return [json.loads(line) for line in content.splitlines() if line.strip()]
                    except json.JSONDecodeError as e:
                        logger.error(f"Malformed JSON in {file_path}: {str(e)}")

                        data = []
                        for line in content.splitlines():
                            try:
                                if line.strip():
                                    data.append(json.loads(line))
                            except json.JSONDecodeError:
                                continue
                        return data
        except Exception as e:
            logger.error(f"Error reading {file_path}: {str(e)}")
            return []

    @staticmethod
    def write_json(file_path: str, data: Any):
        try:
            os.makedirs(os.path.dirname(file_path), exist_ok=True)
            with open(file_path, 'w', encoding='utf-8') as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
        except Exception as e:
            logger.error(f"Error writing to {file_path}: {str(e)}")
            raise

    @staticmethod
    def read_json_lines(file_path: str) -> List[Dict]:
        if not os.path.exists(file_path):
            return []
        try:
            with open(file_path, 'r', encoding='utf-8') as f:
                return [json.loads(line) for line in f]
        except Exception as e:
            logger.error(f"Error reading lines from {file_path}: {str(e)}")
            return []

    @staticmethod
    def write_json_lines(file_path: str, data: List[Dict]):
        try:

            dir_name = os.path.dirname(file_path)
            if dir_name and not os.path.exists(dir_name):
                os.makedirs(dir_name)
                logger.info(f"Director creat: {dir_name}")


            temp_file = file_path + '.tmp'
            with open(temp_file, 'w', encoding='utf-8') as f:
                for item in data:
                    f.write(json.dumps(item, ensure_ascii=False) + "\n")


            if os.path.exists(file_path):
                os.remove(file_path)
            os.rename(temp_file, file_path)

            logger.info(f"Date scrise cu succes în {file_path}")
        except Exception as e:
            logger.error(f"Eroare critică la scriere: {str(e)}")
            if os.path.exists(temp_file):
                os.remove(temp_file)
            raise

    @staticmethod
    def append_to_json(file_path: str, data: Dict):
        try:
            existing = JSONFileManager.read_json(file_path)
            existing.append(data)
            JSONFileManager.write_json(file_path, existing)
        except Exception as e:
            logger.error(f"Error appending to {file_path}: {str(e)}")
            raise



@contextmanager
def json_file_context(file_path: str, mode: str = 'r'):
    try:
        if mode == 'r':
            data = JSONFileManager.read_json(file_path)
            yield data
        elif mode == 'w':
            data = []
            yield data
            JSONFileManager.write_json(file_path, data)
    except Exception as e:
        logger.error(f"Error in file context for {file_path}: {str(e)}")
        raise



@lru_cache(maxsize=32)
def get_cached_user_by_id(user_id: int) -> Optional[Dict]:
    users = JSONFileManager.read_json(USERS_FILE)
    for user in users:
        if user.get("id") == user_id:
            return user
    return None


@lru_cache(maxsize=128)
def get_cached_technicians() -> List[Dict]:
    users = JSONFileManager.read_json(USERS_FILE)
    return [user for user in users if user.get("function", "").lower() == "tehnic"]



def get_user_name_by_id(user_id: int) -> str:
    user = get_cached_user_by_id(user_id)
    return user.get("name", "N/A") if user else "N/A"


def calculate_time_difference(start_time_str: str, end_time_str: str) -> str:
    try:
        time_format = "%Y-%m-%d %H:%M:%S"
        start_time = datetime.strptime(start_time_str, time_format)
        end_time = datetime.strptime(end_time_str, time_format)
        delta = end_time - start_time
        total_seconds = delta.total_seconds()
        hours = int(total_seconds // 3600)
        minutes = int((total_seconds % 3600) // 60)
        return f"{hours}h {minutes}m"
    except Exception:
        return "N/A"


async def get_task_from_db(task_nr: str) -> Tuple[Optional[Dict], Optional[List[Dict]]]:
    tasks = JSONFileManager.read_json_lines(TASKS_FILE)
    task = next((t for t in tasks if str(t.get("Nr task")) == str(task_nr)), None)
    return task, tasks



notification_queue = deque()


async def notification_worker():
    while True:
        if notification_queue:
            chat_id, message, parse_mode, reply_markup = notification_queue.popleft()
            try:
                await bot.send_message(
                    chat_id=chat_id,
                    text=message,
                    parse_mode=parse_mode,
                    reply_markup=reply_markup
                )
            except Exception as e:
                logger.error(f"Failed to send notification: {str(e)}")
                notification_queue.appendleft((chat_id, message, parse_mode, reply_markup))
        await asyncio.sleep(1)

async def notification_worker():
    logger.info("Worker notificări pornit")
    while True:
        if notification_queue:
            chat_id, message, parse_mode, reply_markup = notification_queue.popleft()
            try:
                await bot.send_message(
                    chat_id=chat_id,
                    text=message,
                    parse_mode=parse_mode,
                    reply_markup=reply_markup
                )
            except Exception as e:
                logger.error(f"Failed to send notification: {str(e)}")
                notification_queue.appendleft((chat_id, message, parse_mode, reply_markup))
        await asyncio.sleep(1)

async def on_startup(dp):
    logger.info("Pornire bot - initializare worker notificări")
    asyncio.create_task(notification_worker())

@retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=1, min=4, max=10))
async def send_important_notification(chat_id: int, text: str):
    await bot.send_message(chat_id=chat_id, text=text)

async def notify_helpdesk(task_nr: str, technician_id: int, comment: str, location: str):
    try:
        technician_name = get_user_name_by_id(technician_id)

        message = (
            f"*Task Finalizat*\n\n"
            f"*ID*: {task_nr}\n"
            f"*Locație*: {location}\n"
            f"*Tehnician*: {technician_name}\n"
            f"*Comentariu*: {comment}\n"
            f"*Finalizat la*: {datetime.now().strftime('%H:%M %d.%m.%Y')}"
        )

        notification_queue.append((HELPDESK_CHAT_ID, message, "Markdown", None))

    except Exception as e:
        logger.error(f"Error preparing helpdesk notification: {str(e)}")
        fallback_msg = f"Task #{task_nr} finalizat de {technician_name} la {location}"
        notification_queue.append((HELPDESK_CHAT_ID, fallback_msg, None, None))


class LoggingMiddleware(BaseMiddleware):
    async def __call__(self, handler, event, data):
        start_time = time.time()
        try:
            result = await handler(event, data)
            duration = time.time() - start_time
            logger.info(f"Handler {handler.__name__} executed in {duration:.2f}s")
            return result
        except Exception as e:
            logger.error(f"Error in handler {handler.__name__}: {str(e)}")
            raise


dp.middleware.setup(LoggingMiddleware())


def log_action(user_id: int, action_type: str, task_data: Dict[str, Any], changes: Dict[str, Any] = None):
    log_entry = {
        "timestamp": datetime.now().isoformat(),
        "user_id": user_id,
        "action": action_type,
        "task_id": task_data.get("Nr task"),
        "old_data": task_data.copy() if changes else None,
        "changes": changes,
        "current_status": task_data.get("PROGRESS")
    }
    JSONFileManager.append_to_json(AUDIT_LOG_FILE, log_entry)



def create_keyboard(function: str) -> ReplyKeyboardMarkup:
    buttons_by_function = {
        "tehnic": ["Open", "Waiting CMAC", "Taskuri Acceptate", "Taskuri Finalizate", "Taskuri In Progres"],
        "supervizor": ["Open", "Waiting CMAC", "Taskuri Acceptate", "Taskuri Finalizate", "Atribuie Task",
                       "Taskuri In Progres"],
        "admin": ["Open", "Waiting CMAC", "Taskuri Acceptate", "Taskuri Finalizate", "Atribuie Task",
                  "Taskuri In Progres", "Raport de Activitate", "Istoric"]
    }

    buttons = buttons_by_function.get(function.lower(), [])
    keyboard = ReplyKeyboardMarkup(resize_keyboard=True)
    keyboard.add(*[KeyboardButton(text=b) for b in buttons])
    return keyboard



@dp.message_handler(commands=['start'])
async def start_command(message: types.Message):
    user = get_cached_user_by_id(message.from_user.id)
    if user:
        keyboard = create_keyboard(user.get("function", ""))
        await message.reply(
            f"Salut, {user.get('name', 'Utilizator')}!\nFuncția ta este: {user.get('function', '')}",
            reply_markup=keyboard
        )
    else:
        await message.reply("Nu ai acces la acest bot.")



@dp.message_handler(lambda message: message.text == "Atribuie Task")
async def initiate_task_assignment(message: types.Message):
    user = get_cached_user_by_id(message.from_user.id)
    if not user or user.get("function", "").lower() not in ["supervizor", "admin"]:
        await message.reply("Nu ai permisiunea de a atribui taskuri.")
        return

    technicians = get_cached_technicians()
    if not technicians:
        await message.reply("Nu există tehnicieni disponibili.")
        return

    keyboard = InlineKeyboardMarkup()
    for tech in technicians:
        keyboard.add(InlineKeyboardButton(
            text=tech.get("name", f"Tehnician {tech.get('id')}"),
            callback_data=f"assign_to_{tech.get('id')}"
        ))

    await message.reply("Selectează tehnicianul:", reply_markup=keyboard)
    await TaskAssignment.waiting_for_technician.set()


@dp.callback_query_handler(lambda c: c.data.startswith('assign_to_'), state=TaskAssignment.waiting_for_technician)
async def select_technician(callback_query: CallbackQuery, state: FSMContext):
    technician_id = int(callback_query.data[len('assign_to_'):])
    await state.update_data(technician_id=technician_id)

    try:
        tasks = JSONFileManager.read_json_lines(TASKS_FILE)
        open_tasks = [task for task in tasks if (task.get("PROGRESS") or "").upper() == "OPEN"]

        if not open_tasks:
            await callback_query.message.edit_text("Nu există taskuri disponibile pentru atribuire.")
            await state.finish()
            return

        keyboard = InlineKeyboardMarkup()
        for task in open_tasks:
            keyboard.add(InlineKeyboardButton(
                text=f"Task #{task.get('Nr task', 'N/A')} - {task.get('Locatia', 'N/A')}",
                callback_data=f"assign_task_{task.get('Nr task')}"
            ))

        await callback_query.message.edit_text("Selectează taskul de atribuit:", reply_markup=keyboard)
        await TaskAssignment.waiting_for_task.set()

    except Exception as e:
        await callback_query.message.edit_text(f"Eroare: {e}")
        await state.finish()


@dp.callback_query_handler(lambda c: c.data.startswith('assign_task_'), state=TaskAssignment.waiting_for_task)
async def complete_task_assignment(callback_query: CallbackQuery, state: FSMContext):
    task_nr = callback_query.data[len('assign_task_'):]
    data = await state.get_data()
    technician_id = data.get("technician_id")

    try:
        tasks = JSONFileManager.read_json_lines(TASKS_FILE)
        task_found = False

        updated_tasks = []
        for task in tasks:
            if str(task.get("Nr task")) == str(task_nr):
                task["PROGRESS"] = "ACCEPTAT"
                task["accepted_by"] = int(technician_id)
                task["acceptance_time"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                task["assigned_by"] = callback_query.from_user.id
                task_found = True
            updated_tasks.append(task)

        if not task_found:
            await callback_query.answer("Taskul nu a fost găsit.", show_alert=True)
            await state.finish()
            return

        JSONFileManager.write_json_lines(TASKS_FILE, updated_tasks)


        technician_name = get_user_name_by_id(technician_id)
        assigner_name = get_user_name_by_id(callback_query.from_user.id)

        task_info = next((t for t in updated_tasks if str(t.get("Nr task")) == str(task_nr)), {})
        task_text = (
            f"*Nr. Task*: {task_info.get('Nr task', 'N/A')}\n"
            f"*Data*: {task_info.get('Data') or task_info.get('Unnamed: 0') or 'N/A'}\n"
            f"*Locatia*: {task_info.get('Locatia', 'N/A')}\n"
            f"🏷*Label*: {task_info.get('LABEL', 'N/A')}\n"
            f"*Seria aparatului*: {task_info.get('Seria EGM', 'N/A')}\n"
            f"*Tipul de cabinet*: {task_info.get('Tipul de Cabinet', 'N/A')}\n"
            f"*Problema*: {task_info.get('Problema', 'N/A')}\n"
            f"*Statutul*: ACCEPTAT"
        )

        try:
            await bot.send_message(
                chat_id=technician_id,
                text=f"🔔 *Ai primit un task nou de la {assigner_name}*\n\n{task_text}",
                parse_mode="Markdown"
            )
        except Exception as e:
            logger.error(f"Could not notify technician: {e}")

        await callback_query.message.edit_text(f"Taskul #{task_nr} a fost atribuit cu succes lui {technician_name}!")
        await state.finish()

    except Exception as e:
        await callback_query.message.edit_text(f"Eroare la atribuire: {e}")
        await state.finish()



@dp.message_handler(lambda message: message.text == "Taskuri Finalizate")
async def handle_finalized_tasks(message: types.Message):
    user_id = message.from_user.id
    user = get_cached_user_by_id(user_id)

    if not user:
        await message.reply("Nu ai acces.")
        return

    rol = user.get("function", "").lower()
    tasks = JSONFileManager.read_json_lines(TASKS_FILE)

    finalized_tasks = []
    for task in tasks:
        progress = (task.get("PROGRESS") or "").upper()
        accepted = task.get("accepted_by")

        if progress == TaskStatus.COMPLETED:
            if rol in ["supervizor", "admin"] or str(accepted) == str(user_id):
                finalized_tasks.append(task)

    if not finalized_tasks:
        await message.reply("Nu există taskuri finalizate pentru afișare.")
        return

    for task in finalized_tasks:
        nume_agent_finalizare = get_user_name_by_id(task.get("accepted_by"))
        duration = calculate_time_difference(
            task.get("acceptance_time", ""),
            task.get("completion_time", "")
        )

        task_text = (
            f"*Task Finalizat*\n"
            f"*Agent (din task)*: {task.get('Nume agent', 'N/A')}\n"
            f"*Finalizat de*: {nume_agent_finalizare}\n"
            f"*Nr. Task*: {task.get('Nr task', 'N/A')}\n"
            f"*Data*: {task.get('Data') or task.get('Unnamed: 0') or 'N/A'}\n"
            f"*Durata completare*: {duration}\n"
            f"*Locatia*: {task.get('Locatia', 'N/A')}\n"
            f"*Label*: {task.get('LABEL', 'N/A')}\n"
            f"*Seria aparatului*: {task.get('Seria EGM', 'N/A')}\n"
            f"*Tipul de cabinet*: {task.get('Tipul de Cabinet', 'N/A')}\n"
            f"*Problema*: {task.get('Problema', 'N/A')}\n"
            f"*Comentariu finalizare*: {task.get('comentariu_finalizare', 'N/A')}\n"
            f"*Statutul*: FINALIZAT"
        )
        await message.reply(task_text, parse_mode="Markdown")


@dp.message_handler(lambda message: message.text == "Taskuri In Progres")
async def handle_tasks_in_progress(message: types.Message):
    user_id = message.from_user.id
    user = get_cached_user_by_id(user_id)

    if not user:
        await message.reply("Nu ai acces.")
        return

    rol = user.get("function", "").lower()
    tasks = JSONFileManager.read_json_lines(TASKS_FILE)

    in_progress_tasks = []
    for task in tasks:
        progress = (task.get("PROGRESS") or "").upper()
        accepted = task.get("accepted_by")

        if progress == "ACCEPTAT":
            if rol in ["supervizor", "admin"] or str(accepted) == str(user_id):
                in_progress_tasks.append(task)

    if not in_progress_tasks:
        await message.reply("Nu există taskuri în progres pentru afișare.")
        return

    for task in in_progress_tasks:
        nume_agent_acceptare = get_user_name_by_id(task.get("accepted_by"))
        acceptance_time = task.get("acceptance_time", "")
        current_time = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        duration = calculate_time_difference(acceptance_time, current_time)

        task_text = (
            f"*Task In Progres*\n"
            f"*Agent (din task)*: {task.get('Nume agent', 'N/A')}\n"
            f"*Acceptat de*: {nume_agent_acceptare}\n"
            f"*Nr. Task*: {task.get('Nr task', 'N/A')}\n"
            f"*Data*: {task.get('Data') or task.get('Unnamed: 0') or 'N/A'}\n"
            f"*Timp trecut*: {duration}\n"
            f"*Locatia*: {task.get('Locatia', 'N/A')}\n"
            f"*Label*: {task.get('LABEL', 'N/A')}\n"
            f"*Seria aparatului*: {task.get('Seria EGM', 'N/A')}\n"
            f"*Tipul de cabinet*: {task.get('Tipul de Cabinet', 'N/A')}\n"
            f"*Problema*: {task.get('Problema', 'N/A')}\n"
            f"*Statutul*: ACCEPTAT"
        )

        keyboard = InlineKeyboardMarkup()
        if rol in ["supervizor", "admin"]:
            keyboard.add(InlineKeyboardButton("↩ Returnează la OPEN",
                                              callback_data=f"return_task_{task.get('Nr task')}"))

        if str(task.get("accepted_by")) == str(user_id):
            keyboard.add(
                InlineKeyboardButton(" Finalizează", callback_data=f"finalizeaza_{task.get('Nr task')}"))

        await message.reply(task_text, parse_mode="Markdown", reply_markup=keyboard)


@dp.message_handler(lambda message: message.text == "Taskuri Acceptate")
async def handle_accepted_tasks(message: types.Message):
    user_id = message.from_user.id
    user = get_cached_user_by_id(user_id)

    if not user:
        await message.reply("Nu ai acces.")
        return

    tasks = JSONFileManager.read_json_lines(TASKS_FILE)

    if user.get("function", "").lower() == "tehnic":
        accepted_tasks = [
            task for task in tasks
            if (task.get("PROGRESS") or "").upper() == "ACCEPTAT"
               and str(task.get("accepted_by")) == str(user_id)
        ]

    else:
        accepted_tasks = [
            task for task in tasks
            if (task.get("PROGRESS") or "").upper() == "ACCEPTAT"
        ]

    if not accepted_tasks:
        await message.reply("Nu ai niciun task acceptat.")
        return

    for task in accepted_tasks:
        assigned_by_name = get_user_name_by_id(task.get("assigned_by", ""))
        accepted_by_name = get_user_name_by_id(task.get("accepted_by", ""))

        task_text = (
            f"*Nr. Task*: {task.get('Nr task', 'N/A')}\n"
            f"*Data*: {task.get('Data') or task.get('Unnamed: 0') or 'N/A'}\n"
            f"*Locatia*: {task.get('Locatia', 'N/A')}\n"
            f"*Label*: {task.get('LABEL', 'N/A')}\n"
            f"*Seria aparatului*: {task.get('Seria EGM', 'N/A')}\n"
            f"*Tipul de cabinet*: {task.get('Tipul de Cabinet', 'N/A')}\n"
            f"*Problema*: {task.get('Problema', 'N/A')}\n"
        )

        if assigned_by_name != "N/A":
            task_text += f"👤 *Atribuit de*: {assigned_by_name}\n"

        task_text += (
            f"*Responsabil*: {accepted_by_name}\n"
            f"*Statutul*: {task.get('PROGRESS', 'ACCEPTAT')}"
        )

        buttons = InlineKeyboardMarkup()
        if str(task.get("accepted_by")) == str(user_id):
            buttons.add(
                InlineKeyboardButton(" Finalizează", callback_data=f"finalizeaza_{task.get('Nr task')}"))

        await message.reply(task_text, parse_mode="Markdown", reply_markup=buttons)


@dp.message_handler(lambda message: message.text == "Waiting CMAC")
async def handle_waiting_cmac(message: types.Message):
    user_id = message.from_user.id
    chat_id = message.chat.id

    loading_msg = await message.reply("Taskurile în așteptare pentru CMAC se încarcă...")

    try:
        tasks = JSONFileManager.read_json_lines(TASKS_FILE)
        waiting_cmac_tasks = [
            task for task in tasks
            if (task.get("PROGRESS") or "").upper() == "WAITING FOR CMAC"
        ]

        await bot.delete_message(chat_id=chat_id, message_id=loading_msg.message_id)

        if not waiting_cmac_tasks:
            await message.reply("Nu sunt taskuri cu status 'WAITING FOR CMAC'.")
            return

        for task in waiting_cmac_tasks:
            task_text = (
                f"*Nr. Task*: {task.get('Nr task', 'N/A')}\n"
                f"*Data*: {task.get('Data') or task.get('Unnamed: 0') or 'N/A'}\n"
                f"*Locatia*: {task.get('Locatia', 'N/A')}\n"
                f"*Label*: {task.get('LABEL', 'N/A')}\n"
                f"*Seria aparatului*: {task.get('Seria EGM', 'N/A')}\n"
                f"*Tipul de cabinet*: {task.get('Tipul de Cabinet', 'N/A')}\n"
                f"*Problema*: {task.get('Problema', 'N/A')}\n"
                f"*Statutul*: {task.get('PROGRESS', 'N/A')}"
            )

            keyboard = InlineKeyboardMarkup()
            keyboard.row(
                InlineKeyboardButton(" Finalizează", callback_data=f"close_cmac_{task.get('Nr task')}"),
                InlineKeyboardButton(" Acceptă", callback_data=f"accept_cmac:{task.get('Nr task')}")
            )

            await message.reply(task_text, parse_mode="Markdown", reply_markup=keyboard)

    except Exception as e:
        await message.reply(f"Eroare la încărcarea taskurilor: {e}")


@dp.message_handler(lambda message: message.text == "Open")
async def handle_open(message: types.Message):
    refresh_tasks()
    user = get_cached_user_by_id(message.from_user.id)
    if not user:
        await message.reply("Nu ai acces.")
        return

    chat_id = message.chat.id
    loading_msg = await message.reply("Taskurile se încarcă, așteptați...")

    try:
        tasks = JSONFileManager.read_json_lines(TASKS_FILE)
        open_tasks = [
            task for task in tasks
            if (task.get("PROGRESS") or "").upper() == "OPEN"
               and not task.get("accepted_by")
        ]

        await bot.delete_message(chat_id=chat_id, message_id=loading_msg.message_id)

        if not open_tasks:
            await message.reply("Nu sunt taskuri cu status *OPEN*.", parse_mode="Markdown")
            return

        for task in open_tasks:
            task_text = (
                f"*Nr. Task*: {task.get('Nr task', 'N/A')}\n"
                f"*Data*: {task.get('Data') or task.get('Unnamed: 0') or 'N/A'}\n"
                f"*Locatia*: {task.get('Locatia', 'N/A')}\n"
                f"*Label*: {task.get('LABEL', 'N/A')}\n"
                f"*Seria aparatului*: {task.get('Seria EGM', 'N/A')}\n"
                f"*Tipul de cabinet*: {task.get('Tipul de Cabinet', 'N/A')}\n"
                f"*Problema*: {task.get('Problema', 'N/A')}\n"
                f"*Statutul*: {task.get('PROGRESS') or 'OPEN'}"
            )

            buttons = InlineKeyboardMarkup(row_width=2)
            buttons.add(
                InlineKeyboardButton(" Acceptă", callback_data=f"accept_{task.get('Nr task')}"),
                InlineKeyboardButton(" Refuză", callback_data=f"refuza_{task.get('Nr task')}")
            )

            await message.reply(task_text, parse_mode="Markdown", reply_markup=buttons)

    except Exception as e:
        await message.reply(f"Eroare la prelucrarea taskurilor: {e}")


@dp.message_handler(lambda message: message.text == "Raport de Activitate")
async def daily_report(message: types.Message):
    user = get_cached_user_by_id(message.from_user.id)
    if not user or user.get("function", "").lower() != "admin":
        await message.reply("Numai administratorii pot genera rapoarte.")
        return

    try:
        report = await generate_daily_report()
        await message.reply(report, parse_mode="Markdown")
    except Exception as e:
        await message.reply(f"Eroare la generarea raportului: {str(e)}")


async def generate_daily_report() -> str:
    today = datetime.now().strftime("%Y-%m-%d")
    report_lines = [
        f"*Raport de Activitate Zilnică - {today}*",
        "----------------------------------"
    ]

    tasks = JSONFileManager.read_json_lines(TASKS_FILE)
    today_tasks = [t for t in tasks if t.get("Data", "").startswith(today)]

    report_lines.extend([
        f"\n*Taskuri* (Total: {len(today_tasks)})",
        f"Finalizate: {len([t for t in today_tasks if t.get('PROGRESS') == 'FINALIZAT'])}",
        f"În progres: {len([t for t in today_tasks if t.get('PROGRESS') == 'ACCEPTAT'])}",
        f"Așteptând CMAC: {len([t for t in today_tasks if t.get('PROGRESS') == 'WAITING FOR CMAC'])}",
        f"Open: {len([t for t in today_tasks if t.get('PROGRESS') == 'OPEN'])}"
    ])

    technicians = get_cached_technicians()
    if technicians:
        report_lines.append("\n👨‍🔧 *Activitate Tehnicieni*")
        for tech in technicians:
            tech_tasks = [t for t in today_tasks if str(t.get('accepted_by')) == str(tech.get('id'))]
            completed = len([t for t in tech_tasks if t.get('PROGRESS') == 'FINALIZAT'])
            report_lines.append(
                f"{tech.get('name')}: {completed}/{len(tech_tasks)} finalizate"
            )

    try:
        logs = JSONFileManager.read_json(AUDIT_LOG_FILE)[-5:]  # Last 5 entries

        if logs:
            report_lines.append("\n*Ultimele Acțiuni*")
            for log in reversed(logs):
                action_time = datetime.fromisoformat(log['timestamp']).strftime("%H:%M")
                user_name = get_user_name_by_id(log['user_id'])
                report_lines.append(
                    f"{action_time} - {user_name}: {log['action']} (#{log.get('task_id', '?')})"
                )
    except Exception as e:
        logger.error(f"Error reading audit log: {str(e)}")

    return "\n".join(report_lines)


@dp.message_handler(lambda message: message.text == "Istoric")
async def view_audit_log(message: types.Message):
    user = get_cached_user_by_id(message.from_user.id)
    if not user or user.get("function", "").lower() not in ["supervizor", "admin"]:
        await message.reply("Nu ai permisiunea de a vizualiza istoricul.")
        return

    try:
        logs = JSONFileManager.read_json(AUDIT_LOG_FILE)[-10:]  # Last 10 entries

        if not logs:
            await message.reply("Nu există înregistrări de audit.")
            return

        response = "*Ultimele modificări*:\n\n"
        for log in reversed(logs):
            user_name = get_user_name_by_id(log["user_id"])
            response += (
                f"*Task #{log['task_id']}*\n"
                f"Utilizator: {user_name}\n"
                f"Data: {datetime.fromisoformat(log['timestamp']).strftime('%d.%m.%Y %H:%M')}\n"
                f"Acțiune: {log['action'].replace('_', ' ').title()}\n"
                f"Status: {log['current_status']}\n"
            )

            if log.get("changes"):
                response += "Modificări:\n"
                for field, values in log["changes"].items():
                    response += f"  - {field}: {values['old']} → {values['new']}\n"

            response += "\n"

        await message.reply(response, parse_mode="Markdown")

    except Exception as e:
        await message.reply(f"Eroare la încărcarea istoricului: {e}")



@dp.callback_query_handler(lambda c: c.data.startswith('return_task_'))
async def return_task_to_open(callback_query: CallbackQuery):
    user_id = callback_query.from_user.id
    user = get_cached_user_by_id(user_id)

    if not user or user.get("function", "").lower() not in ["supervizor", "admin"]:
        await callback_query.answer("Nu ai permisiunea să faci această acțiune.", show_alert=True)
        return

    task_nr = callback_query.data[len('return_task_'):]

    try:
        tasks = JSONFileManager.read_json_lines(TASKS_FILE)
        task_found = False

        updated_tasks = []
        for task in tasks:
            if str(task.get("Nr task")) == str(task_nr):
                task["PROGRESS"] = "OPEN"
                task["accepted_by"] = None
                task["acceptance_time"] = None
                task["assigned_by"] = None
                task_found = True
            updated_tasks.append(task)

        if not task_found:
            await callback_query.answer("Taskul nu a fost găsit.", show_alert=True)
            return

        JSONFileManager.write_json_lines(TASKS_FILE, updated_tasks)

        original_assignee = next((t.get("accepted_by") for t in tasks if str(t.get("Nr task")) == str(task_nr)), None)
        if original_assignee:
            try:
                await bot.send_message(
                    chat_id=original_assignee,
                    text=f"ℹ Taskul #{task_nr} a fost returnat în starea OPEN de către {user.get('name')}"
                )
            except Exception as e:
                logger.error(f"Nu s-a putut notifica utilizatorul: {e}")

        await callback_query.answer("Task returnat cu succes în starea OPEN!")
        await callback_query.message.edit_reply_markup(reply_markup=None)

        new_text = callback_query.message.text + f"\n\n↩ *Returnat la OPEN de*: {user.get('name')}"
        await callback_query.message.edit_text(new_text, parse_mode="Markdown")

    except Exception as e:
        await callback_query.answer(f"Eroare: {e}", show_alert=True)


@dp.callback_query_handler(lambda c: c.data.startswith('close_cmac_'))
async def process_close_cmac(callback_query: CallbackQuery):
    task_nr = callback_query.data[len('close_cmac_'):]
    user_id = callback_query.from_user.id

    try:
        tasks = JSONFileManager.read_json_lines(TASKS_FILE)
        task_found = False

        updated_tasks = []
        for task in tasks:
            if str(task.get("Nr task")) == str(task_nr):
                task["PROGRESS"] = "FINALIZAT"
                task["completion_time"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                task["closed_by"] = int(user_id)
                task_found = True
            updated_tasks.append(task)

        if not task_found:
            await callback_query.answer("Taskul nu a fost găsit.", show_alert=True)
            return

        JSONFileManager.write_json_lines(TASKS_FILE, updated_tasks)

        await callback_query.answer("Task finalizat cu succes!")
        await callback_query.message.edit_reply_markup(reply_markup=None)

        new_text = callback_query.message.text + f"\n\n*Finalizat de*: {get_user_name_by_id(user_id)}"
        await callback_query.message.edit_text(new_text, parse_mode="Markdown")

    except Exception as e:
        await callback_query.answer(f"Eroare: {e}", show_alert=True)


@dp.callback_query_handler(lambda c: c.data.startswith(("accept_cmac:", "refuse_cmac:")))
async def process_cmac_action(callback_query: CallbackQuery):
    user_id = callback_query.from_user.id
    data = callback_query.data
    chat_id = callback_query.message.chat.id
    message_id = callback_query.message.message_id

    action, task_id = data.split(":")

    try:
        tasks = JSONFileManager.read_json_lines(TASKS_FILE)
        task = next((t for t in tasks if str(t.get("Nr task")) == task_id), None)
        if not task:
            await callback_query.answer("Taskul nu a fost găsit.", show_alert=True)
            return

        updated_tasks = []
        for t in tasks:
            if str(t.get("Nr task")) == task_id:
                if action == "accept_cmac":
                    t["PROGRESS"] = "ACCEPTAT"
                    t["accepted_by"] = str(user_id)
                    t["acceptance_time"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                    await callback_query.answer("Taskul a fost acceptat.")
                elif action == "refuse_cmac":
                    t["PROGRESS"] = "REFUZAT"
                    await callback_query.answer("Taskul a fost refuzat.")
            updated_tasks.append(t)

        JSONFileManager.write_json_lines(TASKS_FILE, updated_tasks)

        new_status = next((t["PROGRESS"] for t in updated_tasks if str(t.get("Nr task")) == task_id), None)
        new_text = callback_query.message.text.replace(
            "*Statutul*: WAITING FOR CMAC",
            f"*Statutul*: {new_status}\n👤 *Procesat de*: {get_user_name_by_id(user_id)}"
        )

        await bot.edit_message_text(
            new_text,
            chat_id=chat_id,
            message_id=message_id,
            parse_mode="Markdown"
        )
        await callback_query.message.edit_reply_markup(reply_markup=None)

    except Exception as e:
        await callback_query.answer(f"Eroare: {e}", show_alert=True)


@dp.callback_query_handler(lambda c: c.data.startswith('accept_'))
async def process_accept_task(callback_query: CallbackQuery):
    user_id = callback_query.from_user.id
    task_nr = callback_query.data[len('accept_'):]

    try:
        tasks = JSONFileManager.read_json_lines(TASKS_FILE)
        old_task = next((t for t in tasks if str(t.get("Nr task")) == task_nr), None)
        if not old_task:
            await callback_query.answer("Taskul nu a fost găsit.", show_alert=True)
            return

        updated_tasks = []
        for task in tasks:
            if str(task.get("Nr task")) == task_nr:
                changes = {
                    "PROGRESS": {"old": task.get("PROGRESS"), "new": "ACCEPTAT"},
                    "accepted_by": {"old": task.get("accepted_by"), "new": user_id},
                    "acceptance_time": {"old": None, "new": datetime.now().strftime("%Y-%m-%d %H:%M:%S")}
                }
                task.update({
                    "PROGRESS": "ACCEPTAT",
                    "accepted_by": user_id,
                    "acceptance_time": datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                })
                updated_task = task
            updated_tasks.append(task)

        JSONFileManager.write_json_lines(TASKS_FILE, updated_tasks)

        log_action(
            user_id=user_id,
            action_type="task_accepted",
            task_data=updated_task,
            changes=changes
        )

        await callback_query.answer("Task acceptat!")
        await callback_query.message.edit_reply_markup(reply_markup=None)

    except Exception as e:
        await callback_query.answer(f"Eroare: {e}", show_alert=True)


@dp.callback_query_handler(lambda c: c.data.startswith('refuza_'))
async def process_refuse_task(callback_query: CallbackQuery):
    task_nr = callback_query.data[len('refuza_'):]
    await callback_query.message.delete()
    await callback_query.answer("Task refuzat.")



finalizare_in_progress = {}


@dp.callback_query_handler(lambda c: c.data.startswith('finalizeaza_'))
async def process_finalize_task(callback_query: CallbackQuery):
    user_id = callback_query.from_user.id
    task_nr = callback_query.data[len('finalizeaza_'):]

    task, _ = await get_task_from_db(task_nr)
    if not task:
        await callback_query.answer("Taskul nu a fost găsit!", show_alert=True)
        return

    if str(task.get("accepted_by")) != str(user_id):
        await callback_query.answer("Acest task nu ți-a fost atribuit!", show_alert=True)
        return

    finalizare_in_progress[user_id] = task_nr
    await callback_query.answer()
    await callback_query.message.reply("Te rog să trimiți comentariul pentru finalizarea taskului.")


@dp.message_handler()
async def handle_all_messages(message: types.Message):
    user_id = message.from_user.id

    if user_id in finalizare_in_progress:
        await handle_finalization(message)
    else:
        pass


async def handle_finalization(message: types.Message):
    user_id = message.from_user.id
    task_nr = finalizare_in_progress.get(user_id)
    if not task_nr:
        return

    comment = message.text.strip()

    try:
        task, tasks = await get_task_from_db(task_nr)
        if not task:
            await message.reply("Taskul nu a fost găsit!")
            return

        updated_tasks = []
        for t in tasks:
            if str(t.get("Nr task")) == str(task_nr):
                changes = {
                    "PROGRESS": {"old": t.get("PROGRESS"), "new": "FINALIZAT"},
                    "comentariu_finalizare": {"old": t.get("comentariu_finalizare"), "new": comment},
                    "completion_time": {"old": t.get("completion_time"),
                                        "new": datetime.now().strftime("%Y-%m-%d %H:%M:%S")}
                }
                t.update({
                    "PROGRESS": "FINALIZAT",
                    "comentariu_finalizare": comment,
                    "completion_time": changes["completion_time"]["new"],
                    "closed_by": int(user_id)
                })
                updated_task = t
            updated_tasks.append(t)

        JSONFileManager.write_json_lines(TASKS_FILE, updated_tasks)

        log_action(
            user_id=user_id,
            action_type="task_completed",
            task_data=updated_task,
            changes=changes
        )

        try:
            await notify_helpdesk(
                task_nr=task_nr,
                technician_id=user_id,
                comment=comment,
                location=task.get("Locatia", "Necunoscută")
            )
            await message.reply("Task finalizat! HelpDesk a fost notificat.")
        except Exception as e:
            await message.reply("Task finalizat, dar notificarea către HelpDesk a eșuat.")
            logger.error(f"Eroare notificare HelpDesk: {e}")

    except Exception as e:
        await message.reply(f"Eroare la finalizare: {str(e)}")
    finally:
        finalizare_in_progress.pop(user_id, None)


@dp.callback_query_handler(lambda c: c.data.startswith(('confirm_hd_', 'reassign_hd_')))
async def handle_helpdesk_actions(callback: CallbackQuery):
    try:
        if callback.from_user.id != HELPDESK_CHAT_ID:
            await callback.answer("Nu ai permisiune!", show_alert=True)
            return

        action, task_nr = callback.data.split('_')[-2], callback.data.split('_')[-1]
        user_name = get_user_name_by_id(callback.from_user.id)

        if action == "confirm":
            new_text = f"Confirmat de {user_name} la {datetime.now().strftime('%H:%M %d.%m.%Y')}"
            await callback.message.edit_text(new_text, reply_markup=None)
            await callback.answer("Task confirmat!")

        elif action == "reassign":
            new_text = f"Retrimis de {user_name} la {datetime.now().strftime('%H:%M %d.%m.%Y')}"
            await callback.message.edit_text(new_text, reply_markup=None)

            tasks = JSONFileManager.read_json_lines(TASKS_FILE)
            updated_tasks = []
            for t in tasks:
                if str(t.get("Nr task")) == str(task_nr):
                    t["PROGRESS"] = "ACCEPTAT"
                updated_tasks.append(t)

            JSONFileManager.write_json_lines(TASKS_FILE, updated_tasks)
            await callback.answer("Task retrimis!")

    except Exception as e:
        logger.error(f"Eroare la procesarea acțiunii HelpDesk: {str(e)}")
        await callback.answer("Eroare la procesare!", show_alert=True)


if __name__ == '__main__':
    executor.start_polling(dp, skip_updates=True, on_startup=on_startup)