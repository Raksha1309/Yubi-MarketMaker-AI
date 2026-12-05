"""Unit tests for the Streamlit dashboard API client and data formatting helpers."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

# Allow importing dashboard/app.py cleanly from tests.
ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from dashboard.app import ApiClientError, MarketMakerApiClient, _build_steps_dataframe
from marketmaker.api.routes import create_app

pytestmark = pytest.mark.unit


class _TestClientTransport(httpx.BaseTransport):
    """Bridges real httpx.Client requests directly into FastAPI TestClient in-process."""

    def __init__(self, test_client: TestClient) -> None:
        self._tc = test_client

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        resp = self._tc.request(
            method=request.method,
            url=str(request.url),
            content=request.content,
            headers=dict(request.headers),
        )
        return httpx.Response(
            status_code=resp.status_code,
            headers=dict(resp.headers),
            content=resp.content,
        )


def test_dashboard_api_client_consumes_fastapi_end_to_end(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """MarketMakerApiClient interacts cleanly with FastAPI endpoints without duplicating trading logic."""
    app = create_app(
        db_path=tmp_path / "dash_test.db",
        default_benchmark_json=tmp_path / "missing_bench.json",
    )
    tc = TestClient(app)
    transport = _TestClientTransport(tc)

    orig_client_cls = httpx.Client

    def _patched_client(*args: object, **kwargs: object) -> httpx.Client:
        kwargs["transport"] = transport
        return orig_client_cls(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(httpx, "Client", _patched_client)

    api = MarketMakerApiClient(base_url="http://testserver")
    assert api.health()["status"] == "ok"

    start_res = api.start_simulation(
        {"strategy_name": "adaptive", "scenario": "NORMAL", "seed": 42, "num_steps": 30}
    )
    sid = start_res["session_id"]
    assert start_res["status"] == "COMPLETED"

    mkt = api.market_state(session_id=sid)
    inv = api.inventory(session_id=sid)
    risk = api.risk(session_id=sid)
    analytics = api.analytics(session_id=sid)
    sessions = api.sessions()

    assert mkt["has_data"] is True
    assert analytics["metrics"]["num_steps"] == 30
    assert len(sessions["sessions"]) == 1

    df = _build_steps_dataframe(inv["history"], risk["history"], mkt["history"])
    assert len(df) == 30
    assert "equity" in df.columns
    assert "drawdown_pct" in df.columns
    assert "primary_action" in df.columns

    # Missing session raises clean ApiClientError.
    with pytest.raises(ApiClientError):
        api.session_detail("does-not-exist")


def test_dashboard_dataframe_handles_empty_data_without_fabrication() -> None:
    """Empty API histories produce an empty DataFrame (no fabricated rows)."""
    empty_df = _build_steps_dataframe([], [], [])
    assert empty_df.empty

