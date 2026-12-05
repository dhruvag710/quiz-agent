"""Quiz App v1.0 - tiny FastAPI backend serving questions and the static frontend."""

import json
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
QUESTIONS_FILE = BASE_DIR / "questions.json"

app = FastAPI(title="Quiz App", version="1.0.0")


@app.get("/api/health")
def health():
    return {"ok": True}


@app.get("/api/questions")
def get_questions():
    with QUESTIONS_FILE.open(encoding="utf-8") as f:
        return json.load(f)


@app.get("/")
def index():
    return FileResponse(STATIC_DIR / "index.html")


app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
