import json

from app.main import DEMO_BOT_ID
from tests.conftest import ADMIN, new_bot, parse_sse, upload

PRICES = ("prices.md", "# Prices\n\nTeeth whitening costs PKR 25,000 and takes one hour.")
HOURS = ("hours.txt", "We are open Monday to Saturday, 10am to 8pm. Closed on Sunday.")


def ask(client, bot_id, message, history=None, **kwargs):
    res = client.post(f"/api/bots/{bot_id}/chat",
                      json={"message": message, "history": history or []}, **kwargs)
    return res


# ---------- admin access ----------

def test_admin_needs_the_key(client):
    assert client.get("/api/admin/bots").status_code == 401
    assert client.get("/api/admin/bots", headers={"X-Admin-Key": "wrong"}).status_code == 401
    assert client.get("/api/admin/bots", headers=ADMIN).status_code == 200


def test_admin_is_off_without_a_configured_key(make_client):
    client = make_client(admin_api_key="")
    assert client.get("/api/admin/bots", headers=ADMIN).status_code == 503


# ---------- bots ----------

def test_create_update_list_delete_bot(client):
    bot = new_bot(client, color="#16a34a")
    assert bot["id"].startswith("bot_") and bot["documents"] == 0

    res = client.put(f"/api/admin/bots/{bot['id']}", headers=ADMIN,
                     json={"name": "Renamed", "color": "#000000"})
    assert res.json()["name"] == "Renamed"

    assert [b["name"] for b in client.get("/api/admin/bots", headers=ADMIN).json()] == ["Renamed"]
    assert client.delete(f"/api/admin/bots/{bot['id']}", headers=ADMIN).status_code == 204
    assert client.get("/api/admin/bots", headers=ADMIN).json() == []


def test_invalid_color_is_rejected(client):
    res = client.post("/api/admin/bots", json={"name": "X", "color": "red"}, headers=ADMIN)
    assert res.status_code == 422


def test_public_config_hides_private_fields(client):
    bot = new_bot(client, welcome_message="Hello!")
    body = client.get(f"/api/bots/{bot['id']}/public").json()
    assert body == {"name": "Test Clinic", "welcome_message": "Hello!", "color": "#2563eb"}


def test_unknown_bot_is_404(client):
    assert client.get("/api/bots/bot_nope/public").status_code == 404
    assert ask(client, "bot_nope", "hi").status_code == 404


# ---------- documents ----------

def test_upload_list_and_delete_documents(client, answerer):
    bot = new_bot(client)
    res = upload(client, bot["id"], PRICES, HOURS, ("cat.jpg", "binary"))
    assert res.status_code == 200
    body = res.json()
    assert [d["filename"] for d in body["added"]] == ["prices.md", "hours.txt"]
    assert len(body["errors"]) == 1 and "cat.jpg" in body["errors"][0]

    docs = client.get(f"/api/admin/bots/{bot['id']}/documents", headers=ADMIN).json()
    assert len(docs) == 2 and all(d["chunks"] >= 1 for d in docs)
    assert client.get("/api/admin/bots", headers=ADMIN).json()[0]["documents"] == 2

    prices_id = docs[0]["id"]
    assert client.delete(f"/api/admin/bots/{bot['id']}/documents/{prices_id}",
                         headers=ADMIN).status_code == 204
    # The deleted document is no longer searchable.
    events = parse_sse(ask(client, bot["id"], "How much is teeth whitening?").text)
    assert all(s["filename"] != "prices.md" for s in events[0][1])


def test_upload_with_only_bad_files_fails(client):
    bot = new_bot(client)
    res = upload(client, bot["id"], ("empty.txt", "   "))
    assert res.status_code == 422
    assert "no text" in res.json()["detail"]["errors"][0]


def test_upload_size_limit(make_client):
    client = make_client(max_upload_mb=1)
    bot = new_bot(client)
    res = upload(client, bot["id"], ("big.txt", "a" * (1024 * 1024 + 5)))
    assert res.status_code == 422
    assert "larger than 1 MB" in res.json()["detail"]["errors"][0]


