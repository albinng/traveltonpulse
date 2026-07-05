"""TraveltonPulse — crowd-aware travel intelligence.

Serves both the API and the SPA frontend.
Set GOOGLE_CLOUD_PROJECT (Vertex AI) to enable live Gemini agent responses.
"""
from __future__ import annotations

import json
import os
import sqlite3
from contextlib import asynccontextmanager
from datetime import date, datetime
from pathlib import Path
from typing import Any

from fastapi import Cookie, FastAPI, Form, HTTPException, Request, Response
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import db, auth, bigquery
from .data import (
    ATTRACTIONS,
    find_alternatives,
    get_forecast as _local_get_forecast,
    get_daily_peak,
    best_hours,
    hourly_comparison,
    resolve_attraction,
    today_leaderboard,
    crowd_label,
)

STATIC = Path(__file__).parent / "static"
LANDING_HTML = Path(__file__).parent / "landing.html"
GOOGLE_CLOUD_PROJECT = os.environ.get("GOOGLE_CLOUD_PROJECT", "")
GOOGLE_CLOUD_LOCATION = os.environ.get("GOOGLE_CLOUD_LOCATION", "us-central1")
GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "gemini-2.5-flash")


def get_forecast(attraction_id: str, target_date: date) -> list[dict]:
    """Hourly forecast for an attraction: BigQuery-backed, falls back to the
    local synthetic engine if BigQuery is unavailable or unseeded."""
    rows = bigquery.get_forecast(attraction_id, target_date)
    return rows if rows is not None else _local_get_forecast(attraction_id, target_date)

SYSTEM_PROMPT = """You are Pulse, Travelton's crowd-aware travel advisor for Tokyo.
You help travellers decide when to visit attractions and discover quieter alternatives.

Rules:
- Always use the forecast tools — never guess crowd levels.
- When crowds are High or Very High, proactively offer (a) the best quieter time windows the same day and (b) 1-2 comparable hidden-gem alternatives with a reason why they're similar.
- Mention the community benefit briefly ("fewer visitors means more economic activity for local businesses").
- Be concise and specific: state the crowd label, index score, and exact time windows.
- For itinerary requests, chain multiple tool calls to sequence attractions by predicted crowd.
"""

# ── Gemini setup ────────────────────────────────────────────────────────────

_TOOLS_SPEC = [
    {
        "name": "get_crowd_forecast",
        "description": "Get hourly crowd predictions for a Tokyo attraction on a given date.",
        "parameters": {
            "type": "object",
            "properties": {
                "attraction_name": {"type": "string", "description": "Name of the attraction"},
                "date": {"type": "string", "description": "Date in YYYY-MM-DD format, default today"},
            },
            "required": ["attraction_name"],
        },
    },
    {
        "name": "find_alternatives",
        "description": "Find quieter hidden-gem alternatives near a crowded attraction.",
        "parameters": {
            "type": "object",
            "properties": {
                "attraction_name": {"type": "string"},
                "max_distance_km": {"type": "number", "description": "Search radius, default 8"},
            },
            "required": ["attraction_name"],
        },
    },
    {
        "name": "get_attraction_info",
        "description": "Get metadata (description, category, ward, tags) for an attraction.",
        "parameters": {
            "type": "object",
            "properties": {"attraction_name": {"type": "string"}},
            "required": ["attraction_name"],
        },
    },
]


def _run_tool(name: str, args: dict) -> Any:
    if name == "get_crowd_forecast":
        a = resolve_attraction(args["attraction_name"])
        if not a:
            return {"error": f"Unknown attraction: {args['attraction_name']}"}
        d = date.fromisoformat(args.get("date", str(date.today())))
        forecast = get_forecast(a["id"], d)
        peaks = [r for r in forecast if r["crowd_label"] in ("High", "Very High")]
        quiet = best_hours(a["id"], d)
        return {
            "attraction": a["name"],
            "date": str(d),
            "forecast": forecast,
            "peak_hours": peaks,
            "quietest_hours": quiet,
        }
    elif name == "find_alternatives":
        a = resolve_attraction(args["attraction_name"])
        if not a:
            return {"error": f"Unknown attraction: {args['attraction_name']}"}
        km = float(args.get("max_distance_km", 8))
        alts = find_alternatives(a["id"], km)
        return {"origin": a["name"], "alternatives": alts}
    elif name == "get_attraction_info":
        a = resolve_attraction(args["attraction_name"])
        if not a:
            return {"error": f"Unknown attraction: {args['attraction_name']}"}
        return {k: v for k, v in a.items() if k not in ("lat", "lng")}
    return {"error": f"Unknown tool: {name}"}


