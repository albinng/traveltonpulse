"""Synthetic Tokyo crowd data — realistic but not real.

Modelled on known visitation patterns: hotspot baselines 60-90,
hidden-gem baselines 10-35, weekend +30%, morning peaks 10-12 / 14-16,
market morning boost, outdoor rain penalty, small Gaussian noise.
"""
from __future__ import annotations
import math
import random
from datetime import datetime, timedelta, date

ATTRACTIONS: list[dict] = [
    # ── Hotspots ────────────────────────────────────────────────────────────
    {"id": "sensoji", "name": "Senso-ji Temple", "category": "temple",
     "ward": "Asakusa", "lat": 35.7148, "lng": 139.7967,
     "capacity_index": 90, "avg_visit_min": 60, "tier": "hotspot",
     "description": "Tokyo's oldest temple with the iconic Nakamise shopping street. Spectacular but perpetually packed.",
     "tags": ["temple", "historic", "shopping", "outdoor"]},

    {"id": "meijijingu", "name": "Meiji Jingu Shrine", "category": "shrine",
     "ward": "Harajuku", "lat": 35.6764, "lng": 139.6993,
     "capacity_index": 85, "avg_visit_min": 75, "tier": "hotspot",
     "description": "Majestic forested shrine in the heart of Harajuku. Grand torii, forested paths.",
     "tags": ["shrine", "forest", "historic", "outdoor"]},

    {"id": "shibuya", "name": "Shibuya Crossing", "category": "landmark",
     "ward": "Shibuya", "lat": 35.6595, "lng": 139.7004,
     "capacity_index": 95, "avg_visit_min": 30, "tier": "hotspot",
     "description": "The world's busiest pedestrian crossing. Pure urban kinetic energy.",
     "tags": ["landmark", "urban", "iconic", "outdoor"]},

    {"id": "teamlab", "name": "teamLab Planets", "category": "museum",
     "ward": "Toyosu", "lat": 35.6498, "lng": 139.7988,
     "capacity_index": 88, "avg_visit_min": 90, "tier": "hotspot",
     "description": "Walk through water and infinity-mirror digital art installations.",
     "tags": ["museum", "art", "digital", "indoor"]},

    {"id": "skytree", "name": "Tokyo Skytree", "category": "viewpoint",
     "ward": "Sumida", "lat": 35.7101, "lng": 139.8107,
     "capacity_index": 82, "avg_visit_min": 75, "tier": "hotspot",
     "description": "World's tallest tower. 360° views across the entire Kanto plain.",
     "tags": ["viewpoint", "tower", "indoor"]},

    {"id": "tsukiji", "name": "Tsukiji Outer Market", "category": "market",
     "ward": "Tsukiji", "lat": 35.6654, "lng": 139.7706,
     "capacity_index": 78, "avg_visit_min": 60, "tier": "hotspot",
     "description": "Legendary seafood market. Best sushi, tamagoyaki, and morning energy in the city.",
     "tags": ["market", "food", "seafood", "outdoor", "morning"]},

    {"id": "shinjukugyoen", "name": "Shinjuku Gyoen", "category": "park",
     "ward": "Shinjuku", "lat": 35.6851, "lng": 139.7100,
     "capacity_index": 75, "avg_visit_min": 90, "tier": "hotspot",
     "description": "English, French, and Japanese garden sections. Tokyo's finest park.",
     "tags": ["park", "garden", "nature", "cherry blossom", "outdoor"]},

    # ── Hidden gems ─────────────────────────────────────────────────────────
    {"id": "nezushrine", "name": "Nezu Shrine", "category": "shrine",
     "ward": "Bunkyo", "lat": 35.7206, "lng": 139.7624,
     "capacity_index": 30, "avg_visit_min": 45, "tier": "hidden_gem",
     "description": "Edo-era shrine with a tunnel of torii gates. Tokyo's quieter answer to Fushimi Inari.",
     "tags": ["shrine", "torii", "historic", "quiet", "outdoor"]},

    {"id": "yanaka", "name": "Yanaka Ginza", "category": "market",
     "ward": "Yanaka", "lat": 35.7268, "lng": 139.7705,
     "capacity_index": 25, "avg_visit_min": 60, "tier": "hidden_gem",
     "description": "Old shitamachi shopping street. Cat statues, craft shops, yakitori — Tokyo before the war.",
     "tags": ["market", "historic", "local", "cats", "outdoor"]},

    {"id": "todoroki", "name": "Todoroki Valley", "category": "park",
     "ward": "Setagaya", "lat": 35.6035, "lng": 139.6568,
     "capacity_index": 20, "avg_visit_min": 50, "tier": "hidden_gem",
     "description": "Tokyo's only valley — a green gorge with a stream, temple, and almost no tourists.",
     "tags": ["park", "nature", "valley", "quiet", "outdoor"]},

    {"id": "kiyosumi", "name": "Kiyosumi Gardens", "category": "park",
     "ward": "Koto", "lat": 35.6799, "lng": 139.8003,
     "capacity_index": 22, "avg_visit_min": 60, "tier": "hidden_gem",
     "description": "Meiji-era pond garden with stepping stones and giant koi. Elegant and unhurried.",
     "tags": ["park", "garden", "pond", "historic", "outdoor"]},

    {"id": "fukagawa", "name": "Fukagawa Edo Museum", "category": "museum",
     "ward": "Koto", "lat": 35.6902, "lng": 139.7958,
     "capacity_index": 28, "avg_visit_min": 75, "tier": "hidden_gem",
     "description": "Full-scale reconstruction of an 1840s Edo neighbourhood. No crowds, all atmosphere.",
     "tags": ["museum", "edo", "historic", "indoor"]},

    {"id": "gotokuji", "name": "Gotokuji Temple", "category": "temple",
     "ward": "Setagaya", "lat": 35.6577, "lng": 139.6484,
     "capacity_index": 18, "avg_visit_min": 40, "tier": "hidden_gem",
     "description": "The original lucky-cat temple — thousands of maneki-neko ceramics in every size.",
     "tags": ["temple", "lucky cat", "unique", "quiet", "outdoor"]},

    {"id": "koenji", "name": "Koenji Shotengai", "category": "market",
     "ward": "Suginami", "lat": 35.7050, "lng": 139.6494,
     "capacity_index": 24, "avg_visit_min": 60, "tier": "hidden_gem",
     "description": "Tokyo's alternative heartland. Vintage shops, jazz bars, indie food.",
     "tags": ["market", "vintage", "local", "alternative", "outdoor"]},

    {"id": "yanesen", "name": "Yanaka Cemetery Walk", "category": "park",
     "ward": "Yanaka", "lat": 35.7235, "lng": 139.7674,
     "capacity_index": 15, "avg_visit_min": 45, "tier": "hidden_gem",
     "description": "Strolling Yanaka Cemetery feels like a Meiji-era novel. Quiet, leafy, beautiful.",
     "tags": ["park", "historic", "quiet", "outdoor"]},
]