def test_cannot_delete_another_bots_document(client):
    a, b = new_bot(client, name="A"), new_bot(client, name="B")
    doc = upload(client, a["id"], PRICES).json()["added"][0]
    res = client.delete(f"/api/admin/bots/{b['id']}/documents/{doc['id']}", headers=ADMIN)
    assert res.status_code == 404


# ---------- chat ----------

def test_chat_streams_sources_then_answer(client, answerer):
    bot = new_bot(client)
    upload(client, bot["id"], PRICES, HOURS)

    res = ask(client, bot["id"], "How much does teeth whitening cost?")
    assert res.status_code == 200
    assert res.headers["content-type"].startswith("text/event-stream")
    events = parse_sse(res.text)
    names = [e for e, _ in events]
    assert names == ["sources", "delta", "delta", "done"]
    assert events[0][1][0]["filename"] == "prices.md"
    assert "".join(d for e, d in events if e == "delta") == "Whitening costs PKR 25,000 [1]"

    call = answerer.calls[0]
    assert call["bot_name"] == "Test Clinic"
    assert call["fallback_contact"] == "Call 0300 1234567"
    assert call["hits"][0].filename == "prices.md"


def test_bots_only_see_their_own_documents(client, answerer):
    a, b = new_bot(client, name="A"), new_bot(client, name="B")
    upload(client, a["id"], PRICES)
    upload(client, b["id"], HOURS)
    ask(client, b["id"], "How much does teeth whitening cost?")
    for call in answerer.calls:
        assert all(h.filename == "hours.txt" for h in call["hits"])


def test_no_matching_document_means_no_ai_call(client, answerer):
    bot = new_bot(client)
    upload(client, bot["id"], PRICES)
    events = parse_sse(ask(client, bot["id"], "Do you sell car insurance?").text)
    assert events[0] == ("sources", [])
    assert "Call 0300 1234567" in events[1][1]
    assert answerer.calls == []

    questions = client.get(f"/api/admin/bots/{bot['id']}/questions?unanswered_only=true",
                           headers=ADMIN).json()
    assert [q["question"] for q in questions] == ["Do you sell car insurance?"]


def test_questions_are_logged(client):
    bot = new_bot(client)
    upload(client, bot["id"], PRICES)
    ask(client, bot["id"], "teeth whitening price?")
    ask(client, bot["id"], "parking?")
    qs = client.get(f"/api/admin/bots/{bot['id']}/questions", headers=ADMIN).json()
    assert [(q["question"], q["answered"]) for q in qs] == [
        ("parking?", False), ("teeth whitening price?", True)]


def test_history_is_trimmed_and_passed_on(client, answerer):
    bot = new_bot(client)
    upload(client, bot["id"], PRICES)
    history = [{"role": "user" if i % 2 == 0 else "assistant", "content": f"turn {i}"}
               for i in range(10)]
    ask(client, bot["id"], "whitening price?", history)
    assert [t["content"] for t in answerer.calls[0]["history"]] == [f"turn {i}" for i in range(4, 10)]


def test_blank_and_invalid_messages_are_rejected(client):
    bot = new_bot(client)
    assert ask(client, bot["id"], "   ").status_code == 422
    res = client.post(f"/api/bots/{bot['id']}/chat",
                      json={"message": "hi", "history": [{"role": "system", "content": "x"}]})
    assert res.status_code == 422


def test_allowed_origins_are_enforced(client):
    bot = new_bot(client, allowed_origins="https://clinic.example, https://www.clinic.example/")
    upload(client, bot["id"], PRICES)
    ok = {"Origin": "https://www.clinic.example"}
    bad = {"Origin": "https://evil.example"}
    assert client.get(f"/api/bots/{bot['id']}/public", headers=ok).status_code == 200
    assert client.get(f"/api/bots/{bot['id']}/public", headers=bad).status_code == 403
    assert ask(client, bot["id"], "whitening?", headers=bad).status_code == 403
    assert ask(client, bot["id"], "whitening?", headers=ok).status_code == 200


def test_rate_limit(make_client):
    client = make_client(chat_rate_limit_per_minute=2)
    bot = new_bot(client)
    assert ask(client, bot["id"], "a").status_code == 200
    assert ask(client, bot["id"], "b").status_code == 200
    assert ask(client, bot["id"], "c").status_code == 429


