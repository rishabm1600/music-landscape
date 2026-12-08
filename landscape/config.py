"""Settings, read from environment variables or a .env file in the project root."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load_dotenv(path: Path) -> None:
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


_load_dotenv(ROOT / ".env")


@dataclass(frozen=True)
class Config:
    # No personal defaults: each user sets these in .env (see .env.example). Blank = that source is skipped.
    lastfm_user: str = os.environ.get("LASTFM_USER", "")
    lastfm_api_key: str = os.environ.get("LASTFM_API_KEY", "")
    soundcloud_user: str = os.environ.get("SOUNDCLOUD_USER", "")
    soundcloud_client_id: str = os.environ.get("SOUNDCLOUD_CLIENT_ID", "")
    discogs_token: str = os.environ.get("DISCOGS_TOKEN", "")
    # IANA name, e.g. America/New_York. Used to decide which calendar day/year a listen belongs to.
    timezone: str = os.environ.get("TIMEZONE", "UTC")
    # True only if your Spotify is linked to Last.fm. Unattributed scrobbles then count as Spotify.
    spotify_scrobbles: bool = os.environ.get("SPOTIFY_SCROBBLES", "false").lower() == "true"
    # Used when no real track length is known (Last.fm doesn't store durations).
    default_track_seconds: int = int(os.environ.get("DEFAULT_TRACK_SECONDS", "200"))
    db_path: Path = Path(os.environ.get("DB_PATH", str(ROOT / "data" / "landscape.db")))
    out_path: Path = Path(os.environ.get("OUT_PATH", str(ROOT / "data" / "wrapped.json")))


CONFIG = Config()
