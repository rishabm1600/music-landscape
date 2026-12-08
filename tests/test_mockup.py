"""Mockup renderer tests. Uses the same offline fixture as test_pipeline.py.

Run:  python -m pytest -q
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from landscape import attribution, build, mockup
from landscape.db import connect
from test_pipeline import make_fixture


def _fixture_data(tmp: Path):
    conn = connect(tmp / "t.db")
    make_fixture(conn, tmp)
    attribution.run(conn)
    wrapped = build.build(conn, 2026, "America/Los_Angeles", {"lastfm": "test-user", "soundcloud": "test-user"})
    return conn, wrapped


def test_view_data_has_every_field_the_template_reads():
    with tempfile.TemporaryDirectory() as d:
        conn, wrapped = _fixture_data(Path(d))
        data = mockup.view_data(conn, wrapped, "America/Los_Angeles")
        for key in ("year", "listens", "hours", "artists", "tracks", "albums", "days", "years", "src", "topArtist",
                    "topTrack", "topAlbum", "duality", "versatility", "byHour", "byWeekday", "heat", "session",
                    "discovery", "extra"):
            assert key in data, key
        assert data["listens"] == wrapped["totals"]["listens"]
        assert data["years"][-1]["y"] == 2026 and data["years"][-1]["n"] == data["listens"]
        assert len(data["heat"]) == 7 and all(len(row) == 24 for row in data["heat"])
        assert len(data["byHour"]) == 24 and len(data["byWeekday"]) == 7
        extra = data["extra"]
        assert set(extra) >= {"top5Artists", "top5All", "top5Local", "top5Albums", "seasons", "peakMonth"}
        assert len(extra["top5All"]) <= 5 and len(extra["top5Albums"]) <= 5
        assert all(s["name"] in mockup.SEASON_ORDER for s in extra["seasons"])
        json.dumps(data)


def test_render_html_injects_data_and_escapes_script_close():
    data = {"year": 2026, "note": "</script><b>x</b>"}
    html = mockup.render_html(data)
    assert "/*DATA*/null" not in html
    assert "</script>" not in html.split("<script>", 1)[1].split("const fmt", 1)[0]
    assert '"year": 2026' in html


def test_static_render_writes_cards_into_the_page():
    node = shutil.which("node")
    if node is None:
        pytest.skip("node not installed")
    with tempfile.TemporaryDirectory() as d:
        tmp = Path(d)
        conn, wrapped = _fixture_data(tmp)
        data = mockup.view_data(conn, wrapped, "America/Los_Angeles")
        src = tmp / "in.html"
        out = tmp / "out.html"
        src.write_text(mockup.render_html(data), encoding="utf-8")
        subprocess.run([node, str(mockup.MOCKUP_DIR / "render_static.js"), str(src), str(out)], check=True)
        page = out.read_text(encoding="utf-8")
        body = page[page.index('<main class="story" id="story">'):page.index("</main>")]
        assert body.count('class="slide') >= 10
        assert "undefined" not in body and "NaN" not in body
