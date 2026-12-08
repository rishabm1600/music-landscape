"""Work out which platform each listen came from, and remove double counts.

Last.fm doesn't record where a scrobble came from, so each Last.fm play is checked in order:
  1. A Spotify-history play of the same song within 10 min  -> spotify  (and that Spotify row
     is marked duplicate_of so the listen counts once)
  2. The song is one of your local files                     -> local
  3. You liked/reposted the song on SoundCloud               -> soundcloud
  4. Spotify history exists for that period but has no match -> unknown (not Spotify)
  5. Otherwise, if SPOTIFY_SCROBBLES=true                    -> spotify (default)
Spotify-history plays with no Last.fm match (e.g. before you linked Last.fm) stay as their own listens.
Re-run any time; it recomputes from scratch.
"""
from __future__ import annotations

import bisect
import re
import sqlite3
from collections import defaultdict

from . import rules
from .normalize import _fold, artist_key, track_key

MATCH_WINDOW_S = 600


def _uploader_aliases() -> dict[str, str]:
    """uploader key -> artist key, from 'aliases' in the merged rules."""
    return dict(rules.load().get("aliases", {}))


def _uploader_keywords() -> dict[str, str]:
    """keyword -> artist key, from 'uploader_keywords' in the merged rules."""
    return dict(rules.load().get("uploader_keywords", {}))


def resolve_soundcloud_artists(conn: sqlite3.Connection) -> int:
    """Give blank-artist SoundCloud likes an artist when the title starts with a known artist, e.g.
    'Veeze- Painting Pictures' -> Veeze / Painting Pictures. Known artists come from your Last.fm and
    Spotify history. Runs before attribution; returns how many likes were resolved."""
    known = {}
    for r in conn.execute("""SELECT artist_key, MIN(artist) AS name FROM plays
                             WHERE artist_key <> '' AND LENGTH(artist_key) >= 4 GROUP BY artist_key"""):
        known[r["artist_key"]] = r["name"]
    ordered = sorted(known, key=len, reverse=True)  # longest name first, so 'lil uzi vert' beats 'lil uzi'
    patterns = [(k, re.compile(r"^\s*" + r"\W*".join(re.escape(w) for w in k.split()) + r"\s*[-\u2013:|~]\s*(.+)$",
                               re.IGNORECASE)) for k in ordered]
    uploader_alias = _uploader_aliases()
    resolved = 0
    rows = conn.execute("SELECT kind, url, track, uploader FROM signals WHERE platform='soundcloud' AND artist_key=''").fetchall()
    for r in rows:
        up = (r["uploader"] or "").strip()
        hit = next(((u, c) for u, c in uploader_alias.items() if up and (artist_key(up) == u or artist_key(up).startswith(u + " "))), None)
        if not hit and up:  # account names that contain a keyword, e.g. 'uzi' in 'uzi_love' -> Lil Uzi Vert
            up_f = _fold(up).replace(" ", "")
            hit = next(((kw, c) for kw, c in _uploader_keywords().items() if kw in up_f), None)
        if hit:  # someone's uploads account, e.g. '9' or 'ribeye' -> the artist you mapped it to
            canon = hit[1]
            conn.execute("""UPDATE signals SET artist=?, artist_key=? WHERE platform='soundcloud' AND kind=? AND url=?""",
                         (known.get(canon, canon.title()), canon, r["kind"], r["url"]))
            resolved += 1
            continue
        for k, pat in patterns:
            m = pat.match(r["track"] or "")
            if m and m.group(1).strip():
                rest = m.group(1).strip()
                conn.execute("""UPDATE signals SET artist=?, artist_key=?, track=?, track_key=?
                                WHERE platform='soundcloud' AND kind=? AND url=?""",
                             (known[k], k, rest, track_key(rest), r["kind"], r["url"]))
                resolved += 1
                break
        else:
            # An artist's own account uploading their track (e.g. uploader 'Travis Scott', title 'A man').
            up_key = artist_key(up)
            if up and up_key in known:
                conn.execute("""UPDATE signals SET artist=?, artist_key=? WHERE platform='soundcloud' AND kind=? AND url=?""",
                             (known[up_key], up_key, r["kind"], r["url"]))
                resolved += 1
            else:
                # Your rule: if an artist's name is in the title, the song is theirs (longest name wins).
                # Checked as whole words, and without spaces too, so 'LilUziVert' finds 'lil uzi vert'.
                title_f = _fold(r["track"] or "")
                title_nospace = title_f.replace(" ", "")
                hit_key = None
                for k in ordered:  # longest names first
                    if re.search(r"(?<![a-z0-9])" + re.escape(k) + r"(?![a-z0-9])", title_f) or (
                            len(k) >= 6 and k.replace(" ", "") in title_nospace):
                        hit_key = k
                        break
                if hit_key:
                    conn.execute("""UPDATE signals SET artist=?, artist_key=? WHERE platform='soundcloud' AND kind=? AND url=?""",
                                 (known[hit_key], hit_key, r["kind"], r["url"]))
                    resolved += 1
    conn.commit()
    return resolved


