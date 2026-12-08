"""Describe a data export (folder or .zip) without importing it.

Used before writing an importer for a new export, e.g. SoundCloud's data download. Reads only: nothing
is extracted to disk, and only the first part of each file is parsed. Report it, then decide what to import.
"""
from __future__ import annotations

import csv
import io
import json
import zipfile
from pathlib import Path

SAMPLE_BYTES = 200_000  # enough to read the header or first records of a big file


def _describe(name: str, size: int, head: bytes) -> dict:
    info = {"file": name, "bytes": size}
    text = head.decode("utf-8", errors="replace")
    lower = name.lower()
    try:
        if lower.endswith(".json"):
            data = json.loads(head.decode("utf-8")) if size <= SAMPLE_BYTES else None
            if data is None:  # too big to load whole: parse only the first record
                first = text[text.find("{"):] if "{" in text else ""
                data = json.JSONDecoder().raw_decode(first)[0] if first else None
            if isinstance(data, list):
                info["kind"] = f"json list, first item keys: {sorted(data[0]) if data and isinstance(data[0], dict) else type(data[0]).__name__ if data else 'empty'}"
            elif isinstance(data, dict):
                info["kind"] = f"json object, keys: {sorted(data)[:20]}"
            else:
                info["kind"] = "json"
        elif lower.endswith((".csv", ".tsv", ".txt")):
            reader = csv.reader(io.StringIO(text))
            info["kind"] = f"delimited text, header: {next(reader, [])[:20]}"
        else:
            info["kind"] = "other"
    except (ValueError, UnicodeDecodeError, json.JSONDecodeError):
        info["kind"] = "could not parse the start of this file"
    return info


def inspect(path: Path) -> list[dict]:
    if path.is_dir():
        out = []
        for f in sorted(p for p in path.rglob("*") if p.is_file()):
            with f.open("rb") as fh:
                out.append(_describe(str(f.relative_to(path)), f.stat().st_size, fh.read(SAMPLE_BYTES)))
        return out
    if zipfile.is_zipfile(path):
        out = []
        with zipfile.ZipFile(path) as z:
            for info in sorted(z.infolist(), key=lambda i: i.filename):
                if info.is_dir():
                    continue
                with z.open(info) as fh:
                    out.append(_describe(info.filename, info.file_size, fh.read(SAMPLE_BYTES)))
        return out
    raise SystemExit(f"{path} is not a folder or a .zip file.")


def report(path: Path) -> str:
    lines = []
    for f in inspect(path):
        lines.append(f"{f['file']}  ({f['bytes']:,} bytes)\n    {f['kind']}")
    return "\n".join(lines) if lines else "No files found."
