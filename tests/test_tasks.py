"""Tasks after a call, on made-up data in a temporary database (no real data, no Claude, no network)."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

from bananas.brain import OutOfTurns
from bananas.store import Store, now
from bananas.tasks import Tasks, deferred_task, is_bananas
from bananas.urlguard import refusal

pytest.importorskip("sqlite_vec")

from bananas.kb import KnowledgeBase  # noqa: E402


class FakeRedactor:
    """Swaps the one made-up client name for a placeholder, like the real redactor would."""
    def __init__(self):
        self.kept = []

    def keep(self, name):
        self.kept.append(name)

    def redact(self, text):
        return text.replace("Neha", "<PERSON_1>")

    def restore(self, text):
        return text.replace("<PERSON_1>", "Neha")

    final_check = staticmethod(lambda t: t)


class FakeOut:
    def __init__(self):
        self.posts = []

    async def post(self, channel_id, text):
        self.posts.append((channel_id, text))


def settings(tmp_path, **kw):
    base = dict(tasks_enabled=True, tasks_auto_run=True, task_model="sonnet", task_effort="medium",
                task_max_per_meeting=3, task_max_turns=20, task_max_minutes=10, task_max_usage=60,
                wake_words=["bananas", "banana"], brain_dir=tmp_path)
    base.update(kw)
    return SimpleNamespace(**base)


def seed(store: Store, owners=("Bananas", "Bananas", "Asha", "bananas", "Banana")) -> int:
    mid = store.start_meeting("Test guild", "General", "chan-1")
    store.add_participant(mid, "1", "Asha")
    store.add_participant(mid, "2", "Ravi")
    store.save_mapping(mid, {"<PERSON_1>": "Neha"})
    store.end_meeting(mid)
    tasks = ["Research ad rates for <PERSON_1>'s cafe", "Compare three AI video editors", "Send the proposal",
             "Find two case studies", "Check GST on retainers"]
    minutes = {"title": "Pricing call", "tags": ["pricing"], "tldr": "Talked retainers for <PERSON_1>.",
               "decisions": [{"decision": "Offer <PERSON_1> a retainer", "who": "Ravi", "quote": "yes"}],
               "action_items": [{"owner": o, "task": t, "due": "no date", "asked_by": "Ravi" if n == 0 else ""}
                                for n, (o, t) in enumerate(zip(owners, tasks))],
               "open_questions": [], "facts": [], "bananas_take": []}
    store.save_minutes(mid, minutes, "# Pricing call")
    return mid


@pytest.fixture()
def env(tmp_path):
    store = Store(tmp_path)
    kb = KnowledgeBase(store)

    async def relevant(q, **kw):
        return []

    async def for_agent(rows, redactor):
        return ""

    knowledge = SimpleNamespace(kb=kb, make_redactor=FakeRedactor, relevant=relevant, for_agent=for_agent)
    app = SimpleNamespace(s=settings(tmp_path), store=store, knowledge=knowledge, out=FakeOut(), meeting=None,
                          loop=None, claude_cmd=["claude"], mcp_config=None)
    tasks = Tasks(app)
    return SimpleNamespace(app=app, store=store, kb=kb, tasks=tasks, mid=seed(store))


def test_deferred_requests_are_spotted():
    assert deferred_task("after the call, research Shorts ad rates in India") == "research Shorts ad rates in India"
    assert deferred_task("can you look into GST on retainers later?") == "can you look into GST on retainers"
    assert deferred_task("Later, could you compare Descript and CapCut") == "compare Descript and CapCut"
    assert deferred_task("what do you think about retainers?") is None
    assert deferred_task("what's our plan for later?") is None
    assert deferred_task("should we talk about this later?") is None
    assert deferred_task("later") is None


def test_owner_names_for_bananas():
    assert is_bananas("Bananas") and is_bananas("banana") and is_bananas("Bananas (bot)")
    assert not is_bananas("Asha") and not is_bananas("no owner")


def test_url_guard_blocks_this_pc_and_local_network():
    for url in ("http://127.0.0.1:8766/api/meetings", "http://localhost:8765/mcp", "http://192.168.1.1/",
                "http://10.0.0.5/admin", "http://[::1]/", "file:///C:/Users/me/secret.txt", "http://nas.local/",
                "https://user:pass@example.com/"):
        assert refusal(url), url
    assert refusal("https://8.8.8.8/") is None


def test_minutes_make_tasks_with_a_cap(env):
    ids = env.tasks.from_minutes(env.mid)
    rows = {t["id"]: t for t in env.tasks.list()}
    assert len(ids) == 4                                                   # Asha's item stays with Asha
    assert [rows[i]["status"] for i in ids] == ["queued", "queued", "queued", "held"]
    first = rows[ids[0]]
    assert first["task"] == "Research ad rates for Neha's cafe"           # stored with real names, locally
    assert first["asked_by"] == "Ravi" and first["channel_id"] == "chan-1"
    assert env.tasks.from_minutes(env.mid) == []                           # running it twice adds nothing


def test_auto_run_off_holds_everything(env):
    env.app.s.tasks_auto_run = False
    ids = env.tasks.from_minutes(env.mid)
    assert {env.tasks.get(i)["status"] for i in ids} == {"held"}


def test_no_task_starts_during_a_call_or_over_the_usage_cap(env):
    assert env.tasks.wait_reason() is None
    env.app.meeting = SimpleNamespace(ended=False)
    assert "call" in env.tasks.wait_reason()[0]
    env.app.meeting = None
    env.store.add_usage(env.mid, "minutes", {}, 0.72)
    assert "72%" in env.tasks.wait_reason()[0]
    env.app.s.task_max_usage = 80
    assert env.tasks.wait_reason() is None


def test_task_session_is_locked_down(env):
    session = env.tasks.session_for(1)
    argv = session.argv()
    tools = argv[argv.index("--tools") + 1].split(",")
    assert set(tools) == {"Skill", "WebSearch", "WebFetch", "Agent"}
    assert "Bash" not in tools and "Write" not in tools and "Read" not in tools
    denied = argv[argv.index("--disallowedTools") + 1:argv.index("--settings")]
    assert {"Bash", "PowerShell", "Write", "Edit", "Read"} <= set(denied)
    assert argv[argv.index("--max-turns") + 1] == "20"
    hook = json.loads(argv[argv.index("--settings") + 1])["hooks"]["PreToolUse"][0]
    assert hook["matcher"] == "WebFetch" and "urlguard.py" in hook["hooks"][0]["command"]


class ReportingSession:
    """Pretends to be Claude Code: checks what it was sent, then calls save_task_report."""
    sent: list = []
    mode = "report"

    def __init__(self, tasks, task_id):
        self.tasks, self.task_id = tasks, task_id
        self.tool_uses, self.resets_at, self.last_utilization = [], None, 0.2
        self.last_result = SimpleNamespace(usage={"input_tokens": 1000, "output_tokens": 300}, utilization=0.2)

    async def stream(self, message):
        ReportingSession.sent.append(message)
        if ReportingSession.mode == "partial":
            self.tool_uses.append({"name": "WebFetch", "input": {"url": "https://example.com/rates"}})
            yield "So far: <PERSON_1>'s cafe rates look like"
            raise OutOfTurns("out of turns")
        self.tasks.on_report(self.task_id, {
            "status": "done", "summary": "Rates for <PERSON_1>'s cafe are about 40 rupees per 1,000 views.",
            "report": "## Answer\n- About 40 rupees per 1,000 views", "reason": "",
            "sources": [{"title": "Rates 2026", "url": "https://example.com/rates"},
                        {"title": "Bad", "url": "javascript:alert(1)"}],
            "facts": [{"fact": "Shorts pay about 40 rupees per 1,000 views in India", "area": "market"},
                      {"fact": "", "area": ""}]})
        yield "done"

    async def close(self):
        pass


def _run(env, task_id, mode="report"):
    ReportingSession.sent, ReportingSession.mode = [], mode
    env.tasks.session_for = lambda tid: ReportingSession(env.tasks, tid)

    async def go():
        env.app.loop = asyncio.get_running_loop()
        status = await env.tasks.run(task_id)
        await asyncio.sleep(0.05)   # let the Discord post land
        return status

    return asyncio.run(go())


def test_a_task_runs_redacted_and_saves_its_report(env):
    tid = env.tasks.from_minutes(env.mid)[0]
    assert _run(env, tid) == "done"
    msg = ReportingSession.sent[0]
    assert f"[TASK {tid}]" in msg and "do-task" in msg
    assert "<PERSON_1>" in msg and "Neha" not in msg                    # Claude never sees the real name
    assert "save_task_report" in msg and f"task_id={tid}" in msg
    t = env.tasks.get(tid)
    assert t["summary"].startswith("Rates for Neha's cafe")               # names put back locally
    assert t["sources"] == [{"title": "Rates 2026", "url": "https://example.com/rates"}]
    assert t["input_tokens"] == 1000 and t["output_tokens"] == 300
    action = env.store._query("SELECT status FROM action_items WHERE id = ?", (t["action_item_id"],))[0]
    assert action["status"] == "done"
    src = env.kb.source(t["source_id"])                                   # facts wait for review
    assert src["kind"] == "task" and src["status"] == "review" and len(src["proposed"]) == 1
    assert env.kb.items(source_id=t["source_id"])["total"] == 0
    chan, text = env.app.out.posts[-1]
    assert chan == "chan-1" and "Bananas finished a task" in text and "Neha" in text


def test_kept_facts_go_in_as_task_facts_only(env):
    tid = env.tasks.from_minutes(env.mid)[0]
    _run(env, tid)
    sid = env.tasks.get(tid)["source_id"]
    assert env.kb.accept_source(sid, env.kb.source(sid)["proposed"]) == 1
    items = env.kb.items(source_id=sid)["items"]
    assert [(i["kind"], i["origin"]) for i in items] == [("fact", "task")]  # no report excerpts


def test_out_of_steps_keeps_what_it_had(env):
    tid = env.tasks.from_minutes(env.mid)[0]
    assert _run(env, tid, mode="partial") == "partial"
    t = env.tasks.get(tid)
    assert "20-step limit" in t["note"] and "Neha's cafe" in t["report"]
    assert t["sources"][0]["url"] == "https://example.com/rates"
    assert "partway" in env.app.out.posts[-1][1]


def test_report_for_another_task_is_refused(env):
    tid = env.tasks.from_minutes(env.mid)[0]
    with pytest.raises(ValueError):
        env.tasks.on_report(tid, {"status": "done"})


def test_cancel_run_again_and_delete(env):
    ids = env.tasks.from_minutes(env.mid)
    held = ids[-1]

    async def go():
        assert env.tasks.cancel(ids[0])
        assert env.tasks.get(ids[0])["status"] == "cancelled"
        assert env.tasks.run_now(held) and env.tasks.get(held)["status"] == "queued"
        assert env.tasks.delete(ids[1]) and env.tasks.get(ids[1]) is None

    asyncio.run(go())


def test_dashboard_lists_tasks_without_the_bot(env):
    pytest.importorskip("starlette")
    from starlette.testclient import TestClient

    from bananas.dashboard.server import build_app

    env.tasks.from_minutes(env.mid)
    c = TestClient(build_app(env.store, 8766), base_url="http://127.0.0.1:8766")
    d = c.get("/api/tasks", headers={"host": "127.0.0.1:8766"}).json()
    assert len(d["tasks"]) == 4 and d["limits"] is None and "isn't running" in d["waiting"]
    r = c.post("/api/tasks", json={"task": "Compare two editors"},
               headers={"host": "127.0.0.1:8766", "origin": "http://127.0.0.1:8766", "x-bananas": "1"})
    assert r.status_code == 409                                         # tasks need the bot running


def test_earlier_meetings_become_tasks_that_wait_for_run(env):
    done = env.store._query("SELECT id FROM action_items WHERE meeting_id = ? ORDER BY id", (env.mid,))[3]["id"]
    env.store._exec("UPDATE action_items SET status = 'done' WHERE id = ?", (done,))
    ids = env.tasks.backfill()
    rows = [env.tasks.get(i) for i in ids]
    assert len(ids) == 3                                                   # the done item is skipped
    assert {r["status"] for r in rows} == {"held"}                         # nothing old starts on its own
    assert "before Bananas did tasks" in rows[0]["note"]
    env.tasks.delete(ids[0])
    assert env.tasks.backfill() == []                                      # only once: deleted stays deleted
    assert env.tasks.run_now(ids[1]) and env.tasks.get(ids[1])["status"] == "queued"


def test_new_minutes_are_not_backfilled_again(env):
    assert len(env.tasks.from_minutes(env.mid)) == 4
    assert env.tasks.backfill() == []


def test_action_items_show_bananas_task_status(env):
    pytest.importorskip("starlette")
    from starlette.testclient import TestClient

    from bananas.dashboard.server import build_app

    tid = env.tasks.from_minutes(env.mid)[0]
    c = TestClient(build_app(env.store, 8766), base_url="http://127.0.0.1:8766")
    rows = c.get("/api/actions?status=all", headers={"host": "127.0.0.1:8766"}).json()
    mine = [r for r in rows if r["bananas_task"]]
    assert len(mine) == 4 and {"id": tid, "status": "queued"} in [r["bananas_task"] for r in mine]
    assert next(r for r in rows if r["owner"] == "Asha")["bananas_task"] is None
