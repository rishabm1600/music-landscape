"""Canonical keys so the same song matches across sources.

"Golden Girl (feat. Tyler, The Creator)" on Spotify, "Golden Girl" on Last.fm and
"36 Golden Girl (feat. Tyler, Th.mp3" on disk should all resolve to one track_key.
"""
from __future__ import annotations

import re
import unicodedata

_BRACKETED_NOISE = re.compile(
    r"[\(\[]\s*(feat\.?|ft\.?|featuring|with|prod\.?|produced by|explicit|clean|"
    r"remaster(ed)?|\d{4} remaster(ed)?|official (audio|video|music video)|music video|best version|audio|lyrics?|visuali[sz]er)\b[^\)\]]*[\)\]]?",
    re.IGNORECASE,
)
_DASH_SUFFIX = re.compile(r"\s+-\s+(\d{4}\s+)?(remaster(ed)?|single version|radio edit|mono|stereo).*$", re.I)
_TRAILING_FEAT = re.compile(r"\s+(feat\.?|ft\.?|featuring)\s+.*$", re.IGNORECASE)
_TRACK_NUMBER = re.compile(r"^\s*(\d{1,3})[\s.\-_]+(?=\D)")
_NON_WORD = re.compile(r"[^\w\s]")
_SPACES = re.compile(r"\s+")


def _fold(text: str) -> str:
    text = unicodedata.normalize("NFKD", text)
    text = "".join(c for c in text if not unicodedata.combining(c))
    text = text.replace("&", " and ").replace("$", "s")
    text = _NON_WORD.sub(" ", text.lower())
    return _SPACES.sub(" ", text).strip()


def clean_title(title: str) -> str:
    """Display-safe title with feat./prod. tags removed. Keeps (Snippet), (Remix) etc."""
    title = title or ""
    title = _BRACKETED_NOISE.sub("", title)
    title = _DASH_SUFFIX.sub("", title)
    title = _TRAILING_FEAT.sub("", title)
    return _SPACES.sub(" ", title).strip(" -")


def track_key(title: str) -> str:
    return _fold(clean_title(title))


def split_artist_title(title: str) -> tuple[str, str] | None:
    """'Lil Uzi Vert - Big Watch' -> ('Lil Uzi Vert', 'Big Watch'). None if there's no ' - ' split."""
    cleaned = clean_title(title)
    if " - " in cleaned:
        left, _, right = cleaned.partition(" - ")
        if left.strip() and right.strip():
            return left.strip(), right.strip()
    return None


def artist_key(artist: str) -> str:
    artist = _TRAILING_FEAT.sub("", artist or "")
    artist = re.sub(r"^the\s+", "", artist.strip(), flags=re.I)
    return _fold(artist)


def song_key(artist: str, title: str) -> str:
    return f"{artist_key(artist)}::{track_key(title)}"


def title_from_filename(stem: str) -> str:
    """'17 Hardest Thing (prod. Midi Ma' -> 'Hardest Thing'. Handles truncated brackets."""
    stem = _TRACK_NUMBER.sub("", stem)
    stem = re.sub(r"[\(\[][^\)\]]*$", "", stem)  # unclosed bracket from a truncated filename
    return clean_title(stem)


def split_soundcloud_title(title: str, uploader: str) -> tuple[str, str]:
    """SoundCloud titles are often 'Artist - Song'. Returns (artist, title)."""
    if " - " in title:
        left, right = title.split(" - ", 1)
        if left.strip() and right.strip():
            return left.strip(), right.strip()
    return uploader, title
