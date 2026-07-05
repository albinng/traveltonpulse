import sqlite3
from pathlib import Path
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel

DB = Path(__file__).parent / "leads.db"
HTML = Path(__file__).parent / "index.html"


def _db():
    con = sqlite3.connect(DB)
    con.execute(
        "CREATE TABLE IF NOT EXISTS leads "
        "(id INTEGER PRIMARY KEY, email TEXT UNIQUE NOT NULL, ts DATETIME DEFAULT CURRENT_TIMESTAMP)"
    )
    con.commit()
    return con


@asynccontextmanager
async def lifespan(_app: FastAPI):
    _db().close()
    yield


app = FastAPI(title="TraveltonPulse Landing", lifespan=lifespan)


class Sub(BaseModel):
    email: str


@app.get("/", response_class=HTMLResponse)
def index():
    return HTMLResponse(HTML.read_text())


@app.post("/subscribe")
def subscribe(body: Sub):
    email = body.email.strip().lower()
    if not email or "@" not in email:
        return JSONResponse({"ok": False, "message": "Invalid email."}, status_code=400)
    con = _db()
    try:
        con.execute("INSERT INTO leads (email) VALUES (?)", (email,))
        con.commit()
        count = con.execute("SELECT COUNT(*) FROM leads").fetchone()[0]
        return {"ok": True, "message": "You're on the list!", "position": count}
    except sqlite3.IntegrityError:
        return {"ok": True, "message": "You're already on the list!", "position": 0}
    finally:
        con.close()


@app.get("/api/stats")
def stats():
    con = _db()
    count = con.execute("SELECT COUNT(*) FROM leads").fetchone()[0]
    con.close()
    return {"users": count, "goal": 100}