def run(conn: sqlite3.Connection, spotify_scrobbles: bool = True, default_ms: int = 200_000) -> dict:
    resolve_soundcloud_artists(conn)
    conn.execute("UPDATE plays SET source=NULL, attribution=NULL, duplicate_of=NULL, est_ms=NULL")

    # A local file only counts as a match when the artist AND the title both match. Title alone
    # gave false positives (e.g. "Heartbeat" by someone else was tagged as a local file).
    local_full, local_dur = set(), {}
    for r in conn.execute("SELECT artist_key, track_key, duration_s FROM local_tracks"):
        if r["artist_key"]:
            local_full.add((r["artist_key"], r["track_key"]))
        if r["duration_s"]:
            local_dur[r["track_key"]] = int(r["duration_s"] * 1000)

    # SoundCloud likes use the same artist rules as the build: aliases, collab credit, non-artists.
    from .build import _artist_rules, _credit_keys
    aliases, not_artists, _ = _artist_rules()
    sc_songs, sc_dur = set(), {}
    for r in conn.execute("SELECT artist_key, track_key, track, duration_ms FROM signals WHERE platform='soundcloud'"):
        for k in _credit_keys(r["artist_key"], r["track"], aliases, not_artists):
            sc_songs.add((k, r["track_key"]))
            if r["duration_ms"]:
                sc_dur[(k, r["track_key"])] = r["duration_ms"]

    # Spotify history indexed by song -> sorted [(ts, id, ms)]
    spot = defaultdict(list)
    spot_range = None
    for r in conn.execute("SELECT id, ts, artist_key, track_key, ms_played FROM plays WHERE origin='spotify_history' ORDER BY ts"):
        spot[(r["artist_key"], r["track_key"])].append((r["ts"], r["id"], r["ms_played"]))
        spot_range = (spot_range[0] if spot_range else r["ts"], r["ts"])
    spot_ts = {k: [t for t, _, _ in v] for k, v in spot.items()}
    used: set[int] = set()

    updates, dup_updates = [], []
    counts = defaultdict(int)
    for r in conn.execute("SELECT id, ts, artist_key, track_key, track FROM plays WHERE origin='lastfm'"):
        song = (r["artist_key"], r["track_key"])
        # a collab play matches a SoundCloud like of either artist
        sc_match = next((c for c in _credit_keys(r["artist_key"], r["track"], aliases, not_artists)
                         if (c, r["track_key"]) in sc_songs), None)
        source = reason = None
        est = None

        candidates = spot.get(song)
        if candidates:
            times = spot_ts[song]
            i = bisect.bisect_left(times, r["ts"] - MATCH_WINDOW_S)
            while i < len(times) and times[i] <= r["ts"] + MATCH_WINDOW_S:
                _, sid, ms = candidates[i]
                if sid not in used:
                    used.add(sid)
                    dup_updates.append((r["id"], sid))
                    source, reason, est = "spotify", "spotify_history_match", ms
                    break
                i += 1

        if not source and song in local_full:
            source, reason = "local", "local_file"
            est = local_dur.get(r["track_key"])
        if not source and sc_match:
            source, reason = "soundcloud", "soundcloud_like"
            est = sc_dur.get((sc_match, r["track_key"]))
        if not source and spot_range and spot_range[0] <= r["ts"] <= spot_range[1]:
            source, reason = "unknown", "not_in_spotify_history"
        if not source:
            source, reason = ("spotify", "default") if spotify_scrobbles else ("unknown", "default")

        est = est or local_dur.get(r["track_key"]) or default_ms
        updates.append((source, reason, est, r["id"]))
        counts[source] += 1

    conn.executemany("UPDATE plays SET source=?, attribution=?, est_ms=? WHERE id=?", updates)
    conn.executemany("UPDATE plays SET duplicate_of=? WHERE id=?", dup_updates)
    cur = conn.execute("""UPDATE plays SET source='spotify', attribution='spotify_history_only', est_ms=ms_played
                          WHERE origin='spotify_history' AND duplicate_of IS NULL""")
    counts["spotify_history_only"] = cur.rowcount
    counts["deduplicated"] = len(dup_updates)
    conn.commit()
    return dict(counts)
