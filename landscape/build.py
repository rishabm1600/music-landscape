"""Turn the database into wrapped.json: the only thing the front end needs to read.

Everything is computed for one calendar year in your local timezone. "All time" data is
only used to tell new discoveries apart from long-time artists.
"""
from __future__ import annotations

import json
import re
import sqlite3
from collections import Counter, defaultdict
from itertools import combinations
import dataclasses
import math
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from . import rules
from .normalize import artist_key, track_key

SCHEMA_VERSION = 1
SESSION_GAP_S = 30 * 60
SOURCES = ("spotify", "local", "soundcloud", "unknown")
# Community tags that describe the listener or the page, not a genre. Dropped before genre stats.
NON_GENRE_TAGS = {"functional noise", "female singer", "male singer", "female vocalist", "male vocalist",
                  "seen live", "favorites", "favourite", "albums i own", "under 2000 listeners", "beautiful",
                  "am", "american", "1990s", "2000s", "2010s", "2020s"}




COLLAB_SPLIT = re.compile(r"\s+(?:and|x|ft|feat)\s+")
FEAT_CREDIT = re.compile(r"[\(\[]\s*(?:feat\.?|ft\.?|featuring)\s+([^\)\]]+)|\s(?:feat\.?|ft\.?|featuring)\s+(.+)$",
                         re.IGNORECASE)
CREDIT_SPLIT = re.compile(r",|\s+&\s+|\s+and\s+|\s+x\s+", re.IGNORECASE)


def _credit_keys(akey: str, title: str, aliases: dict[str, str], not_artists: set[str]) -> set[str]:
    """Every artist a song is credited to: each part of a collab in the artist string, plus 'feat.' names in
    the title. Aliases apply; non-artists are dropped."""
    keys = set(COLLAB_SPLIT.split(akey or ""))
    if (m := FEAT_CREDIT.search(title or "")):
        keys |= {artist_key(name) for name in CREDIT_SPLIT.split(m.group(1) or m.group(2)) if name.strip()}
    return {aliases.get(k, k) for k in keys if k} - not_artists


def _artist_rules() -> tuple[dict[str, str], set[str], set[str]]:
    """(aliases, not_artists, keep_together) from the merged rules. Missing rules = none."""
    data = rules.load()
    return (dict(data.get("aliases", {})), set(data.get("not_artists", [])), set(data.get("keep_together", [])))


def _apply_artist_rules(row: dict, aliases: dict[str, str], not_artists: set[str],
                        keep_together: set[str]) -> list[dict]:
    """Return the row once per artist it belongs to: aliases applied, collabs split, non-artists emptied.
    A collab like 'young thug and gunna' gives one row for each of the two artists."""
    key = row["artist_key"]
    if key in not_artists:
        return [{**row, "artist_key": "", "artist": ""}]
    # A collab credits each artist in it ('young thug and gunna' -> Young Thug and Gunna).
    parts = [key] if key in keep_together else [p for p in COLLAB_SPLIT.split(key) if p] or [key]
    return [{**row, "artist_key": aliases.get(part, part), "artist": row["artist"] if len(parts) == 1 else part}
            for part in parts]


def _names_for(raw_rows, rows) -> dict[str, str]:
    """Display name for every artist key in `rows`. Prefers the spelling used in the raw rows; a collab
    part that never appears alone falls back to its title-cased key."""
    raw = _display_names(raw_rows)
    return {r["artist_key"]: raw.get(r["artist_key"]) or r["artist_key"].title() for r in rows if r["artist_key"]}


def _display_names(rows) -> dict[str, str]:
    """artist_key -> the most common spelling of that artist in these rows ('Gunna' over 'gunna')."""
    counts: dict[str, Counter] = defaultdict(Counter)
    for r in rows:
        counts[r["artist_key"]][r["artist"]] += 1
    return {k: c.most_common(1)[0][0] for k, c in counts.items()}


@dataclass
class Listen:
    ts: int
    dt: datetime            # local time
    artist: str
    artist_key: str
    track: str
    track_key: str
    album: str | None
    source: str
    ms: int

    @property
    def song(self) -> tuple[str, str]:
        return (self.artist_key, self.track_key)


