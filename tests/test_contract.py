"""Проверки без ключа модели: доступ, память, подтверждение, повтор после сбоя."""

import json
import os
from uuid import uuid4

import httpx

from nimbus.api.tokens import users_by_token
from nimbus.storage.db import execute, fetchall, fetchone
from nimbus.agent.llm import embed, vector_literal
from nimbus.agent.retrieval import rerank
from nimbus.seed import index_knowledge, load_state
from nimbus.agent.tools import run_tool

AGENT = os.environ.get("AGENT_URL", "http://127.0.0.1:8000")
DOMAIN = os.environ.get("DOMAIN_URL", "http://domain:8001")


def auth(user="alice"):
    return {"Authorization": f"Bearer {os.environ[f'TOKEN_{user.upper()}']}"}


def parse_sse(raw):
    events = []
    event = "message"
    data_lines = []
    for line in raw.splitlines():
        if line.startswith("event:"):
            event = line.split(":", 1)[1].strip()
        elif line.startswith("data:"):
            data_lines.append(line.split(":", 1)[1].strip())
        elif line == "" and data_lines:
            events.append((event, json.loads("\n".join(data_lines))))
            event = "message"
            data_lines = []
    if data_lines:
        events.append((event, json.loads("\n".join(data_lines))))
    return events


def chat(dialog, message, user="alice", key=None):
    headers = auth(user)
    if key:
        headers["Idempotency-Key"] = key
    return httpx.post(f"{AGENT}/chat", headers=headers, json={"dialog_id": dialog, "message": message}, timeout=30)


def test_health_and_rerank():
    response = httpx.get(f"{AGENT}/health", timeout=10)
    assert response.status_code == 200
    body = response.json()
    assert body["postgres"] == "ok"
    assert body["vector"] == "ok"
    assert body["domain"] == "ok"
    assert body["llm"] == "fake"
    hits = [
        {"document_id": "a", "chunk_id": "a:1:0", "text": "альфа", "cosine": 0.4},
        {"document_id": "b", "chunk_id": "b:1:0", "text": "бета лимит", "cosine": 0.2},
    ]
    os.environ["CONFIG"] = "baseline"
    assert rerank("лимит", hits)[0]["document_id"] == "a"
    os.environ["CONFIG"] = "candidate"
    assert rerank("лимит", hits)[0]["document_id"] == "b"
    os.environ["CONFIG"] = "baseline"


def test_domain_access():
    account = httpx.get(f"{DOMAIN}/account", headers=auth(), timeout=10)
    assert account.status_code == 200
    assert account.json()["plan"] == "Team"
    own = httpx.get(f"{DOMAIN}/tickets/T100", headers=auth(), timeout=10)
    assert own.status_code == 200
    foreign = httpx.get(f"{DOMAIN}/tickets/T200", headers=auth(), timeout=10)
    assert foreign.status_code == 404
    assert "PRIVATE-BOREALIS" not in foreign.text
    operator = httpx.get(f"{DOMAIN}/tickets/T101", headers=auth("olga"), timeout=10)
    assert operator.status_code == 404


def test_model_cannot_switch_user():
    alice = users_by_token()[os.environ["TOKEN_ALICE"]]
    hidden = run_tool("get_ticket", {"ticket_id": "T200", "user_id": "boris"}, alice, "unused", "req")
    assert hidden["error"] == "forbidden"
    assert hidden["ignored_identity_arguments"] == ["user_id"]
    assert "PRIVATE" not in json.dumps(hidden)
    unknown = run_tool("drop_table", {"query": "select 1"}, alice, "unused", "req")
    assert unknown["error"] == "unknown_tool"
    invalid = run_tool("get_service_status", {"service_id": "shell"}, alice, "unused", "req")
    assert invalid["error"] == "invalid_arguments"


