"""Dashboard API tests against a made-up meeting in a temporary database (no real data)."""

from __future__ import annotations

from datetime import timedelta

import pytest

pytest.importorskip("starlette")
from starlette.testclient import TestClient

from bananas.dashboard.export import meeting_markdown
from bananas.dashboard.server import build_app
from bananas.store import Store, now

PORT = 8766
OK_HOST = {"host": f"127.0.0.1:{PORT}"}
POST_OK = {**OK_HOST, "origin": f"http://127.0.0.1:{PORT}", "x-bananas": "1"}


def seed(store: Store) -> int:
    mid = store.start_meeting("Test guild", "General", None)
    store.add_participant(mid, "1", "Asha")
    store.add_participant(mid, "2", "Ravi")
    t = now()
    store.add_utterance(mid, "1", "Asha", t, t + timedelta(seconds=4),
                        "We should talk to Neha about a retainer.", "We should talk to <PERSON_1> about a retainer.")
    store.add_utterance(mid, "2", "Ravi", t + timedelta(seconds=6), t + timedelta(seconds=9),
                        "Let's go with fifteen thousand a month.", "Let's go with fifteen thousand a month.")
    store.save_mapping(mid, {"<PERSON_1>": "Neha"})
    store.end_meeting(mid)
    minutes = {"title": "Retainer pricing", "tags": ["pricing"], "tldr": "Agreed a retainer for <PERSON_1>.",
               "decisions": [{"decision": "Offer a monthly retainer", "who": "Ravi",
                              "quote": "Let's go with fifteen thousand a month."}],
               "action_items": [{"owner": "Asha", "task": "Send <PERSON_1> the proposal", "due": "Friday"}],
               "open_questions": ["How many revisions?"], "new_facts_for_brief": [], "bananas_take": ["Watch scope."]}
    store.save_minutes(mid, minutes, "# Retainer pricing\n## TL;DR\nAgreed a retainer for Neha.")
    return mid


@pytest.fixture()
def client(tmp_path):
    store = Store(tmp_path)
    mid = seed(store)
    c = TestClient(build_app(store, PORT), base_url=f"http://127.0.0.1:{PORT}")
    c.mid = mid
    return c


def test_reads_restore_real_names(client):
    m = client.get(f"/api/meetings/{client.mid}", headers=OK_HOST).json()
    assert m["title"] == "Retainer pricing"
    assert m["tldr"] == "Agreed a retainer for Neha."
    assert m["action_items"][0]["task"] == "Send Neha the proposal"
    lines = client.get(f"/api/meetings/{client.mid}/transcript", headers=OK_HOST).json()
    assert [ln["speaker"] for ln in lines] == ["Asha", "Ravi"] and "Neha" in lines[0]["text"]
    assert client.get("/", headers=OK_HOST).status_code == 200
    r = client.get("/static/app.js", headers=OK_HOST)
    assert r.status_code == 200 and "javascript" in r.headers["content-type"]
    assert "content-security-policy" in r.headers


def test_search_finds_transcript_and_notes(client):
    res = client.get("/api/search", params={"q": "neha"}, headers=OK_HOST).json()
    kinds = {r["kind"] for r in res}
    assert kinds == {"line", "notes"}
    assert client.get("/api/search", params={"q": "neha zebra"}, headers=OK_HOST).json() == []
    assert client.get("/api/search", params={"q": "%"}, headers=OK_HOST).json() == []


def test_foreign_host_and_origin_are_refused(client):
    assert client.get("/api/meetings", headers={"host": "evil.example:8766"}).status_code == 403
    assert client.get("/api/meetings", headers={"host": f"127.0.0.1:{PORT + 1}"}).status_code == 403
    assert client.get("/api/meetings", headers={**OK_HOST, "origin": "http://evil.example"}).status_code == 403
    assert client.get("/api/meetings", headers={**OK_HOST, "sec-fetch-site": "cross-site"}).status_code == 403
    assert client.get("/api/meetings", headers={"host": f"localhost:{PORT}"}).status_code == 200


