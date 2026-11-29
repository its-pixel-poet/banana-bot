"""Knowledge base tests on made-up data in a temporary database (no real data, no Ollama, no Claude)."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import io
import re
import zipfile
from datetime import timedelta
from types import SimpleNamespace

import pytest

from bananas.kb import KnowledgeBase, chunk_document, chunk_lines, clean_line
from bananas.store import Store, now

pytest.importorskip("sqlite_vec")


class FakeEmbedder:
    """Bag of words hashed into 64 numbers: similar words, similar vectors. Good enough for tests."""
    model = "fake-embed"

    def embed(self, texts):
        out = []
        for t in texts:
            v = [0.0] * 64
            for w in re.findall(r"\w+", t.lower()):
                if len(w) > 2:
                    v[int(hashlib.md5(w.encode()).hexdigest(), 16) % 64] += 1.0
            v[0] += 0.01
            out.append(v)
        return out

    def embed_query(self, text):
        return self.embed([text])[0]


class FakeRedactor:
    """Swaps the one made-up client name for a placeholder, like the real redactor would."""
    def redact(self, text):
        return text.replace("Neha", "<PERSON_1>")

    def restore(self, text):
        return text.replace("<PERSON_1>", "Neha")

    final_check = staticmethod(lambda t: t)


def settings(tmp_path):
    return SimpleNamespace(knowledge_top_k=8, doc_extract_chars=40000, minutes_model="opus", minutes_effort="medium",
                           live_model="sonnet", brain_dir=tmp_path, claude_command="", long_meeting_minutes=45,
                           ollama_url="http://127.0.0.1:11434", embed_model="fake")


def seed(store: Store) -> int:
    mid = store.start_meeting("Test guild", "General", None)
    store.add_participant(mid, "1", "Asha")
    store.add_participant(mid, "2", "Ravi")
    t = now()
    lines = [("Asha", "Um, we should we should talk to Neha about a retainer for the cafe.",
              "Um, we should we should talk to <PERSON_1> about a retainer for the cafe."),
             ("Ravi", "Let's go with fifteen thousand a month, twelve reels.", None),
             ("Asha", "Also the synergy flywheel thing, blockchain reels.", None),
             ("Ravi", "ok", None)]
    for n, (who, raw, red) in enumerate(lines):
        store.add_utterance(mid, who, who, t + timedelta(seconds=n * 5), t + timedelta(seconds=n * 5 + 3),
                            raw, red or raw)
    store.save_mapping(mid, {"<PERSON_1>": "Neha"})
    store.end_meeting(mid)
    minutes = {"title": "Retainer pricing", "tags": ["pricing"], "tldr": "Agreed a retainer for <PERSON_1>.",
               "decisions": [{"decision": "Offer <PERSON_1> a monthly retainer", "who": "Ravi",
                              "quote": "Let's go with fifteen thousand a month."}],
               "action_items": [{"owner": "Asha", "task": "Send <PERSON_1> the proposal", "due": "Friday"}],
               "open_questions": ["How many revisions?"],
               "facts": [{"fact": "The retainer price is 15,000 rupees a month for 12 reels", "area": "offer"},
                         {"fact": "We want a synergy flywheel for blockchain reels", "area": ""}],
               "bananas_take": ["Watch scope."]}
    store.save_minutes(mid, minutes, "# Retainer pricing")
    return mid


@pytest.fixture()
def kb(tmp_path):
    store = Store(tmp_path)
    kb = KnowledgeBase(store)
    kb.mid = seed(store)
    kb.ingest_meeting(kb.mid)
    kb.embed_pending(FakeEmbedder())
    return kb


def test_ingest_makes_items_with_real_names(kb):
    items = kb.items(limit=100)["items"]
    kinds = {i["kind"] for i in items}
    assert {"decision", "action", "question", "summary", "fact", "chunk"} <= kinds
    assert any(i["text"] == "Offer Neha a monthly retainer" for i in items)
    fact = next(i for i in items if i["text"].startswith("The retainer price"))
    assert fact["area"] == "offer" and fact["meeting_title"] == "Retainer pricing"
    chunk = next(i for i in items if i["kind"] == "chunk")
    assert "Um" not in chunk["text"] and "should we should" not in chunk["text"] and "Ravi: ok" not in chunk["text"]
    assert kb.stats()["pending"] == 0
    assert kb.ingest_meeting(kb.mid) == 0                       # running it twice adds nothing


def test_hybrid_search_finds_by_keyword_and_meaning(kb):
    e = FakeEmbedder()
    rows = kb.search("what price did we agree for the retainer", qvec=e.embed_query("retainer price"))
    assert rows and any("retainer" in r["text"].lower() for r in rows[:3])
    assert rows[0]["kind"] != "chunk" or len(rows) == 1         # curated items rank ahead of excerpts
    assert kb.search("retainer", exclude_meeting=kb.mid, kinds=("chunk",)) == []


def test_delete_is_final_and_survives_reingest(kb):
    target = next(i for i in kb.items(limit=100)["items"] if "flywheel" in i["text"] and i["kind"] == "fact")
    assert kb.delete([target["id"]]) == 1
    assert kb.get(target["id"]) is None
    assert not any("flywheel" in r["text"] and r["kind"] == "fact" for r in kb.search("synergy flywheel"))
    kb.set_meta(f"ingested:{kb.mid}", "")
    kb.ingest_meeting(kb.mid)                                    # re-processing the meeting...
    assert not any(i["kind"] == "fact" and "flywheel" in i["text"] for i in kb.items(limit=100)["items"])
    vec_rows = kb.db.execute("SELECT COUNT(*) FROM kb_vec WHERE rowid = ?", (target["id"],)).fetchone()[0]
    assert vec_rows == 0                                         # its vector went with it


def test_deleting_a_decision_removes_it_from_the_meeting_notes(kb):
    d = next(i for i in kb.items(kind="decision")["items"])
    kb.delete([d["id"]])
    assert kb.store._query("SELECT * FROM decisions WHERE meeting_id = ?", (kb.mid,)) == []


def test_edit_updates_text_area_vector_and_meeting_row(kb):
    a = next(i for i in kb.items(kind="action")["items"])
    assert kb.update(a["id"], "Send Neha the revised proposal", "market")
    item = kb.get(a["id"])
    assert item["text"] == "Send Neha the revised proposal" and item["area"] == "market" and item["embedded"] == 0
    row = kb.store._query("SELECT task FROM action_items WHERE id = ?", (item["ref_id"],))[0]
    assert row["task"] == "Send <PERSON_1> the revised proposal"   # the meeting table stays redacted
    kb.embed_pending(FakeEmbedder())
    assert kb.get(a["id"])["embedded"] == 1
    assert kb.add("action", "Send Neha the proposal", origin="meeting", meeting_id=kb.mid) is None  # old words stay gone


def test_forget_list_finds_blocks_and_filters(kb):
    out = kb.add_forget("blockchain")
    assert {m["kind"] for m in out["matches"]} >= {"fact", "chunk"}
    kb.delete([m["id"] for m in out["matches"]])
    assert kb.matching("blockchain") == []
    assert kb.add("fact", "Blockchain reels are the future", origin="document") is None
    assert kb.add("fact", "Blockchain reels are the future", origin="you", force=True)   # you typed it: kept
    minutes = kb.filter_minutes({"tldr": "We priced reels. Then blockchain talk.", "decisions": [],
                                 "action_items": [{"task": "Research blockchain"}, {"task": "Call the cafe"}],
                                 "open_questions": [], "facts": [{"fact": "blockchain is cool"}], "bananas_take": []})
    assert minutes["tldr"] == "We priced reels." and [a["task"] for a in minutes["action_items"]] == ["Call the cafe"]
    assert minutes["facts"] == []
    assert kb.scrub_text("Keep this.\nBlockchain line.\nAnd this one. Not blockchain.") == "Keep this.\nAnd this one."


def test_changing_the_embedding_model_reembeds_everything(kb):
    class Other(FakeEmbedder):
        model = "other"

        def embed(self, texts):
            return [v + [0.5] * 8 for v in super().embed(texts)]

    n = kb.stats()["total"]
    assert kb.embed_pending(Other()) == n
    assert kb.meta("embed_model") == "other:72"


def test_format_for_agent_redacts(kb):
    rows = kb.search("retainer Neha")
    text = KnowledgeBase.format_for_agent(rows, FakeRedactor().redact)
    assert "Neha" not in text and "<PERSON_1>" in text


def test_chunkers():
    lines = [{"speaker": "A", "text": "uh hello there team team", "at": "t1"},
             {"speaker": "A", "text": "the price is 5", "at": "t2"},
             {"speaker": "B", "text": "yeah", "at": "t3"}]
    chunks = chunk_lines(lines)
    assert chunks == [{"text": "A: hello there team the price is 5", "at": "t1", "who": "A"}]
    assert clean_line("I mean, the the plan, you know") == "the plan"
    doc = "\n\n".join(f"Paragraph {i} " + "word " * 100 for i in range(6))
    parts = chunk_document(doc)
    assert len(parts) >= 3 and all(len(p.split()) <= 340 for p in parts)


# ---------------------------------------------------------------- documents
def test_text_from_files():
    from bananas.sources import SourceError, html_to_text, text_from_file

    assert text_from_file("notes.md", "# Hi\nPrice is ₹500".encode()) == "# Hi\nPrice is ₹500"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("word/document.xml", '<w:document><w:body><w:p><w:r><w:t>Retainer: 15k</w:t></w:r></w:p>'
                                        '<w:p><w:r><w:t xml:space="preserve">Clients &amp; more</w:t></w:r></w:p>'
                                        '</w:body></w:document>')
    assert text_from_file("plan.docx", buf.getvalue()) == "Retainer: 15k\n\nClients & more"
    with pytest.raises(SourceError):
        text_from_file("old.doc", b"xx")
    title, text = html_to_text("<html><title>Pricing</title><script>x()</script><nav>menu</nav>"
                               "<p>Reels cost <b>500</b>.</p><p>Second</p></html>")
    assert title == "Pricing" and text == "Reels cost 500.\n\nSecond"


def test_links_to_this_pc_or_local_network_are_refused():
    from bananas.sources import SourceError, _check_public

    for url in ("http://127.0.0.1:8766/api/meetings", "http://localhost/", "http://192.168.1.1/", "http://10.0.0.5",
                "file:///etc/passwd", "ftp://example.com", "http://user:pw@example.com/", "http://[::1]/"):
        with pytest.raises(SourceError):
            _check_public(url)


def test_parse_facts_tolerates_fences():
    from bananas.sources import parse_facts

    reply = 'Here you go:\n```json\n[{"fact": "Price is 500", "area": "offer"}, {"fact": "x", "area": "bogus"}, 3]\n```'
    assert parse_facts(reply) == [{"fact": "Price is 500", "area": "offer"}, {"fact": "x", "area": ""}]
    assert parse_facts("no json") == []


# ---------------------------------------------------------------- dashboard API
PORT = 8766
OK = {"host": f"127.0.0.1:{PORT}"}
POST = {**OK, "origin": f"http://127.0.0.1:{PORT}", "x-bananas": "1"}


@pytest.fixture()
def client(tmp_path):
    pytest.importorskip("starlette")
    from starlette.testclient import TestClient

    from bananas.dashboard.server import build_app
    from bananas.knowledge import Knowledge

    store = Store(tmp_path)
    mid = seed(store)
    k = Knowledge(settings(tmp_path), store, FakeRedactor, embedder=FakeEmbedder(), claude_cmd=["claude"])
    k.kb.ingest_meeting(mid)
    k.kb.embed_pending(k.embedder)
    c = TestClient(build_app(store, PORT, knowledge=k), base_url=f"http://127.0.0.1:{PORT}")
    c.k, c.mid = k, mid
    return c


def test_api_list_edit_delete(client):
    d = client.get("/api/kb?kind=knowledge", headers=OK).json()
    assert d["total"] >= 5 and "offer" in d["areas"] and all(i["kind"] != "chunk" for i in d["items"])
    fact = next(i for i in d["items"] if i["kind"] == "fact")
    r = client.post(f"/api/kb/{fact['id']}", json={"text": "Retainer is 18,000 a month", "area": "money"}, headers=POST)
    assert r.status_code == 200 and r.json()["text"] == "Retainer is 18,000 a month"
    assert client.post(f"/api/kb/{fact['id']}", json={"area": "nope"}, headers=POST).status_code == 400
    assert client.post("/api/kb/delete", json={"ids": [fact["id"]]}, headers=POST).json() == {"deleted": 1}
    assert client.post("/api/kb/delete", json={"ids": "all"}, headers=POST).status_code == 400
    # changes need the dashboard's own origin and header
    assert client.post("/api/kb/delete", json={"ids": [1]}, headers=OK).status_code == 403


def test_api_add_fact_and_test_box(client):
    r = client.post("/api/kb", json={"text": "Our studio is in Pune", "area": "snapshot"}, headers=POST)
    assert r.status_code == 200 and r.json()["origin"] == "you"
    assert client.post("/api/kb", json={"text": "Our studio is in Pune"}, headers=POST).status_code == 409
    res = client.get("/api/kb/ask?q=where is the studio", headers=OK).json()
    assert res["items"][0]["text"] == "Our studio is in Pune"


def test_api_forget_flow(client):
    r = client.post("/api/kb/forget", json={"term": "flywheel"}, headers=POST).json()
    assert len(r["matches"]) >= 1
    client.post("/api/kb/delete", json={"ids": [m["id"] for m in r["matches"]]}, headers=POST)
    assert client.get("/api/kb/forget?term=flywheel", headers=OK).json() == {"matches": []}
    terms = client.get("/api/kb/forget", headers=OK).json()
    assert [t["term"] for t in terms] == ["flywheel"]
    assert client.post(f"/api/kb/forget/{terms[0]['id']}/delete", headers=POST, json={}).json() == {"ok": True}


def test_api_document_review_flow(client, monkeypatch):
    from bananas import knowledge as kmod

    async def fake_extract(session, text, title, redact, restore):
        assert "<PERSON_1>" in redact(text) and "Neha" not in redact(text)   # our redaction runs before Claude
        return [{"fact": restore("<PERSON_1> pays 20,000 a month"), "area": "money"},
                {"fact": "Flywheel jargon", "area": ""}], {}

    class FakeSession:
        last_utilization = None

        def __init__(self, **kw):
            pass

        async def close(self):
            pass

    monkeypatch.setattr(kmod, "extract_facts", fake_extract)
    monkeypatch.setattr("bananas.brain.ClaudeSession", FakeSession)
    client.c = client.k.kb.add_forget("jargon")
    body = "Client notes.\n\nNeha pays 20,000 a month for reels.\n\nShe wants weekly calls."
    data = base64.b64encode(body.encode()).decode()
    sid = client.post("/api/kb/sources", json={"kind": "file", "filename": "notes.txt", "data_b64": data},
                      headers=POST).json()["id"]
    for _ in range(50):
        src = next(s for s in client.get("/api/kb/sources", headers=OK).json() if s["id"] == sid)
        if src["status"] != "reading":
            break
        asyncio.run(asyncio.sleep(0.05))
    assert src["status"] == "review", src
    assert [f["fact"] for f in src["proposed"]] == ["Neha pays 20,000 a month"]     # forgotten term dropped
    r = client.post(f"/api/kb/sources/{sid}/accept", json={"facts": src["proposed"]}, headers=POST).json()
    assert r == {"added": 1}
    items = client.get(f"/api/kb?source={sid}&kind=all", headers=OK).json()["items"]
    assert {i["kind"] for i in items} == {"fact", "chunk"}
    assert client.post(f"/api/kb/sources/{sid}/delete", headers=POST, json={}).json()["deleted"] == len(items)
    assert client.get(f"/api/kb?source={sid}&kind=all", headers=OK).json()["total"] == 0


def test_api_rejects_local_links_and_bad_input(client):
    assert client.post("/api/kb/sources", json={"kind": "link", "url": "javascript:alert(1)"}, headers=POST).status_code == 400
    assert client.post("/api/kb/sources", json={"kind": "text", "text": "short"}, headers=POST).status_code == 400
    assert client.post("/api/kb/sources", json={"kind": "file", "data_b64": "@@@"}, headers=POST).status_code == 400


def test_mindmap_uses_the_knowledge_base(client):
    d = client.get("/api/mindmap", headers=OK).json()
    offer = next(a for a in d["areas"] if a["key"] == "offer")
    assert any(i["kind"] == "fact" and "retainer price" in i["text"].lower() for i in offer["items"])
    assert all("id" in i for a in d["areas"] for i in a["items"])


# ---------------------------------------------------------------- long calls
def test_long_call_tidy_and_segments():
    from bananas.longcall import keyword_matches, segments, tidy

    t0 = now()
    rows = []
    for n in range(130):   # a 65-minute call, a line every 30 seconds
        rows.append({"id": n + 1, "speaker": "A" if n % 3 else "B", "t_start": (t0 + timedelta(seconds=30 * n)).isoformat(),
                     "text_redacted": f"um point number {n} about pricing", "text_raw": f"point {n} about pricing"})
    turns = tidy(rows)
    assert all("um" not in t["text"].split() for t in turns)
    parts = segments(turns)
    assert len(parts) == 4                                          # 0-20, 20-40, 40-60, 60-65
    assert parts[1][0]["at"] < parts[0][-1]["at"] + timedelta(minutes=1)   # one minute of overlap
    assert [r["id"] for r in keyword_matches("what about point 42 pricing", rows, k=1)]


def test_embedder_talks_to_ollama_api():
    """Embedder sends Ollama's /api/embed format and only to this PC."""
    import json
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    from bananas.embed import EmbedConfig, EmbedError, Embedder

    seen = []

    class H(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            seen.append((self.path, body))
            if body["model"] == "missing":
                self.send_response(404)
                self.end_headers()
                self.wfile.write(b'{"error":"model \\"missing\\" not found"}')
                return
            out = json.dumps({"embeddings": [[1.0, float(len(t))] for t in body["input"]]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(out)

        def log_message(self, *a):
            pass

    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{srv.server_port}"
        e = Embedder(EmbedConfig(url=url, model="m"))
        vecs = e.embed([f"t{i}" for i in range(40)])
        assert len(vecs) == 40 and len(seen) == 2          # batches of 32
        assert seen[0][0] == "/api/embed" and seen[0][1]["truncate"] is True
        q = e.embed_query("price?")
        assert q[1] == len(e.cfg.query_prefix + "price?")
        ok, detail = e.check()
        assert ok and "2 dimensions" in detail
        with pytest.raises(EmbedError, match="ollama pull missing"):
            Embedder(EmbedConfig(url=url, model="missing")).embed(["x"])
    finally:
        srv.shutdown()
    with pytest.raises(EmbedError):
        Embedder(EmbedConfig(url="http://example.com:11434"))
    with pytest.raises(EmbedError, match="isn't running"):
        Embedder(EmbedConfig(url="http://127.0.0.1:9", timeout=2)).embed(["x"])