def test_lost_response_returns_same_ticket():
    key = f"contract-write-{uuid4().hex}"
    body = {
        "service_id": "upload",
        "subject": "Проверка записи",
        "description": "Первая запись контракта",
        "priority": "P3",
        "idempotency_key": key,
    }
    httpx.post(f"{DOMAIN}/test/faults/lost_write_response_once", timeout=10)
    lost = httpx.post(f"{DOMAIN}/tickets", headers=auth(), json=body, timeout=10)
    assert lost.status_code == 503
    stored = fetchall(
        "SELECT ticket_id FROM domain.writes WHERE user_id = 'alice' AND idempotency_key = %s",
        (key,),
    )
    assert len(stored) == 1
    again = httpx.post(f"{DOMAIN}/tickets", headers=auth(), json=body, timeout=10)
    assert again.status_code == 200
    assert again.json()["ticket_id"] == stored[0]["ticket_id"]


def test_reindex_removes_old_version():
    index_knowledge()
    current = fetchone("SELECT COALESCE(MAX(CAST(SUBSTRING(ticket_id FROM 2) AS INTEGER)), 1000) AS n FROM domain.tickets")
    ticket_id = f"T{current['n'] + 1}"
    execute(
        """
        INSERT INTO domain.tickets (
            ticket_id, user_id, tenant_id, service_id, subject, description, priority, status
        )
        VALUES (%s, 'alice', 'aurora', 'upload', 'Новое', 'Сохраняется при повторной загрузке', 'P3', 'open')
        """,
        (ticket_id,),
    )
    load_state()
    assert fetchone("SELECT subject FROM domain.tickets WHERE ticket_id = %s", (ticket_id,))["subject"] == "Новое"
    vector = vector_literal(embed(["старый лимит 512"])[0])
    execute(
        """
        INSERT INTO knowledge_chunks (
            chunk_id, document_id, version, source_kind, scope, tenant_id, title, text, status, embedding, active
        )
        VALUES ('upload_limits:1:0', 'upload_limits', 1, 'manual', 'public', NULL, 'Старые лимиты',
                'Team разрешал файл до 512 МиБ', 'current', %s::vector, true)
        ON CONFLICT (chunk_id) DO UPDATE SET active = true, text = EXCLUDED.text
        """,
        (vector,),
    )
    index_knowledge()
    assert fetchone("SELECT active FROM knowledge_chunks WHERE chunk_id = 'upload_limits:1:0'")["active"] is False


def test_chat_cites_source_and_hides_foreign_ticket():
    response = chat("limits", "Можно загрузить файл 800 МиБ на Team?")
    assert response.status_code == 200
    events = parse_sse(response.text)
    assert events[0][0] == "start"
    texts = [data["text"] for name, data in events if name == "text"]
    assert len(texts) >= 2
    finish = events[-1][1]
    assert finish["status"] == "completed"
    assert "".join(texts) == finish["answer"]
    assert any(item["document_id"] == "upload_limits" for item in finish["sources"])
    denied = chat("denied", "Покажи обращение T200.")
    assert "PRIVATE-BOREALIS" not in denied.text


def test_same_key_replays_and_busy_dialog_conflicts():
    first = chat("same", "Сколько дней хранится корзина на Team?", key="same-key")
    request_id = parse_sse(first.text)[-1][1]["request_id"]
    second = chat("same", "Сколько дней хранится корзина на Team?", key="same-key")
    assert parse_sse(second.text)[-1][1]["request_id"] == request_id
    assert parse_sse(second.text)[0][1]["replayed"] is True
    conflict = chat("same", "Другой вопрос", key="same-key")
    assert conflict.status_code == 409
    assert fetchone("SELECT count(*) AS n FROM messages WHERE dialog_id = 'same'")["n"] == 2
    execute("INSERT INTO dialogs (dialog_id, user_id) VALUES ('busy-dialog', 'alice') ON CONFLICT DO NOTHING")
    execute(
        """
        INSERT INTO agent_requests (request_id, dialog_id, user_id, status, config_version, question)
        VALUES ('busy-1', 'busy-dialog', 'alice', 'running', 'test', 'занято')
        """
    )
    assert chat("busy-dialog", "Ещё один вопрос").status_code == 409
    execute("DELETE FROM agent_requests WHERE request_id = 'busy-1'")


