"""Matching rules: shared defaults plus your personal overrides.

- landscape/artist_aliases.json  shared, generic defaults (genre families, soft-hard scale, ...)
- user_rules.json (project root) your personal rules, gitignored. See user_rules.example.json.

The user file is merged on top of the shared one. Dicts are merged (user wins on a clash),
lists are extended (duplicates dropped), anything else is replaced.
"""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SHARED_FILE = Path(__file__).resolve().parent / "artist_aliases.json"
USER_FILE = ROOT / "user_rules.json"


@lru_cache(maxsize=1)
def load() -> dict:
    data = json.loads(SHARED_FILE.read_text(encoding="utf-8")) if SHARED_FILE.exists() else {}
    if not USER_FILE.exists():
        return data
    for key, value in json.loads(USER_FILE.read_text(encoding="utf-8")).items():
        if key.startswith("_"):
            continue
        base = data.get(key)
        if isinstance(value, dict) and isinstance(base, dict):
            data[key] = {**base, **value}
        elif isinstance(value, list) and isinstance(base, list):
            data[key] = base + [v for v in value if v not in base]
        else:
            data[key] = value
    return data
