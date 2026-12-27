from __future__ import annotations

from pathlib import Path
import sys

SRC_DIR = str(Path(__file__).resolve().parents[1] / "src")
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

from fastapi.testclient import TestClient
from app.main import app


def test_dispatch_console_serves_html_and_assets():
    with TestClient(app) as client:
        res = client.get("/")
        assert res.status_code == 200
        assert "text/html" in res.headers["content-type"]
        assert "HomeCare Voice Dispatch Console" in res.text
        assert "/static/styles.css" in res.text
        assert "/static/app.js" in res.text

        # Verify key console sections & interactive elements are present in HTML
        for marker in (
            "Call Simulator",
            "DTMF Keypad",
            "btn-run-batch",
            "btn-reset-seed",
            "visit-select",
            "schedule-matrix-tbody",
            "handoffs-list",
        ):
            assert marker in res.text

        css_res = client.get("/static/styles.css")
        assert css_res.status_code == 200
        assert "--bg-canvas" in css_res.text or "body" in css_res.text

        js_res = client.get("/static/app.js")
        assert js_res.status_code == 200
        assert "renderTurnResult" in js_res.text
        assert "/ws/calls/" in js_res.text
