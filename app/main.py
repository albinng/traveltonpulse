"""TraveltonPulse — crowd-aware travel intelligence.

Serves both the API and the SPA frontend.
Set GOOGLE_API_KEY to enable live Gemini agent responses.
"""
from __future__ import annotations

import json
import os
from contextlib import asynccontextmanager
from datetime import date, datetime
from pathlib import Path
from typing import Any

from fastapi import Cookie, FastAPI, Form, HTTPException, Request, Response
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import db, auth
from .data import (
    ATTRACTIONS,
    find_alternatives,
    get_forecast,
    get_daily_peak,
    best_hours,
    hourly_comparison,
    resolve_attraction,
    today_leaderboard,
    crowd_label,
)

STATIC = Path(__file__).parent / "static"
GOOGLE_API_KEY = os.environ.get("GOOGLE_API_KEY", "")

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
    """Run Gemini function-calling loop. Returns (reply_text, tool_names_used)."""
    import google.generativeai as genai  # type: ignore

    genai.configure(api_key=GOOGLE_API_KEY)
    model = genai.GenerativeModel(
        model_name="gemini-2.0-flash-exp",
        tools=_TOOLS_SPEC,
        system_instruction=SYSTEM_PROMPT,
    )

    def _convert_history(h):
        out = []
        for msg in h:
            role = msg.get("role", "user")
            content = msg.get("content", "")
            out.append({"role": role, "parts": [{"text": content}]})
        return out

    chat = model.start_chat(history=_convert_history(history))
    response = chat.send_message(message)

    tools_used: list[str] = []
    max_rounds = 5
    for _ in range(max_rounds):
        candidate = response.candidates[0]
        parts = candidate.content.parts

        fn_parts = [p for p in parts if hasattr(p, "function_call") and p.function_call.name]
        if not fn_parts:
            break

        tool_responses = []
        for p in fn_parts:
            fc = p.function_call
            tools_used.append(fc.name)
            result = _run_tool(fc.name, dict(fc.args))
            tool_responses.append(
                genai.protos.Part(
                    function_response=genai.protos.FunctionResponse(
                        name=fc.name,
                        response={"result": json.dumps(result, default=str)},
                    )
                )
            )
        response = chat.send_message(tool_responses)

    text_parts = [p.text for p in response.candidates[0].content.parts if hasattr(p, "text") and p.text]
    return "\n".join(text_parts) or "Sorry, I couldn't generate a response.", tools_used


def _mock_chat(message: str) -> tuple[str, list[str]]:
    """Deterministic mock reply used when no GOOGLE_API_KEY is set."""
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
    if GOOGLE_API_KEY:
        try:
            reply, tools = _run_gemini_chat(req.message, req.history)
        except Exception as exc:
            reply, tools = _mock_chat(req.message)
    else:
        reply, tools = _mock_chat(req.message)
    return {"reply": reply, "tools_used": tools}


# ── Stats ─────────────────────────────────────────────────────────────────────

@app.get("/api/stats")
def stats():
    return {"users": db.user_count(), "goal": 500}


# ── Health ────────────────────────────────────────────────────────────────────

@app.get("/health")
def health():
    return {"ok": True}


# ── Static SPA (must be last) ─────────────────────────────────────────────────

app.mount("/", StaticFiles(directory=str(STATIC), html=True), name="static")