def _load(conn: sqlite3.Connection, tz: ZoneInfo) -> list[Listen]:
    rows = conn.execute(
        """SELECT ts, artist, artist_key, track, track_key, album, source, est_ms FROM plays
           WHERE duplicate_of IS NULL AND source IS NOT NULL ORDER BY ts""").fetchall()
    return [Listen(r["ts"], datetime.fromtimestamp(r["ts"], tz), r["artist"], r["artist_key"], r["track"],
                   r["track_key"], r["album"], r["source"], r["est_ms"] or 0) for r in rows]


def _names(listens: list[Listen]):
    """Most common spelling wins for display names."""
    artist_names, track_names, album_names = defaultdict(Counter), defaultdict(Counter), defaultdict(Counter)
    for l in listens:
        artist_names[l.artist_key][l.artist] += 1
        track_names[l.song][l.track] += 1
        if l.album:
            album_names[(l.artist_key, l.album.lower())][l.album] += 1
    pick = lambda d: {k: c.most_common(1)[0][0] for k, c in d.items()}
    return pick(artist_names), pick(track_names), pick(album_names)


def _minutes(ms: int) -> int:
    return round(ms / 60000)


def _by_source(items: list[Listen]) -> dict:
    c = Counter(l.source for l in items)
    return {s: c[s] for s in SOURCES if c[s]}


def _top_artists_simple(items, artist_name, n=10):
    c = Counter(l.artist_key for l in items)
    return [{"name": artist_name[k], "key": k, "listens": v} for k, v in c.most_common(n)]


def _top_tracks_simple(items, track_name, artist_name, n=10):
    c = Counter(l.song for l in items)
    return [{"title": track_name[s], "artist": artist_name[s[0]], "listens": v} for s, v in c.most_common(n)]


def _sessions(items: list[Listen]) -> list[list[Listen]]:
    sessions, cur = [], []
    for l in items:
        if cur and l.ts - cur[-1].ts > SESSION_GAP_S:
            sessions.append(cur)
            cur = []
        cur.append(l)
    if cur:
        sessions.append(cur)
    return sessions


def _longest_streak(days: set[date]) -> dict:
    best = (0, None, None)
    for d in days:
        if d - timedelta(days=1) in days:
            continue
        end = d
        while end + timedelta(days=1) in days:
            end += timedelta(days=1)
        length = (end - d).days + 1
        if length > best[0]:
            best = (length, d, end)
    return {"days": best[0], "start": best[1] and best[1].isoformat(), "end": best[2] and best[2].isoformat()}


def _focus_sources() -> set[str]:
    """Sources that drive the headline stats. SoundCloud is parked by default; its data is still stored."""
    return set(rules.load().get("focus_sources", ["spotify", "local"]))


def _family_of(tag: str, families: dict[str, list[str]]) -> str:
    for fam, keys in families.items():
        if any(k in tag for k in keys):
            return fam
    return "other"


def _family_mix(genres: list[str], families: dict[str, list[str]]) -> Counter:
    """Share of an artist's genre tags in each broad family (sums to 1)."""
    c = Counter(_family_of(g, families) for g in genres)
    total = sum(c.values())
    return Counter({k: v / total for k, v in c.items()}) if total else Counter()


def _cosine_contrast(a: Counter, b: Counter) -> float:
    """1 - cosine similarity of two family mixes: 0 = same mix, 1 = nothing in common."""
    keys = set(a) | set(b)
    dot = sum(a[k] * b[k] for k in keys)
    na = math.sqrt(sum(v * v for v in a.values()))
    nb = math.sqrt(sum(v * v for v in b.values()))
    return 1 - dot / (na * nb) if na and nb else 1.0


def _families() -> dict[str, list[str]]:
    return dict(rules.load().get("genre_families", {}))


def _softness(mix: Counter, scale: dict[str, float]) -> float | None:
    """0 = soft, 1 = hard: the family mix averaged over the soft-hard scale."""
    if not mix:
        return None
    return sum(share * scale.get(fam, scale.get("other", 0.5)) for fam, share in mix.items())


def _scale() -> dict[str, float]:
    return dict(rules.load().get("soft_hard_scale", {}))


def _duality_pairs() -> list[tuple[str, str]]:
    """Artist pairs compared on genre, from 'duality_pairs' in the rules."""
    return [(normalize_key(a), normalize_key(b)) for a, b in rules.load().get("duality_pairs", [])]


def normalize_key(name: str) -> str:
    return artist_key(name)


