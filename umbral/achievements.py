from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Iterable, Optional
from urllib.error import URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

from .models import Game
from .paths import data_dir
from .stores import steam_roots

_TTL_SECONDS = 6 * 3600


def _ra_cache_path() -> Path:
    return data_dir() / "ra_cache.json"


def _load_ra_cache() -> dict:
    p = _ra_cache_path()
    if not p.is_file():
        return {}
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_ra_cache(data: dict) -> None:
    try:
        p = _ra_cache_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError:
        pass


def read_steam_achievement_schema_count(app_id: str, roots: Iterable[Path] | None = None) -> int:
    """Count total achievements defined in Steam's local UserGameStatsSchema_<app_id>.bin if present."""
    if not app_id or not str(app_id).isdigit():
        return 0
    search_roots = list(roots) if roots is not None else steam_roots()
    filename = f"UserGameStatsSchema_{app_id}.bin"
    for root in search_roots:
        schema = root / "appcache" / "stats" / filename
        if not schema.is_file():
            continue
        try:
            raw = schema.read_bytes()
            # Binary VDF stores achievement icon/api names cleanly as ASCII identifiers near "english"
            hits = re.findall(rb"ACH_[A-Za-z0-9_]+|ach_[A-Za-z0-9_]+", raw)
            if hits:
                return len(set(hits))
        except OSError:
            continue
    return 0


def fetch_retroachievements_recent(username: str, api_key: str) -> dict[str, tuple[int, int]]:
    """Fetch user's recently played RetroAchievements games -> {normalized_title: (unlocked, total)}."""
    user = (username or "").strip()
    key = (api_key or "").strip()
    if not user or not key:
        return {}
    cache = _load_ra_cache()
    now = time.time()
    c_entry = cache.get(user.lower())
    if isinstance(c_entry, dict) and now - float(c_entry.get("ts", 0)) < _TTL_SECONDS:
        raw_map = c_entry.get("games")
        if isinstance(raw_map, dict):
            return {k: (int(v[0]), int(v[1])) for k, v in raw_map.items() if isinstance(v, list) and len(v) == 2}

    url = (
        "https://retroachievements.org/API/API_GetUserRecentlyPlayedGames.php"
        f"?u={quote(user)}&y={quote(key)}&c=50"
    )
    try:
        req = Request(url, headers={"User-Agent": "Umbral/1.10"})
        with urlopen(req, timeout=6.0) as resp:
            items = json.loads(resp.read(500_000).decode("utf-8", errors="ignore"))
        if not isinstance(items, list):
            return {}
        out: dict[str, tuple[int, int]] = {}
        for item in items:
            if not isinstance(item, dict):
                continue
            title = re.sub(r"[^a-z0-9]+", " ", str(item.get("Title", "")).lower()).strip()
            unlocked = int(item.get("NumAchieved", 0) or 0)
            total = int(item.get("NumPossibleAchievements", 0) or 0)
            if title and total > 0:
                out[title] = (unlocked, total)
        cache[user.lower()] = {"ts": now, "games": {k: list(v) for k, v in out.items()}}
        _save_ra_cache(cache)
        return out
    except (URLError, TimeoutError, OSError, ValueError):
        return {}


def sync_achievements(games: Iterable[Game], ra_user: str = "", ra_key: str = "") -> int:
    """Update achievements_unlocked / achievements_total from RetroAchievements & local Steam schemas."""
    ra_map = fetch_retroachievements_recent(ra_user, ra_key) if (ra_user and ra_key) else {}
    updated = 0
    for game in games:
        if game.source == "steam":
            from .stores import _steam_app_id_for_game

            aid = _steam_app_id_for_game(game)
            if aid and int(game.achievements_total) == 0:
                total = read_steam_achievement_schema_count(aid)
                if total > 0:
                    game.achievements_total = total
                    updated += 1
        elif ra_map and game.rom_path:
            norm = re.sub(r"[^a-z0-9]+", " ", game.title.lower()).strip()
            hit = ra_map.get(norm)
            if hit:
                un, tot = hit
                if (game.achievements_unlocked, game.achievements_total) != (un, tot):
                    game.achievements_unlocked = un
                    game.achievements_total = tot
                    updated += 1
    return updated