def test_rate_limit_is_per_visitor_behind_a_trusted_proxy(make_client):
    # TestClient connects as "testclient", standing in for the proxy's address.
    client = make_client(chat_rate_limit_per_minute=1, trusted_proxies="testclient")
    bot = new_bot(client)
    first = {"X-Forwarded-For": "203.0.113.1"}
    second = {"X-Forwarded-For": "203.0.113.2"}
    assert ask(client, bot["id"], "a", headers=first).status_code == 200
    assert ask(client, bot["id"], "b", headers=first).status_code == 429
    assert ask(client, bot["id"], "c", headers=second).status_code == 200


def test_forwarded_address_is_ignored_from_untrusted_senders(make_client):
    client = make_client(chat_rate_limit_per_minute=1)
    bot = new_bot(client)
    assert ask(client, bot["id"], "a", headers={"X-Forwarded-For": "203.0.113.1"}).status_code == 200
    # A faked address must not buy a fresh limit.
    assert ask(client, bot["id"], "b", headers={"X-Forwarded-For": "203.0.113.9"}).status_code == 429


def test_oversized_requests_are_refused(client):
    bot = new_bot(client)
    url = f"/api/bots/{bot['id']}/chat"
    turn = {"role": "user", "content": "x" * 3000}
    big = json.dumps({"message": "hi", "history": [turn] * 100})  # about 300 KB
    assert client.post(url, content=big, headers={"Content-Type": "application/json"}).status_code == 413

    def chunked():  # no Content-Length header, so the limit is counted while reading
        yield big.encode()

    res = client.post(url, content=chunked(), headers={"Content-Type": "application/json"})
    assert res.status_code == 413


def test_history_has_a_maximum_length(client):
    bot = new_bot(client)
    history = [{"role": "user", "content": "x"}] * 21
    assert ask(client, bot["id"], "hi", history).status_code == 422


def test_long_earlier_answers_are_shortened_not_rejected(client, answerer):
    bot = new_bot(client)
    upload(client, bot["id"], PRICES)
    history = [{"role": "user", "content": "hi"}, {"role": "assistant", "content": "y" * 9000}]
    assert ask(client, bot["id"], "whitening price?", history).status_code == 200
    assert len(answerer.calls[0]["history"][1]["content"]) == 4000


def test_uploads_get_the_larger_limit(client):
    bot = new_bot(client)
    # Over the 256 KB chat limit, under the upload limit.
    res = upload(client, bot["id"], ("big.txt", "Whitening costs PKR 25,000.\n" * 20000))
    assert res.status_code == 200, res.text


def test_answer_errors_become_an_error_event(tmp_path):
    from fastapi.testclient import TestClient

    from app.embeddings import HashEmbedder
    from app.llm import AnswerError
    from app.main import create_app
    from tests.conftest import make_settings

    class Broken:
        async def stream(self, **kwargs):
            raise AnswerError("The assistant isn't set up yet.")
            yield  # makes this an async generator

    client = TestClient(create_app(make_settings(tmp_path), embedder=HashEmbedder(), answerer=Broken()))
    bot = new_bot(client)
    upload(client, bot["id"], PRICES)
    events = parse_sse(ask(client, bot["id"], "whitening price?").text)
    assert events[-1] == ("error", "The assistant isn't set up yet.")


# ---------- pages and demo ----------

def test_pages_are_served(client):
    assert "Sunrise Dental" in client.get("/demo").text
    assert "DocuChat admin" in client.get("/admin").text
    js = client.get("/widget.js")
    assert js.headers["content-type"].startswith("application/javascript")
    assert client.get("/health").json() == {"status": "ok"}


def test_demo_bot_is_created_once(make_client):
    client = make_client(seed_demo=True, min_score=0.05)
    docs = client.get(f"/api/admin/bots/{DEMO_BOT_ID}/documents", headers=ADMIN).json()
    assert len(docs) == 3
    events = parse_sse(ask(client, DEMO_BOT_ID, "What are your opening hours on Sunday?").text)
    assert events[0][1][0]["filename"] == "clinic-information.md"
    # Starting again doesn't duplicate anything.
    client = make_client(seed_demo=True)
    assert len(client.get(f"/api/admin/bots/{DEMO_BOT_ID}/documents", headers=ADMIN).json()) == 3
