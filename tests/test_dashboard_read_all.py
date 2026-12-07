"""Read websites: "Read all" keeps going in batches of 200 until done."""

import asyncio
import tempfile
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import sellbird.dashboard as dash
import sellbird.pipeline as pipeline
from sellbird.state import StateManager


@pytest.fixture
def client(monkeypatch):
    # The run state is module-global: put it back afterwards for other tests.
    monkeypatch.setattr(dash, "_discovery_kind", "discover")
    monkeypatch.setattr(dash, "_discovery_report", None)
    with tempfile.TemporaryDirectory() as tmp:
        monkeypatch.setattr(dash, "DB_PATH", Path(tmp) / "sellbird.db")
        monkeypatch.setattr(dash, "WEB_DIR", Path(__file__).resolve().parent.parent / "sellbird" / "web")
        dash.token_store.configure(Path(tmp) / "data" / "dashboard-token")
        token = dash.token_store.get()
        with TestClient(dash.app, base_url="http://127.0.0.1:5555",
                        headers={"Authorization": f"Bearer {token}"}) as c:
            yield c


class Queue:
    """A pretend backlog: each batch reads up to 200 and shrinks the count."""

    def __init__(self, pending, per_batch=None, fail_first=0):
        self.pending, self.per_batch, self.fail_first = pending, per_batch, fail_first
        self.batches = []

    async def count(self, _self=None, stale_days=90):
        return self.pending

    async def stage(self, state, limit=100, stale_days=90, config=None, concurrency=1, should_stop=None):
        if self.fail_first:
            self.fail_first -= 1
            raise RuntimeError("boom")
        n = min(limit, self.pending)
        self.batches.append(n)
        self.pending -= n if self.per_batch is None else self.per_batch
        return n, n * 3, "run"


def _wait(client):
    deadline = time.time() + 10
    while time.time() < deadline:
        data = client.get("/api/discover/providers").json()
        if not data["running"]:
            return data
        time.sleep(0.05)
    raise AssertionError("run did not finish")


def _install(monkeypatch, queue):
    monkeypatch.setattr(StateManager, "count_companies_needing_profile", queue.count)
    monkeypatch.setattr(pipeline, "run_profile_stage", queue.stage)

    real_sleep = asyncio.sleep

    async def quick(_seconds, *a, **k):
        await real_sleep(0)
    monkeypatch.setattr(dash.asyncio, "sleep", quick)


def test_plain_run_reads_one_batch_only(client, monkeypatch):
    queue = Queue(450)
    _install(monkeypatch, queue)
    assert client.post("/api/profile/run").json()["success"] is True
    data = _wait(client)
    assert queue.batches == [200] and data["last_report"]["profiled_companies"] == 200


def test_read_all_loops_until_nothing_is_left(client, monkeypatch):
    queue = Queue(450)
    _install(monkeypatch, queue)
    assert client.post("/api/profile/run?all=1").json() == {"success": True, "pending": 450}
    data = _wait(client)
    assert queue.batches == [200, 200, 50]
    report = data["last_report"]
    assert report["profiled_companies"] == 450 and report["profile_observations"] == 1350
    assert report["remaining"] == 0 and "stopped" not in report
    assert data["running_kind"] == "profile_all"


def test_read_all_stops_when_it_stops_making_progress(client, monkeypatch):
    queue = Queue(500, per_batch=0)          # reads 200 but the count never falls
    _install(monkeypatch, queue)
    client.post("/api/profile/run?all=1")
    report = _wait(client)["last_report"]
    assert report["stopped"] == "no progress" and len(queue.batches) == 1


def test_read_all_retries_a_failed_batch_then_gives_up_after_three(client, monkeypatch):
    queue = Queue(300, fail_first=1)
    _install(monkeypatch, queue)
    client.post("/api/profile/run?all=1")
    report = _wait(client)["last_report"]
    assert report["profiled_companies"] == 300 and "stopped" not in report
    assert report["errors"] == ["boom"]

    queue = Queue(300, fail_first=99)
    _install(monkeypatch, queue)
    client.post("/api/profile/run?all=1")
    report = _wait(client)["last_report"]
    assert report["stopped"] == "failed 3 times in a row" and report["profiled_companies"] == 0


def test_read_all_honours_the_stop_button(client, monkeypatch):
    queue = Queue(1000)
    _install(monkeypatch, queue)
    original = queue.stage

    async def stage_then_stop(*a, **k):
        result = await original(*a, **k)
        # What the Stop button writes, pressed after batch 1.
        await dash._state().set_setting("discovery_paused", "stopped from dashboard")
        return result
    monkeypatch.setattr(pipeline, "run_profile_stage", stage_then_stop)
    client.post("/api/profile/run?all=1")
    report = _wait(client)["last_report"]
    assert queue.batches == [200] and report["stopped"] == "stopped from dashboard"
