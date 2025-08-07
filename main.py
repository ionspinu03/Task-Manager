
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from datetime import datetime
import json
import os
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse

app = FastAPI()


app.mount("/static", StaticFiles(directory="frontend/static"), name="static")


@app.get("/")
async def root():
    return FileResponse(os.path.join("frontend", "index.html"))

# CORS Middleware
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

def format_timedelta(td):
    total_seconds = int(td.total_seconds())
    days, remainder = divmod(total_seconds, 86400)
    hours, remainder = divmod(remainder, 3600)
    minutes, seconds = divmod(remainder, 60)
    if days > 0:
        return f"{days}d {hours:02}:{minutes:02}:{seconds:02}"
    else:
        return f"{hours:02}:{minutes:02}:{seconds:02}"

def load_users():
    with open("users.json", "r", encoding="utf-8") as f:
        users = json.load(f)
    return {user["chat_id"]: user["name"] for user in users}


def load_tasks():
    tasks = []
    with open("task.json", "r", encoding="utf-8") as file:
        for line in file:
            tasks.append(json.loads(line))

    users_map = load_users()
    finalizate = []
    open_tasks = []
    progres_task = []

    now = datetime.now()

    for t in tasks:
        try:
            acceptance = datetime.strptime(t["acceptance_time"], "%Y-%m-%d %H:%M:%S")
        except Exception:
            acceptance = None

        try:
            completion = datetime.strptime(t["completion_time"], "%Y-%m-%d %H:%M:%S")
        except Exception:
            completion = None

        # Timp finalizare doar pentru taskuri FINALIZAT
        if t.get("PROGRESS") == "FINALIZAT" and acceptance and completion:
            timp = str(completion - acceptance)
        # Pentru OPEN și ACCEPTAT calculăm timpul de la acceptance pana acum
        elif t.get("PROGRESS") in ["OPEN", "ACCEPTAT"] and acceptance:
            timp = format_timedelta(now - acceptance)
        else:
            timp = "-"

        task_data = {
            "Nr_task": t.get("Nr task"),
            "Locatia": t.get("Locatia"),
            "Seria_EGM": t.get("Seria EGM"),
            "Tipul_de_Cabinet": t.get("Tipul de Cabinet"),
            "Problema": t.get("Problema"),
            "Timpul": timp,
            "comentariu_finalizare": t.get("comentariu_finalizare", ""),
            "accepted_by": users_map.get(t.get("accepted_by"), "Necunoscut"),
            "PROGRESS": t.get("PROGRESS")
        }

        if t.get("PROGRESS") == "FINALIZAT":
            finalizate.append(task_data)
        elif t.get("PROGRESS") == "OPEN":
            open_tasks.append(task_data)
        elif t.get("PROGRESS") == "ACCEPTAT":
            progres_task.append(task_data)

    return {
        "finalizate": finalizate,
        "deschise": open_tasks,
        "in_progres": progres_task
    }

@app.get("/taskuri_finalizate")
async def taskuri_finalizate():
    return load_tasks()["finalizate"]

# Endpoint pentru taskuri deschise
@app.get("/taskuri_open")
async def taskuri_deschise():
    return load_tasks()["deschise"]

# Endpoint pentru taskuri în progres
@app.get("/taskuri_in_progres")
async def taskuri_in_progres():
    return load_tasks()["in_progres"]