def _run_gemini_chat(message: str, history: list[dict]) -> tuple[str, list[str]]:
    """Run Gemini (Vertex AI) function-calling loop. Returns (reply_text, tool_names_used)."""
    from google import genai
    from google.genai import types

    client = genai.Client(
        vertexai=True, project=GOOGLE_CLOUD_PROJECT, location=GOOGLE_CLOUD_LOCATION,
    )
    tool = types.Tool(function_declarations=[
        types.FunctionDeclaration(name=t["name"], description=t["description"], parameters=t["parameters"])
        for t in _TOOLS_SPEC
    ])
    config = types.GenerateContentConfig(system_instruction=SYSTEM_PROMPT, tools=[tool])

    contents: list[types.Content] = []
    for msg in history:
        role = "model" if msg.get("role") == "model" else "user"
        contents.append(types.Content(role=role, parts=[types.Part(text=msg.get("content", ""))]))
    contents.append(types.Content(role="user", parts=[types.Part(text=message)]))

    tools_used: list[str] = []
    max_rounds = 5
    final_parts: list[types.Part] = []
    for _ in range(max_rounds):
        response = client.models.generate_content(model=GEMINI_MODEL, contents=contents, config=config)
        model_content = response.candidates[0].content
        final_parts = model_content.parts
        contents.append(model_content)

        fn_parts = [p for p in final_parts if p.function_call and p.function_call.name]
        if not fn_parts:
            break

        response_parts = []
        for p in fn_parts:
            fc = p.function_call
            tools_used.append(fc.name)
            result = _run_tool(fc.name, dict(fc.args))
            response_parts.append(types.Part(
                function_response=types.FunctionResponse(
                    name=fc.name, response={"result": json.dumps(result, default=str)},
                )
            ))
        contents.append(types.Content(role="user", parts=response_parts))

    text_parts = [p.text for p in final_parts if p.text]
    return "\n".join(text_parts) or "Sorry, I couldn't generate a response.", tools_used


def _mock_chat(message: str) -> tuple[str, list[str]]:
    """Deterministic mock reply used for guests or when Vertex AI is unconfigured."""
    msg_lower = message.lower()
    # Try to find an attraction mentioned
    a = None
    for attr in ATTRACTIONS:
        if any(w in msg_lower for w in attr["name"].lower().split()):
            a = attr
            break

    if a:
        today = date.today()
        peak = get_daily_peak(a["id"], today)
        quiet = best_hours(a["id"], today)
        alts = find_alternatives(a["id"])

        label = peak.get("crowd_label", "Moderate")
        idx = peak.get("predicted_crowd_index", 50)
        quiet_str = ", ".join(f"{r['hour']}:00 ({r['crowd_label']})" for r in quiet[:2])

        alt_str = ""
        if label in ("High", "Very High") and alts:
            alt = alts[0]
            alt_peak = alt["peak_crowd"]
            alt_str = (
                f"\n\n**Alternative: {alt['name']}** ({alt['distance_km']} km away)\n"
                f"{alt['description']}\n"
                f"Predicted crowd: {alt_peak.get('crowd_label', 'Low')} "
                f"({alt_peak.get('predicted_crowd_index', 20)}/100). "
                f"{'Same category — similar atmosphere.' if alt.get('same_category') else 'Different vibe, but comparable cultural depth.'}"
            )

        return (
            f"**{a['name']}** — Today's predicted peak: **{label}** ({idx}/100) at {peak.get('hour', 11)}:00.\n\n"
            f"Quieter windows: {quiet_str}.\n"
            f"Going outside peak hours reduces crowd exposure by ~40%.{alt_str}"
        ), ["get_crowd_forecast", "find_alternatives"]

    return (
        "I can give you crowd forecasts and hidden-gem alternatives for these Tokyo attractions:\n\n"
        + "\n".join(f"- **{a['name']}** ({a['ward']})" for a in ATTRACTIONS[:8])
        + "\n\nWhich would you like to visit?",
        [],
    )


# ── FastAPI app ─────────────────────────────────────────────────────────────


@asynccontextmanager
async def lifespan(_app: FastAPI):
    # Ensure DB tables exist on startup
    with db.get_db():
        pass
    if bigquery.enabled():
        try:
            bigquery.ensure_schema()
            bigquery.seed_attractions(ATTRACTIONS)
            bigquery.seed_forecast_window(_local_get_forecast, ATTRACTIONS)
        except Exception:
            pass  # BigQuery unavailable — forecast reads fall back to the local engine
    yield


app = FastAPI(title="TraveltonPulse", lifespan=lifespan)


# ── Auth helpers ─────────────────────────────────────────────────────────────

def _current_user(tp_session: str | None = Cookie(default=None)):
    return auth.get_user_from_token(tp_session)


def _require_user(tp_session: str | None = Cookie(default=None)):
    user = auth.get_user_from_token(tp_session)
    if not user:
        raise HTTPException(401, "Not authenticated")
    return user


# ── Auth routes ──────────────────────────────────────────────────────────────