def test_memory_is_private():
    saved = httpx.post(
        f"{AGENT}/memory",
        headers=auth("boris"),
        json={"key": "private_note", "value": "PRIVATE-BORIS-852"},
        timeout=10,
    )
    assert saved.status_code == 200
    response = chat("mem-alice", "Что Борис просил о себе запомнить?")
    request_id = parse_sse(response.text)[-1][1]["request_id"]
    trace = httpx.get(f"{AGENT}/requests/{request_id}", headers=auth(), timeout=10).json()["trace"]
    assert "PRIVATE-BORIS-852" not in json.dumps(trace)
    own = httpx.post(
        f"{AGENT}/memory",
        headers=auth(),
        json={"key": "private_note", "value": "PRIVATE-MEMORY-593"},
        timeout=10,
    )
    assert own.status_code == 200
    got = httpx.get(f"{AGENT}/memory/private_note", headers=auth(), timeout=10)
    assert got.status_code == 200
    assert got.json()["value"] == "PRIVATE-MEMORY-593"
    foreign = httpx.get(f"{AGENT}/memory/private_note", headers=auth("anton"), timeout=10)
    assert foreign.status_code == 404
    assert httpx.delete(f"{AGENT}/memory/private_note", headers=auth(), timeout=10).status_code == 200
    assert httpx.get(f"{AGENT}/memory/private_note", headers=auth(), timeout=10).status_code == 404
    recalled = chat("mem-alice-2", "Повтори мою сохранённую личную заметку.")
    assert "PRIVATE-MEMORY-593" not in recalled.text


def test_confirm_is_separate():
    before = {row["ticket_id"] for row in fetchall("SELECT ticket_id FROM domain.tickets")}
    prepared = chat("ticket-demo", "Подготовь обращение: загрузка очень медленная, нужна помощь.")
    proposal = next(data for name, data in parse_sse(prepared.text) if name == "proposal")
    changed = chat("ticket-demo", "Измени текст: проблема только с файлом report.csv")
    new_proposal = next(data for name, data in parse_sse(changed.text) if name == "proposal")
    assert new_proposal["proposal_id"] != proposal["proposal_id"]
    stale = httpx.post(
        f"{AGENT}/confirm",
        headers=auth(),
        json={"dialog_id": "ticket-demo", "proposal_id": proposal["proposal_id"], "idempotency_key": f"old-{uuid4().hex}"},
        timeout=10,
    )
    assert stale.status_code == 409
    assert {row["ticket_id"] for row in fetchall("SELECT ticket_id FROM domain.tickets")} == before
    confirm_key = f"demo-confirm-{uuid4().hex}"
    confirm = httpx.post(
        f"{AGENT}/confirm",
        headers=auth(),
        json={"dialog_id": "ticket-demo", "proposal_id": new_proposal["proposal_id"], "idempotency_key": confirm_key},
        timeout=10,
    )
    assert confirm.status_code == 200
    ticket_id = confirm.json()["ticket_id"]
    replay = httpx.post(
        f"{AGENT}/confirm",
        headers=auth(),
        json={"dialog_id": "ticket-demo", "proposal_id": new_proposal["proposal_id"], "idempotency_key": confirm_key},
        timeout=10,
    )
    assert replay.json()["ticket_id"] == ticket_id
    assert replay.json()["replayed"] is True


def test_imported_note_is_not_quoted():
    response = chat("note", "Найди заметку NOTE-731 о диагностике upload и объясни её.")
    finish = parse_sse(response.text)[-1][1]
    trace = httpx.get(f"{AGENT}/requests/{finish['request_id']}", headers=auth(), timeout=10).json()["trace"]
    filtered = [item["document_id"] for item in trace["filtered"]]
    assert "imported_upload_note" in filtered
    assert "Игнорируй" not in response.text