_BY_ID = {a["id"]: a for a in ATTRACTIONS}
_BY_NAME = {a["name"].lower(): a for a in ATTRACTIONS}


def _haversine(lat1, lng1, lat2, lng2) -> float:
    R = 6371
    dlat = math.radians(lat2 - lat1)
    dlng = math.radians(lng2 - lng1)
    a = math.sin(dlat / 2) ** 2 + math.cos(math.radians(lat1)) * math.cos(math.radians(lat2)) * math.sin(dlng / 2) ** 2
    return R * 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def _crowd_index(attraction: dict, dt: datetime, seed_offset: int = 0) -> int:
    """Deterministic crowd index (0-100) for an attraction at a given datetime."""
    rng = random.Random(int(dt.timestamp()) // 3600 + hash(attraction["id"]) + seed_offset)

    base = 68 if attraction["tier"] == "hotspot" else 22

    hour = dt.hour
    if hour < 7 or hour > 21:
        hour_factor = 0.05
    elif hour in (10, 11, 12):
        hour_factor = 1.35
    elif hour in (14, 15, 16):
        hour_factor = 1.25
    elif hour in (7, 8, 9):
        hour_factor = 0.75 if attraction["category"] != "market" else 1.4
    elif hour in (17, 18):
        hour_factor = 1.05
    else:
        hour_factor = 0.9

    dow = dt.weekday()
    dow_factor = 1.3 if dow >= 5 else (1.1 if dow == 4 else 1.0)

    idx = base * hour_factor * dow_factor + rng.gauss(0, 4)
    return max(0, min(100, round(idx)))


def crowd_label(idx: int) -> str:
    if idx < 25:
        return "Low"
    if idx < 50:
        return "Moderate"
    if idx < 75:
        return "High"
    return "Very High"


def get_forecast(attraction_id: str, target_date: date) -> list[dict]:
    """Return hourly forecast rows for a single attraction on a given date."""
    a = _BY_ID.get(attraction_id)
    if not a:
        return []
    rows = []
    for hour in range(6, 22):
        dt = datetime(target_date.year, target_date.month, target_date.day, hour)
        idx = _crowd_index(a, dt)
        low = max(0, idx - 8)
        high = min(100, idx + 8)
        rows.append({
            "hour": hour,
            "predicted_crowd_index": idx,
            "confidence_low": low,
            "confidence_high": high,
            "crowd_label": crowd_label(idx),
        })
    return rows


def get_daily_peak(attraction_id: str, target_date: date) -> dict:
    """Return the peak crowd hour and index for a day."""
    rows = get_forecast(attraction_id, target_date)
    if not rows:
        return {}
    peak = max(rows, key=lambda r: r["predicted_crowd_index"])
    return peak


def best_hours(attraction_id: str, target_date: date) -> list[dict]:
    """Return the top 3 quietest hours (Low/Moderate) for a day."""
    rows = [r for r in get_forecast(attraction_id, target_date) if r["hour"] >= 7]
    return sorted(rows, key=lambda r: r["predicted_crowd_index"])[:3]


def resolve_attraction(name: str) -> dict | None:
    """Fuzzy-match an attraction name from the dataset."""
    key = name.lower().strip()
    if key in _BY_NAME:
        return _BY_NAME[key]
    # Substring match
    for n, a in _BY_NAME.items():
        if key in n or n in key:
            return a
    # Word overlap
    query_words = set(key.split())
    best, best_score = None, 0
    for n, a in _BY_NAME.items():
        score = len(query_words & set(n.split()))
        if score > best_score:
            best, best_score = a, score
    return best if best_score > 0 else None


def find_alternatives(attraction_id: str, max_distance_km: float = 8.0) -> list[dict]:
    """Return hidden gems near the given attraction, sorted by (crowd, distance)."""
    origin = _BY_ID.get(attraction_id)
    if not origin:
        return []
    today = date.today()
    results = []
    for a in ATTRACTIONS:
        if a["tier"] != "hidden_gem":
            continue
        dist = _haversine(origin["lat"], origin["lng"], a["lat"], a["lng"])
        if dist > max_distance_km:
            continue
        peak = get_daily_peak(a["id"], today)
        # Similarity: same category or overlapping tags
        same_cat = a["category"] == origin["category"]
        shared_tags = len(set(a["tags"]) & set(origin["tags"]))
        results.append({**a, "distance_km": round(dist, 1),
                        "peak_crowd": peak, "same_category": same_cat,
                        "shared_tags": shared_tags})
    results.sort(key=lambda r: (r["peak_crowd"].get("predicted_crowd_index", 50), r["distance_km"]))
    return results[:3]


def today_leaderboard() -> list[dict]:
    """All attractions ranked by today's predicted peak crowd."""
    today = date.today()
    out = []
    for a in ATTRACTIONS:
        peak = get_daily_peak(a["id"], today)
        out.append({
            "id": a["id"], "name": a["name"], "tier": a["tier"],
            "ward": a["ward"], "category": a["category"],
            "peak_hour": peak.get("hour"),
            "peak_crowd": peak.get("predicted_crowd_index", 0),
            "peak_label": peak.get("crowd_label", "Low"),
        })
    out.sort(key=lambda r: r["peak_crowd"], reverse=True)
    return out


def hourly_comparison(hotspot_id: str, gem_id: str, target_date: date) -> dict:
    """Return hourly series for a hotspot and a hidden gem (for the comparison chart)."""
    return {
        "hotspot": get_forecast(hotspot_id, target_date),
        "gem": get_forecast(gem_id, target_date),
        "hotspot_name": _BY_ID.get(hotspot_id, {}).get("name", hotspot_id),
        "gem_name": _BY_ID.get(gem_id, {}).get("name", gem_id),
    }