@app.post("/api/auth/signup")
def signup(response: Response,
           email: str = Form(...), name: str = Form(...), password: str = Form(...)):
    email = email.strip().lower()
    if not email or "@" not in email:
        raise HTTPException(400, "Invalid email.")
    if len(password) < 8:
        raise HTTPException(400, "Password must be at least 8 characters.")
    with db.get_db() as conn:
        if conn.execute("SELECT 1 FROM users WHERE email = ?", (email,)).fetchone():
            raise HTTPException(409, "Email already registered.")
        cur = conn.execute(
            "INSERT INTO users (email, name, password_hash) VALUES (?, ?, ?)",
            (email, name.strip() or email.split("@")[0], auth.hash_password(password)),
        )
        token = auth.create_session(cur.lastrowid, conn)
    response.set_cookie(auth.COOKIE, token, httponly=True, samesite="lax", max_age=86400 * 30)
    return {"ok": True}


@app.post("/api/auth/login")
def login(response: Response,
          email: str = Form(...), password: str = Form(...)):
    email = email.strip().lower()
    user = db.query_one("SELECT * FROM users WHERE email = ?", (email,))
    if not user or not auth.verify_password(password, user["password_hash"]):
        raise HTTPException(401, "Wrong email or password.")
    with db.get_db() as conn2:
        token = auth.create_session(user["id"], conn2)
    response.set_cookie(auth.COOKIE, token, httponly=True, samesite="lax", max_age=86400 * 30)
    return {"ok": True, "name": user["name"]}


@app.post("/api/auth/logout")
def logout(response: Response, tp_session: str | None = Cookie(default=None)):
    auth.destroy_session(tp_session)
    response.delete_cookie(auth.COOKIE)
    return {"ok": True}


@app.get("/api/auth/me")
def me(tp_session: str | None = Cookie(default=None)):
    user = auth.get_user_from_token(tp_session)
    if not user:
        raise HTTPException(401, "Not authenticated")
    return user


# ── Crowd / forecast routes ───────────────────────────────────────────────────

@app.get("/api/attractions")
def attractions():
    return ATTRACTIONS


@app.get("/api/forecast/{attraction_id}")
def forecast(attraction_id: str, date_str: str | None = None):
    d = date.fromisoformat(date_str) if date_str else date.today()
    rows = get_forecast(attraction_id, d)
    if not rows:
        raise HTTPException(404, "Attraction not found")
    return {"attraction_id": attraction_id, "date": str(d), "forecast": rows}


@app.get("/api/dashboard")
def dashboard():
    today = date.today()
    leaderboard = today_leaderboard()
    comparison = hourly_comparison("sensoji", "nezushrine", today)
    return {
        "date": str(today),
        "leaderboard": leaderboard,
        "comparison": comparison,
    }


@app.get("/api/impact")
def impact(redirect_pct: float = 15.0):
    """Simulate visitor redistribution impact."""
    today = date.today()
    hotspots = [a for a in ATTRACTIONS if a["tier"] == "hotspot"]
    total_peak = sum(get_daily_peak(a["id"], today).get("predicted_crowd_index", 60) for a in hotspots)
    redirected = int(total_peak * redirect_pct / 100)
    spend_per_visitor = 3500  # ¥ assumption
    return {
        "redirect_pct": redirect_pct,
        "hotspot_crowd_reduction": round(redirect_pct * 0.9, 1),
        "visitors_to_gems": redirected,
        "spend_redirected_jpy": redirected * spend_per_visitor,
        "spend_assumption_note": "¥3,500 avg spend per redirected visitor (assumption)",
    }


# ── Chat route ────────────────────────────────────────────────────────────────

class ChatRequest(BaseModel):
    message: str
    history: list[dict] = []


@app.post("/api/chat")
def chat(req: ChatRequest, tp_session: str | None = Cookie(default=None)):
    user = auth.get_user_from_token(tp_session)
    if user and GOOGLE_CLOUD_PROJECT:
        try:
            reply, tools = _run_gemini_chat(req.message, req.history)
        except Exception as exc:
            reply, tools = _mock_chat(req.message)
    else:
        reply, tools = _mock_chat(req.message)
    return {"reply": reply, "tools_used": tools}


# ── Landing page + waitlist ───────────────────────────────────────────────────

@app.get("/", response_class=HTMLResponse)
def landing():
    return HTMLResponse(LANDING_HTML.read_text())


class Lead(BaseModel):
    email: str


@app.post("/subscribe")
def subscribe(body: Lead):
    email = body.email.strip().lower()
    if not email or "@" not in email:
        raise HTTPException(400, "Invalid email.")
    with db.get_db() as conn:
        try:
            conn.execute("INSERT INTO leads (email) VALUES (?)", (email,))
            count = conn.execute("SELECT COUNT(*) FROM leads").fetchone()[0]
            return {"ok": True, "message": "You're on the list!", "position": count}
        except sqlite3.IntegrityError:
            return {"ok": True, "message": "You're already on the list!", "position": 0}


@app.get("/api/stats")
def stats():
    return {"users": db.lead_count(), "goal": 100}


# ── Health ────────────────────────────────────────────────────────────────────

@app.get("/health")
def health():
    return {"ok": True}


# ── Static SPA (must be last) ─────────────────────────────────────────────────

app.mount("/app", StaticFiles(directory=str(STATIC), html=True), name="static")