def _highlights(conn, listens, artist_name, track_name, tags, album_name_by_key) -> dict:
    """Headline stats for the year: top overall, top per source, longest song, and a duality comparison."""
    def top_song(items):
        if not items:
            return None
        (ak, tk), n = Counter((l.artist_key, l.track_key) for l in items).most_common(1)[0]
        return {"artist": artist_name[ak], "song": track_name[(ak, tk)], "listens": n}

    def top_artist(items):
        if not items:
            return None
        ak, n = Counter(l.artist_key for l in items).most_common(1)[0]
        return {"artist": artist_name[ak], "listens": n}

    by_source = {}
    for src in ("spotify", "local", "soundcloud"):
        items = [l for l in listens if l.source == src]
        if items:
            by_source[src] = {"artist": top_artist(items), "song": top_song(items)}

    # Longest song: the longest known length among the year's songs. Local files and SoundCloud give
    # real lengths; for Spotify it's the longest play time (only when the export is imported).
    known: dict[tuple, tuple[int, str]] = {}
    def offer(key, ms, basis):
        if key[0] and key[1] and ms and (key not in known or ms > known[key][0]):
            known[key] = (int(ms), basis)
    for r in conn.execute("SELECT artist_key, track_key, duration_s FROM local_tracks WHERE duration_s IS NOT NULL"):
        offer((r[0], r[1]), r[2] * 1000, "local file length")
    for r in conn.execute("SELECT artist_key, track_key, duration_ms FROM signals WHERE platform='soundcloud' AND duration_ms IS NOT NULL"):
        offer((r[0], r[1]), r[2], "SoundCloud duration")
    for r in conn.execute("SELECT artist_key, track_key, MAX(ms_played) FROM plays WHERE origin='spotify_history' AND ms_played IS NOT NULL GROUP BY 1, 2"):
        offer((r[0], r[1]), r[2], "Spotify play time")
    longest = None
    for l in listens:
        k = (l.artist_key, l.track_key)
        if k in known and (longest is None or known[k][0] > longest[0]):
            longest = (known[k][0], k, known[k][1])
    longest_song = None
    if longest:
        ms, k, basis = longest
        longest_song = {"artist": artist_name[k[0]], "song": track_name[k], "minutes": round(ms / 60000, 1), "basis": basis}

    def profile(key):
        items = [l for l in listens if l.artist_key == key]
        if not items:
            return None
        n = len(items)
        mix = Counter(l.source for l in items)
        return {"artist": artist_name[key], "listens": n, "minutes": round(sum(l.ms for l in items) / 60000),
                "source_mix": {s: round(c / n, 3) for s, c in mix.items()},
                "night_owl_share": round(sum(l.dt.hour < 5 for l in items) / n, 3),
                "top_song": top_song(items), "genres": tags.get(key, [])[:3]}

    def all_genres(key):
        return tags.get(key, [])

    families = _families()
    scale = _scale()

    def contrast(a_key, b_key):
        pa, pb = profile(a_key), profile(b_key)
        if not pa or not pb:
            return {"a": pa, "b": pb, "contrast": None, "a_families": {}, "b_families": {}, "genre_tags_known": {}}
        fa, fb = _family_mix(all_genres(a_key), families), _family_mix(all_genres(b_key), families)
        sa, sb = _softness(fa, scale), _softness(fb, scale)
        return {"a": pa, "b": pb,
                "contrast": round(abs(sa - sb), 3) if sa is not None and sb is not None else None,
                "softness": {"a": round(sa, 3) if sa is not None else None, "b": round(sb, 3) if sb is not None else None},
                "a_families": {k: round(v, 3) for k, v in fa.most_common()},
                "b_families": {k: round(v, 3) for k, v in fb.most_common()},
                "genre_tags_known": {"a": len(all_genres(a_key)), "b": len(all_genres(b_key))}}

    def auto_pairs(n_pairs=5, min_listens=100, min_tags=5):
        """Your most-listened artists that sound farthest apart: low genre overlap, both with real listening."""
        counts = Counter(l.artist_key for l in listens)
        eligible = [k for k, n in counts.items() if n >= min_listens and len(all_genres(k)) >= min_tags and k in artist_name]
        scored = []
        for i, a in enumerate(eligible):
            for b in eligible[i + 1:]:
                fa, fb = _family_mix(all_genres(a), families), _family_mix(all_genres(b), families)
                sa, sb = _softness(fa, scale), _softness(fb, scale)
                if sa is None or sb is None:
                    continue
                scored.append((abs(sa - sb), min(counts[a], counts[b]), a, b))
        scored.sort(key=lambda x: (-x[0], -x[1]))
        # spread the picks: no artist appears in more than two pairs
        uses: Counter = Counter()
        picked = []
        for _, _, a, b in scored:
            if uses[a] < 2 and uses[b] < 2:
                picked.append((a, b))
                uses[a] += 1
                uses[b] += 1
                if len(picked) == n_pairs:
                    break
        return picked

    def versatility():
        """How spread out your taste is across genres, 0-100. Each listen spreads its weight evenly over its
        artist's genres; the score is the entropy of that spread relative to the most even spread possible."""
        weight: Counter = Counter()
        covered = 0
        for l in listens:
            genres = all_genres(l.artist_key)
            if not genres:
                continue
            covered += 1
            for g in genres:
                weight[g] += 1 / len(genres)
        total = sum(weight.values())
        if len(weight) < 2 or total == 0:
            return {"score": None, "distinct_genres": len(weight), "top_genre_share": None,
                    "coverage": round(covered / len(listens), 3) if listens else 0}
        entropy = -sum((w / total) * math.log2(w / total) for w in weight.values())
        top_share = weight.most_common(1)[0][1] / total
        return {"score": round(100 * entropy / math.log2(len(weight))),
                "distinct_genres": len(weight),
                "top_genre_share": round(top_share, 3),
                "coverage": round(covered / len(listens), 3)}

    pins = _duality_pairs()
    pairs = pins if pins else auto_pairs()
    return {"versatility": versatility(),
            "duality": [contrast(a, b) for a, b in pairs],
            "most_listened_overall": {"artist": top_artist(listens), "song": top_song(listens)},
            "most_listened_by_source": by_source, "longest_song": longest_song}


