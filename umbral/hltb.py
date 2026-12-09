from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Optional
from urllib.error import URLError
from urllib.request import Request, urlopen

from .paths import data_dir

_TTL_SECONDS = 30 * 24 * 3600


def _cache_path() -> Path:
    return data_dir() / "hltb_cache.json"


def _load_cache() -> dict:
    path = _cache_path()
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_cache(cache: dict) -> None:
    try:
        path = _cache_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(cache, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError:
        pass


def _clean_query(title: str) -> str:
    text = re.sub(r"\([^)]*\)|\[[^\]]*\]", " ", str(title or ""))
    text = re.sub(r"\b(demo|remastered|edition|definitive|goty)\b", " ", text, flags=re.IGNORECASE)
    return re.sub(r"\s+", " ", text).strip()


def fetch_hltb(title: str, use_cache: bool = True) -> Optional[tuple[float, float, float]]:
    """Return (main_hours, main_extra_hours, completionist_hours) from HowLongToBeat or local cache."""
    clean = _clean_query(title)
    if not clean:
        return None
    key = clean.lower()
    cache = _load_cache()
    now = time.time()
    if use_cache and key in cache:
        entry = cache[key]
        if isinstance(entry, dict) and now - float(entry.get("ts", 0)) < _TTL_SECONDS:
            vals = entry.get("hours")
            if isinstance(vals, list) and len(vals) == 3:
                return (float(vals[0]), float(vals[1]), float(vals[2]))
            return None

    try:
        # Obtain search token/endpoint from HLTB homepage or api/search
        payload = json.dumps({
            "searchType": "games",
            "searchTerms": clean.split(),
            "searchPage": 1,
            "size": 5,
            "searchOptions": {
                "games": {"userId": 0, "platform": "", "sortCategory": "popular", "rangeCategory": "main", "rangeTime": {"min": None, "max": None}, "gameplay": {"perspective": "", "flow": "", "genre": "", "difficulty": ""}, "rangeYear": {"min": "", "max": ""}, "modifier": ""},
                "users": {"sortCategory": "postcount"},
                "lists": {"sortCategory": "follows"},
                "filter": "",
                "sort": 0,
                "randomizer": 0,
            },
            "useCache": True,
        }).encode("utf-8")
        req = Request(
            "https://howlongtobeat.com/api/search",
            data=payload,
            headers={
                "Content-Type": "application/json",
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Umbral/1.10",
                "Origin": "https://howlongtobeat.com",
                "Referer": "https://howlongtobeat.com/",
            },
            method="POST",
        )
        with urlopen(req, timeout=6.0) as resp:
            raw = resp.read(500_000)
        data = json.loads(raw.decode("utf-8", errors="ignore"))
        items = data.get("data") or []
        if not isinstance(items, list) or not items:
            cache[key] = {"ts": now, "hours": None}
            _save_cache(cache)
            return None
        best = items[0]
        main_h = round(float(best.get("comp_main", 0) or 0) / 3600.0, 1)
        extra_h = round(float(best.get("comp_plus", 0) or 0) / 3600.0, 1)
        comp_h = round(float(best.get("comp_100", 0) or 0) / 3600.0, 1)
        if main_h <= 0 and extra_h <= 0 and comp_h <= 0:
            cache[key] = {"ts": now, "hours": None}
            _save_cache(cache)
            return None
        hours = (main_h, extra_h, comp_h)
        cache[key] = {"ts": now, "hours": list(hours)}
        _save_cache(cache)
        return hours
    except (URLError, TimeoutError, OSError, ValueError):
        return None
