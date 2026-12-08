"""Render the Wrapped mockup (mockup/wrapped.html) from wrapped.json and the database.

wrapped.json stays the front-end contract. The mockup needs a few cuts it does not carry
(year-by-year totals, seasons, the local-only top five), so they are computed here from the
same plays, with the same loader and rules as build.py.

Outputs (both gitignored, they contain your listening data):
  mockup/wrapped.html         the page with data injected; scripts run in any browser
  mockup/wrapped_static.html  the same cards pre-rendered to plain HTML (needs Node.js);
                              use this one where scripts do not run, such as some preview panes
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sqlite3
from collections import Counter, defaultdict
from pathlib import Path
from zoneinfo import ZoneInfo

from . import build as B

ROOT = Path(__file__).resolve().parent.parent
MOCKUP_DIR = ROOT / "mockup"
TEMPLATE = MOCKUP_DIR / "template.html"
HTML_OUT = MOCKUP_DIR / "wrapped.html"
STATIC_OUT = MOCKUP_DIR / "wrapped_static.html"
PLACEHOLDER = "/*DATA*/null"
SEASON_ORDER = ("Winter", "Spring", "Summer", "Fall")


def _season(month: int) -> str:
    return "Winter" if month in (12, 1, 2) else "Spring" if month in (3, 4, 5) else "Summer" if month in (6, 7, 8) else "Fall"


def _by_source(raw: dict) -> dict:
    return {s: raw.get(s, 0) for s in ("spotify", "local", "soundcloud")}


def view_data(conn: sqlite3.Connection, wrapped: dict, tz_name: str) -> dict:
    """Everything the template reads, as one dict. Pure given the database and wrapped.json."""
    year = wrapped["year"]
    tz = ZoneInfo(tz_name)
    everything = B._load(conn, tz)
    artist_name, track_name, _ = B._names(everything)
    listens = [l for l in everything if l.dt.year == year]
    if not listens:
        raise SystemExit(f"No listens found for {year}. Run build first.")

    # ---- years ---------------------------------------------------------------
    by_year = defaultdict(list)
    for l in everything:
        if l.dt.year <= year:
            by_year[l.dt.year].append(l)
    years = []
    for y in sorted(by_year):
        items = by_year[y]
        c = Counter(l.artist_key for l in items)
        top_key, top_n = c.most_common(1)[0]
        years.append({"y": y, "n": len(items), "top": artist_name[top_key], "topN": top_n, "artists": len(c)})

    # ---- wrapped.json sections ------------------------------------------------
    t, top_a, top_t = wrapped["totals"], wrapped["top_artists"], wrapped["top_tracks"]
    ta = top_a[0]
    tt = top_t[0]
    duality = next((d for d in wrapped["highlights"]["duality"]
                    if d["softness"]["a"] is not None and d["softness"]["b"] is not None), None)
    time_ = wrapped["time"]
    session = wrapped["obsessions"]["longest_session"]
    disc = wrapped["discovery"]
    new_top = disc["top_new_artists"][0] if disc["top_new_artists"] else {"name": "none yet", "listens": 0}
    local = wrapped["sources"].get("local", {})

    # ---- seasons and peak month -------------------------------------------------
    seasons = []
    for name in SEASON_ORDER:
        items = [l for l in listens if _season(l.dt.month) == name]
        if not items:
            continue
        ak, an = Counter(l.artist_key for l in items).most_common(1)[0]
        sk, sn = Counter(l.song for l in items).most_common(1)[0]
        seasons.append({"name": name, "artist": artist_name[ak], "artistN": an,
                        "song": track_name[sk], "songArtist": artist_name[sk[0]], "songN": sn})
    pm, _ = Counter(l.dt.month for l in listens).most_common(1)[0]
    pm_artist, _ = Counter(l.artist_key for l in listens if l.dt.month == pm).most_common(1)[0]

    # ---- top five lists ------------------------------------------------------------
    def top5_artists(rows):
        return [{"a": r["name"], "n": r["listens"]} for r in rows[:5]]

    def top5_tracks(rows):
        return [{"t": r["title"], "a": r["artist"], "n": r["listens"]} for r in rows[:5]]

    return {
        "year": year,
        "listens": t["listens"], "hours": t["hours"], "artists": t["unique_artists"],
        "tracks": t["unique_tracks"], "albums": t["unique_albums"], "days": t["days_listened"],
        "years": years,
        "src": {s: wrapped["sources"].get(s, {}).get("listens", 0) for s in ("spotify", "local", "soundcloud")},
        "topArtist": {
            "name": ta["name"], "listens": ta["listens"], "minutes": ta["minutes"],
            "by": _by_source(ta["by_source"]), "first": ta["first_heard"],
            "peakMonth": ta["peak_month"]["month"], "peakListens": ta["peak_month"]["listens"],
            "topTrack": ta["top_track"],
        },
        "topTrack": {
            "title": tt["title"], "artist": tt["artist"], "listens": tt["listens"],
            "peakDay": tt["peak_day"], "allLocal": set(tt["by_source"]) == {"local"},
        },
        "topAlbum": {"title": wrapped["top_albums"][0]["title"], "artist": wrapped["top_albums"][0]["artist"],
                     "listens": wrapped["top_albums"][0]["listens"]} if wrapped["top_albums"]
                    else {"title": "No albums yet", "artist": "", "listens": 0},
        "duality": None if duality is None else {
            "a": duality["a"]["artist"], "b": duality["b"]["artist"],
            "sa": duality["softness"]["a"], "sb": duality["softness"]["b"], "gap": duality["contrast"],
        },
        "versatility": wrapped["highlights"]["versatility"],
        "byHour": time_["by_hour"], "byWeekday": time_["by_weekday"], "heat": time_["heatmap"],
        "session": {"start": session["start"], "listens": session["listens"], "minutes": session["minutes"],
                    "main_artist": session["main_artist"]},
        "discovery": {"new": disc["new_artists"], "share": disc["new_artist_listen_share"], "top": new_top},
        "extra": {
            "top5Artists": {"all": top5_artists(top_a), "local": top5_artists(local.get("top_artists", []))},
            "top5All": top5_tracks(top_t),
            "top5Local": top5_tracks(local.get("top_tracks", [])),
            "top5Albums": [{"t": a["title"], "a": a["artist"], "n": a["listens"]} for a in wrapped["top_albums"][:5]],
            "seasons": seasons,
            "peakMonth": {"m": pm, "artist": artist_name[pm_artist]},
        },
    }


def render_html(data: dict) -> str:
    """Inject the data into the template. '</' is escaped so the JSON cannot close the script tag."""
    template = TEMPLATE.read_text(encoding="utf-8")
    if template.count(PLACEHOLDER) != 1:
        raise SystemExit(f"{TEMPLATE} must contain the placeholder {PLACEHOLDER} exactly once.")
    payload = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
    return template.replace(PLACEHOLDER, payload)


def render_static() -> bool:
    """Pre-render the cards with Node so the page shows without running scripts. Returns False if Node is missing."""
    node = shutil.which("node")
    if node is None:
        print("node not found: skipped wrapped_static.html (the script version still works in a browser)")
        return False
    script = MOCKUP_DIR / "render_static.js"
    subprocess.run([node, str(script), str(HTML_OUT), str(STATIC_OUT)], check=True)
    return True


def write(conn: sqlite3.Connection, wrapped: dict, tz_name: str) -> None:
    data = view_data(conn, wrapped, tz_name)
    HTML_OUT.write_text(render_html(data), encoding="utf-8")
    print(f"wrote {HTML_OUT}")
    if render_static():
        print(f"wrote {STATIC_OUT}")