def build(conn: sqlite3.Connection, year: int, tz_name: str, user: dict, top_n: int = 50) -> dict:
    tz = ZoneInfo(tz_name)
    everything = _load(conn, tz)
    listens = [l for l in everything if l.dt.year == year]
    if not listens:
        raise SystemExit(f"No listens found for {year}. Run the sync/import commands first.")
    artist_name, track_name, album_name = _names(everything)

    first_heard_artist, first_heard_song = {}, {}
    years_heard = defaultdict(set)
    _al, _na, _ = _artist_rules()
    for l in everything:
        first_heard_song.setdefault(l.song, l.dt)
        # every artist a listen credits (collab parts included) gets its first-heard date and years
        for k in _credit_keys(l.artist_key, l.track, _al, _na) or {l.artist_key}:
            first_heard_artist.setdefault(k, l.dt)
            years_heard[k].add(l.dt.year)

    tags = defaultdict(list)
    for r in conn.execute("SELECT artist_key, tag, weight FROM artist_tags ORDER BY weight DESC"):
        if r["tag"] not in NON_GENRE_TAGS:
            tags[r["artist_key"]].append(r["tag"])

    total_ms = sum(l.ms for l in listens)
    days = {l.dt.date() for l in listens}

    # ---- top lists ---------------------------------------------------------
    by_artist = defaultdict(list)
    by_song = defaultdict(list)
    by_album = defaultdict(list)
    _aliases, _not_artists, _ = _artist_rules()
    for l in listens:
        for k in _credit_keys(l.artist_key, l.track, _aliases, _not_artists) or {l.artist_key}:
            artist_name.setdefault(k, k.title())  # a collab part that never plays alone
            if k != l.artist_key:
                track_name.setdefault((k, l.track_key), track_name[l.song])
            by_artist[k].append(l if k == l.artist_key else dataclasses.replace(l, artist_key=k))
        by_song[l.song].append(l)
        if l.album:
            by_album[(l.artist_key, l.album.lower())].append(l)

    def peak_month(items):
        m, n = Counter(l.dt.month for l in items).most_common(1)[0]
        return {"month": m, "listens": n}

    top_artists = []
    for rank, (k, items) in enumerate(sorted(by_artist.items(), key=lambda kv: -len(kv[1]))[:top_n], 1):
        top_artists.append({
            "rank": rank, "name": artist_name[k], "key": k, "listens": len(items),
            "minutes": _minutes(sum(l.ms for l in items)), "share": round(len(items) / len(listens), 4),
            "by_source": _by_source(items), "tags": tags.get(k, [])[:3],
            "first_heard": first_heard_artist[k].date().isoformat(),
            "new_this_year": first_heard_artist[k].year == year,
            "top_track": track_name[Counter(l.song for l in items).most_common(1)[0][0]],
            "peak_month": peak_month(items),
        })

    top_tracks = []
    for rank, (s, items) in enumerate(sorted(by_song.items(), key=lambda kv: -len(kv[1]))[:top_n], 1):
        day, n = Counter(l.dt.date() for l in items).most_common(1)[0]
        top_tracks.append({
            "rank": rank, "title": track_name[s], "artist": artist_name[s[0]], "listens": len(items),
            "minutes": _minutes(sum(l.ms for l in items)), "by_source": _by_source(items),
            "first_heard": first_heard_song[s].date().isoformat(),
            "peak_day": {"date": day.isoformat(), "listens": n},
        })

    top_albums = []
    for rank, (k, items) in enumerate(sorted(by_album.items(), key=lambda kv: -len(kv[1]))[:25], 1):
        top_albums.append({"rank": rank, "title": album_name[k], "artist": artist_name[k[0]],
                           "listens": len(items), "by_source": _by_source(items)})

    # ---- per source --------------------------------------------------------
    sources = {}
    for s in SOURCES:
        items = [l for l in listens if l.source == s]
        if not items:
            continue
        sources[s] = {
            "listens": len(items), "minutes": _minutes(sum(l.ms for l in items)),
            "share": round(len(items) / len(listens), 4),
            "unique_artists": len({l.artist_key for l in items}),
            "top_artists": _top_artists_simple(items, artist_name),
            "top_tracks": _top_tracks_simple(items, track_name, artist_name),
        }
    # Raw likes/reposts drive the totals (each counted once). Artist-level stats use the expanded rows,
    # where a collab counts for each of its artists.
    rules = _artist_rules()
    sc_raw = [dict(r) for r in conn.execute(
        "SELECT kind, ts, artist, artist_key, track, genre, url FROM signals WHERE platform='soundcloud'").fetchall()]
    sc_signals = [out for r in sc_raw for out in _apply_artist_rules(dict(r), *rules)]
    if sc_raw:
        sc = sources.setdefault("soundcloud", {"listens": 0, "minutes": 0, "share": 0.0})
        year_raw = [r for r in sc_raw if r["ts"] and datetime.fromtimestamp(r["ts"], tz).year == year]
        sc["likes_all_time"] = sum(r["kind"] == "like" for r in sc_raw)
        sc["reposts_all_time"] = sum(r["kind"] == "repost" for r in sc_raw)
        sc["likes_this_year"] = sum(r["kind"] == "like" for r in year_raw)
        year_sig = [r for r in sc_signals if r["ts"] and datetime.fromtimestamp(r["ts"], tz).year == year]
        # Likes with no known artist count toward the totals above, but not toward artist-level stats.
        sc_signals = [r for r in sc_signals if r["artist_key"]]
        year_sig = [r for r in year_sig if r["artist_key"]]
        liked = Counter(r["artist_key"] for r in year_sig or sc_signals)
        sig_name = _names_for(sc_raw, sc_signals)
        sc["top_liked_artists"] = [{"name": sig_name[k], "key": k, "likes": v} for k, v in liked.most_common(10)]
        sc["recent_likes"] = [{"title": r["track"], "artist": r["artist"], "url": r["url"]}
                              for r in sorted(sc_raw, key=lambda r: -(r["ts"] or 0))[:10]]
        sc["top_genres"] = [g for g, _ in Counter(r["genre"] for r in sc_raw if r["genre"]).most_common(8)]

    # ---- genres ------------------------------------------------------------
    def genre_mix(items):
        c = Counter()
        for l in items:
            for t in tags.get(l.artist_key, [])[:3]:
                c[t] += 1
        total = sum(c.values()) or 1
        return [{"tag": t, "share": round(n / total, 4)} for t, n in c.most_common(40)]

    genres = {"overall": genre_mix(listens),
              "by_source": {s: genre_mix([l for l in listens if l.source == s]) for s in sources if s != "unknown"}}

    # ---- time --------------------------------------------------------------
    heat = [[0] * 24 for _ in range(7)]
    for l in listens:
        heat[l.dt.weekday()][l.dt.hour] += 1
    months = []
    for m in range(1, 13):
        items = [l for l in listens if l.dt.month == m]
        months.append({
            "month": m, "listens": len(items), "minutes": _minutes(sum(l.ms for l in items)),
            "top_artist": artist_name[Counter(l.artist_key for l in items).most_common(1)[0][0]] if items else None,
            "top_track": track_name[Counter(l.song for l in items).most_common(1)[0][0]] if items else None,
        })
    day_counts = Counter(l.dt.date() for l in listens)
    big_day, big_n = day_counts.most_common(1)[0]
    big_items = [l for l in listens if l.dt.date() == big_day]
    time_block = {
        "by_hour": [sum(heat[d][h] for d in range(7)) for h in range(24)],
        "by_weekday": [sum(row) for row in heat],          # 0 = Monday
        "heatmap": heat,                                    # [weekday][hour]
        "by_month": months,
        "biggest_day": {"date": big_day.isoformat(), "listens": big_n,
                        "minutes": _minutes(sum(l.ms for l in big_items)),
                        "top_track": track_name[Counter(l.song for l in big_items).most_common(1)[0][0]]},
        "longest_streak": _longest_streak(days),
        "night_owl_share": round(sum(1 for l in listens if l.dt.hour < 5) / len(listens), 4),
    }

    # ---- discovery & loyalty ----------------------------------------------
    new_artists = [k for k in by_artist if first_heard_artist[k].year == year]
    discovery = {
        "new_artists": len(new_artists),
        "new_artist_listen_share": round(sum(len(by_artist[k]) for k in new_artists) / len(listens), 4),
        "top_new_artists": [{"name": artist_name[k], "listens": len(by_artist[k]),
                             "first_heard": first_heard_artist[k].date().isoformat()}
                            for k in sorted(new_artists, key=lambda k: -len(by_artist[k]))[:10]],
        "longtime_favorites": [{"name": artist_name[k], "years": sorted(years_heard[k]), "listens": len(by_artist[k])}
                               for k in sorted(by_artist, key=lambda k: (-len(years_heard[k]), -len(by_artist[k])))[:10]
                               if len(years_heard[k]) > 1],
    }

    # ---- obsessions --------------------------------------------------------
    repeat = Counter((l.song, l.dt.date()) for l in listens)
    (rs, rd), rn = repeat.most_common(1)[0]
    sessions = _sessions(listens)
    binge = max(sessions, key=len)
    binge_artist, binge_n = Counter(l.artist_key for l in binge).most_common(1)[0]
    obsessions = {
        "on_repeat": {"title": track_name[rs], "artist": artist_name[rs[0]], "date": rd.isoformat(), "listens": rn},
        "longest_session": {"start": binge[0].dt.isoformat(), "listens": len(binge),
                            "minutes": round((binge[-1].ts - binge[0].ts + binge[-1].ms / 1000) / 60),
                            "main_artist": artist_name[binge_artist], "main_artist_listens": binge_n},
        "sessions": len(sessions),
    }

    focus = _focus_sources()
    focus_listens = [l for l in listens if l.source in focus]
    highlights = _highlights(conn, focus_listens, artist_name, track_name, tags, album_name)

    # ---- top duos: pairs of artists credited on the same listen ------------
    aliases, not_artists, _ = _artist_rules()
    def credited_raw(akey: str, title: str) -> set[str]:
        return _credit_keys(akey, title, aliases, not_artists)

    # Each song counts once per pair, however many times it was played, so one repeat track can't dominate.
    duo_songs: dict[tuple, set] = defaultdict(set)
    for l in focus_listens:
        for pair in combinations(sorted(credited_raw(l.artist_key, l.track)), 2):
            duo_songs[pair].add((l.artist_key, l.track_key))
    for r in (sc_raw if "soundcloud" in focus else []):  # SoundCloud likes: the collab string is in the artist or the title
        song = (r["artist_key"], track_key(r["track"]))
        for pair in combinations(sorted(credited_raw(r["artist_key"], r["track"])), 2):
            duo_songs[pair].add(song)
    duo_count = Counter({pair: len(songs) for pair, songs in duo_songs.items()})
    duos = [{"rank": i, "artists": [artist_name.get(a, a.title()) for a in pair], "songs": n}
            for i, (pair, n) in enumerate(duo_count.most_common(50), 1)]

    # ---- overlap / exclusives ---------------------------------------------
    sets = {s: {l.artist_key for l in listens if l.source == s} for s in ("spotify", "local", "soundcloud")}
    sc_signal_artists = {r["artist_key"] for r in sc_signals}
    sets["soundcloud"] |= sc_signal_artists
    all_played = {l.artist_key for l in everything}
    overlap = {
        "spotify": len(sets["spotify"]), "local": len(sets["local"]), "soundcloud": len(sets["soundcloud"]),
        "spotify_local": len(sets["spotify"] & sets["local"]),
        "spotify_soundcloud": len(sets["spotify"] & sets["soundcloud"]),
        "local_soundcloud": len(sets["local"] & sets["soundcloud"]),
        "all_three": len(sets["spotify"] & sets["local"] & sets["soundcloud"]),
    }
    sig_name = _names_for(sc_raw, sc_signals)
    exclusives = {
        "local_only": [artist_name[k] for k in sorted(sets["local"] - sets["spotify"] - sets["soundcloud"],
                                                      key=lambda k: (-len(by_artist.get(k, [])), k))[:15]],
        "soundcloud_only_never_played": [sig_name[k] for k in sorted(sc_signal_artists - all_played)][:25],
        "spotify_only": [artist_name[k] for k in sorted(sets["spotify"] - sets["local"] - sets["soundcloud"],
                                                        key=lambda k: (-len(by_artist.get(k, [])), k))[:15]],
    }

    # ---- landscape graph ---------------------------------------------------
    node_keys = [a["key"] for a in top_artists[:100]] if len(top_artists) >= 100 else \
        [k for k, _ in sorted(by_artist.items(), key=lambda kv: (-len(kv[1]), kv[0]))[:100]]
    in_graph = set(node_keys)
    edges = Counter()
    for sess in sessions:
        seq = [l.artist_key for l in sess if l.artist_key in in_graph]
        for i, a in enumerate(seq):
            for b in seq[i + 1:i + 4]:
                if a != b:
                    edges[tuple(sorted((a, b)))] += 1
    nodes = []
    for k in node_keys:
        mix = _by_source(by_artist[k])
        nodes.append({"id": k, "name": artist_name[k], "listens": len(by_artist[k]),
                      "primary_source": max(mix, key=mix.get), "source_mix": mix,
                      "tag": (tags.get(k) or [None])[0], "new_this_year": first_heard_artist[k].year == year,
                      "soundcloud_liked": k in sc_signal_artists})
    liked_counts = Counter(r["artist_key"] for r in sc_signals)
    for k in sorted(sc_signal_artists - all_played, key=lambda k: (-liked_counts[k], k))[:40]:
        nodes.append({"id": k, "name": sig_name[k], "listens": 0, "primary_source": "soundcloud",
                      "source_mix": {}, "tag": None, "new_this_year": None, "soundcloud_liked": True,
                      "signal_only": True, "likes": liked_counts[k]})
    landscape = {
        "nodes": nodes,
        "edges": [{"source": a, "target": b, "weight": w} for (a, b), w in edges.most_common(400) if w >= 2],
        "note": "Edges = artists played near each other in the same listening session. Layout is up to the front end.",
    }

    attribution = dict(conn.execute(
        "SELECT attribution, COUNT(*) FROM plays WHERE duplicate_of IS NULL GROUP BY attribution").fetchall())

    return {
        "schema_version": SCHEMA_VERSION,
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "year": year, "timezone": tz_name, "user": user,
        "coverage": {
            "first_listen": listens[0].dt.isoformat(), "last_listen": listens[-1].dt.isoformat(),
            "sources_present": sorted(sources), "attribution": attribution,
            "minutes_are_estimates": any(l.ms and l.source != "spotify" for l in listens),
        },
        "totals": {
            "listens": len(listens), "minutes": _minutes(total_ms), "hours": round(total_ms / 3.6e6, 1),
            "unique_artists": len(by_artist), "unique_tracks": len(by_song), "unique_albums": len(by_album),
            "days_listened": len(days), "avg_listens_per_active_day": round(len(listens) / len(days), 1),
        },
        "sources": sources,
        "top_artists": top_artists, "top_tracks": top_tracks, "top_albums": top_albums,
        "genres": genres, "time": time_block, "discovery": discovery, "obsessions": obsessions,
        "duos": duos,
        "highlights": highlights,
        "overlap": overlap, "exclusives": exclusives, "landscape": landscape,
    }


def write(data: dict, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False))