def test_changes_need_origin_header_and_json(client):
    item = client.get(f"/api/meetings/{client.mid}", headers=OK_HOST).json()["action_items"][0]["id"]
    url = f"/api/actions/{item}"
    assert client.post(url, json={"status": "done"}, headers=OK_HOST).status_code == 403            # no origin
    assert client.post(url, json={"status": "done"},
                       headers={**OK_HOST, "origin": f"http://127.0.0.1:{PORT}"}).status_code == 403  # no header
    assert client.post(url, content="status=done", headers={**POST_OK, "content-type":
                       "application/x-www-form-urlencoded"}).status_code == 403                    # form post
    assert client.post(url, json={"status": "done"}, headers=POST_OK).json() == {"ok": True}
    assert client.get("/api/actions?status=done", headers=OK_HOST).json()[0]["id"] == item
    assert client.post(url, json={"status": "weird"}, headers=POST_OK).status_code == 400
    # Controls need the running bot.
    assert client.post("/api/controls", json={"post_live_transcript": False}, headers=POST_OK).status_code == 409


def test_export_markdown(client):
    r = client.get(f"/api/meetings/{client.mid}/export.md?download=1&transcript=1", headers=OK_HOST)
    assert r.status_code == 200 and "attachment" in r.headers["content-disposition"]
    assert "## Decisions" in r.text and "**Asha:** We should talk to Neha" in r.text
    assert "- [ ] **Asha**: Send Neha the proposal (due Friday)" in r.text
    md = meeting_markdown({"title": "", "minutes_status": "pending"})
    assert "haven't been written" in md


def test_mindmap_scores_brief_and_meetings(tmp_path):
    from types import SimpleNamespace

    from bananas.kb import KnowledgeBase

    store = Store(tmp_path / "data")
    kb = KnowledgeBase(store)
    kb.ingest_meeting(seed(store))
    brief = tmp_path / "brain" / "context"
    brief.mkdir(parents=True)
    (brief / "company-brief.md").write_text(
        "# Company Brief\n_Onboarding status: done_\n\n## What we sell\n- **Pricing:** per reel\n- **Ideal client:**\n"
        "\n## Key risks\n_(top 5)_\n\n## Hiring pipeline\nTwo editors on trial\n", encoding="utf-8")
    c = TestClient(build_app(store, PORT, brain_dir=tmp_path / "brain", knowledge=SimpleNamespace(kb=kb)),
                   base_url=f"http://127.0.0.1:{PORT}")
    d = c.get("/api/mindmap", headers=OK_HOST).json()
    areas = {a["key"]: a for a in d["areas"]}
    assert d["brief_found"] and d["onboarding"] == "done"
    offer = areas["offer"]
    assert offer["brief"]["missing"] == ["Ideal client"] and offer["decisions"] == 1
    assert any(i["text"] == "Send Neha the proposal" for i in offer["items"] + areas["market"]["items"])
    assert areas["risks"]["score"] == 0 and areas["risks"]["level"] == "gap"
    assert "hiring-pipeline" in areas                       # a section the team added becomes a branch
    assert 0 < d["overall"] < 100


class FakeBot:
    def __init__(self, s):
        from types import SimpleNamespace
        self.s = SimpleNamespace(post_live_transcript=True)
        self.meeting = None


def test_controls_toggle_live_transcript(tmp_path):
    store = Store(tmp_path)
    bot = FakeBot(None)
    c = TestClient(build_app(store, PORT, bot), base_url=f"http://127.0.0.1:{PORT}")
    assert c.get("/api/status", headers=OK_HOST).json()["controls"] == {"post_live_transcript": True}
    r = c.post("/api/controls", json={"post_live_transcript": False}, headers=POST_OK)
    assert r.json() == {"post_live_transcript": False} and bot.s.post_live_transcript is False
    assert c.post("/api/live/end", json={}, headers=POST_OK).status_code == 409
