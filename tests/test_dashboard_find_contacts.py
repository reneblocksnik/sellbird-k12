"""People page: "Find contacts" runs the Scout's contact step on its own."""

import asyncio
import tempfile
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import sellbird.agents.scout as scout_mod
import sellbird.dashboard as dash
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


class Backlog:
    def __init__(self, pending, per_batch=None):
        self.pending, self.per_batch, self.batches = pending, per_batch, []

    async def count(self, _self=None, stale_days=14, profiled_only=False):
        assert profiled_only is True        # only companies whose site was read
        return self.pending

    async def find_contacts(self, limit=50):
        n = min(limit, self.pending)
        self.batches.append(n)
        self.pending -= n if self.per_batch is None else self.per_batch
        return n * 2


def _install(monkeypatch, backlog):
    async def fake_brain():
        state = dash._state()
        await state.init_db()
        return None, state, None

    monkeypatch.setattr(dash, "_offer_brain", fake_brain)
    monkeypatch.setattr(StateManager, "count_companies_needing_prospects", backlog.count)
    monkeypatch.setattr(scout_mod.Scout, "__init__", lambda self, *a, **k: None)
    monkeypatch.setattr(scout_mod.Scout, "find_contacts", backlog.find_contacts)
    real_sleep = asyncio.sleep

    async def quick(_s, *a, **k):
        await real_sleep(0)
    monkeypatch.setattr(dash.asyncio, "sleep", quick)


def _wait(client):
    deadline = time.time() + 10
    while time.time() < deadline:
        data = client.get("/api/discover/providers").json()
        if not data["running"]:
            return data
        time.sleep(0.05)
    raise AssertionError("run did not finish")


def test_one_click_does_one_batch(client, monkeypatch):
    backlog = Backlog(120)
    _install(monkeypatch, backlog)
    assert client.post("/api/prospecting/run").json() == {"success": True, "pending": 120}
    data = _wait(client)
    assert backlog.batches == [50]
    assert data["last_report"]["contacts_checked"] == 50 and data["last_report"]["new_people"] == 100
    assert data["contacts_pending"] == 70


def test_find_for_all_loops_until_none_are_left(client, monkeypatch):
    backlog = Backlog(120)
    _install(monkeypatch, backlog)
    client.post("/api/prospecting/run?all=1")
    report = _wait(client)["last_report"]
    assert backlog.batches == [50, 50, 20]
    assert report["contacts_checked"] == 120 and report["remaining"] == 0 and "stopped" not in report


def test_stops_without_progress(client, monkeypatch):
    backlog = Backlog(100, per_batch=0)
    _install(monkeypatch, backlog)
    client.post("/api/prospecting/run?all=1")
    assert _wait(client)["last_report"]["stopped"] == "no progress"


def test_nothing_to_do(client, monkeypatch):
    _install(monkeypatch, Backlog(0))
    assert client.post("/api/prospecting/run").json() == {"success": True, "pending": 0}


@pytest.mark.asyncio
async def test_only_read_companies_without_contacts_are_counted(tmp_path):
    state = StateManager(str(tmp_path / "s.db"))
    await state.init_db()
    async with state._connect() as db:
        for cid, dom, read in (("a", "a.org", True), ("b", "b.org", False), ("c", "c.org", True)):
            await db.execute("INSERT INTO companies (id, name, domain, profile_checked_at) VALUES (?,?,?,?)",
                             (cid, cid, dom, "2026-12-01 00:00:00" if read else None))
        await db.execute("UPDATE companies SET prospects_checked_at = CURRENT_TIMESTAMP WHERE id = 'c'")
        await db.commit()
    assert await state.count_companies_needing_prospects() == 2                    # a and b
    assert await state.count_companies_needing_prospects(profiled_only=True) == 1  # a only


def test_the_report_says_who_can_be_written_to_and_who_was_named_without_an_address(client, monkeypatch):
    backlog = Backlog(120)
    _install(monkeypatch, backlog)
    # What the Scout counted during each batch (it resets the tally per call).
    monkeypatch.setattr(scout_mod.Scout, "contact_stats",
                        {"companies": 50, "with_email": 9, "without_email": 4, "blocked": 20}, raising=False)
    client.post("/api/prospecting/run?all=1")
    report = _wait(client)["last_report"]
    assert backlog.batches == [50, 50, 20]
    assert report["found"] == {"companies": 150, "with_email": 27, "without_email": 12, "blocked": 60}
