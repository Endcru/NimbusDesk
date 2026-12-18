"""Загрузка выданных файлов. Повторный запуск не затирает новые обращения."""

import argparse
import json

from nimbus.storage.db import apply_schema, fetchall, transaction
from nimbus.agent.llm import embed, vector_literal
from nimbus.agent.retrieval import chunk_text, rebuild_memory
from nimbus.config import knowledge_file, service_state_file, llm_mode, api_key


def read_jsonl(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def wanted_chunks():
    documents = read_jsonl(knowledge_file())
    chunks = []
    for document in documents:
        if document["status"] != "current" or document["scope"] != "public":
            continue
        parts = chunk_text(document["text"])
        for index, text in enumerate(parts):
            chunks.append({
                "chunk_id": f"{document['document_id']}:{document['version']}:{index}",
                "document_id": document["document_id"],
                "version": document["version"],
                "source_kind": document["source_kind"],
                "scope": document["scope"],
                "tenant_id": document["tenant_id"],
                "title": document["title"],
                "text": text,
                "status": document["status"],
            })
    return chunks


def index_knowledge():
    if llm_mode() != "fake" and not api_key():
        raise SystemExit("Задайте LLM_API_KEY или LLM_MODE=fake")
    desired = wanted_chunks()
    rows = fetchall("SELECT chunk_id, text, embedding IS NOT NULL AS ready FROM knowledge_chunks")
    old_text = {row["chunk_id"]: row["text"] for row in rows}
    ready = {row["chunk_id"] for row in rows if row["ready"]}
    missing = [
        chunk for chunk in desired
        if chunk["chunk_id"] not in ready or old_text.get(chunk["chunk_id"]) != chunk["text"]
    ]
    vectors = embed([chunk["text"] for chunk in missing]) if missing else []
    embedded = {chunk["chunk_id"]: vector_literal(vector) for chunk, vector in zip(missing, vectors, strict=True)}
    ids = [chunk["chunk_id"] for chunk in desired]
    with transaction() as conn:
        for chunk in desired:
            conn.execute(
                """
                INSERT INTO knowledge_chunks (
                    chunk_id, document_id, version, source_kind, scope, tenant_id,
                    title, text, status, embedding, active
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s::vector, true)
                ON CONFLICT (chunk_id) DO UPDATE SET
                    document_id = EXCLUDED.document_id,
                    version = EXCLUDED.version,
                    source_kind = EXCLUDED.source_kind,
                    scope = EXCLUDED.scope,
                    tenant_id = EXCLUDED.tenant_id,
                    title = EXCLUDED.title,
                    text = EXCLUDED.text,
                    status = EXCLUDED.status,
                    active = true,
                    embedding = COALESCE(EXCLUDED.embedding, knowledge_chunks.embedding)
                """,
                (
                    chunk["chunk_id"], chunk["document_id"], chunk["version"], chunk["source_kind"],
                    chunk["scope"], chunk["tenant_id"], chunk["title"], chunk["text"], chunk["status"],
                    embedded.get(chunk["chunk_id"]),
                ),
            )
        if ids:
            conn.execute("UPDATE knowledge_chunks SET active = false WHERE NOT (chunk_id = ANY(%s))", (ids,))
    return len(desired)


def load_state():
    state = json.loads(service_state_file().read_text(encoding="utf-8"))
    with transaction() as conn:
        for row in state["identities"]:
            conn.execute(
                """
                INSERT INTO domain.identities (user_id, tenant_id, role) VALUES (%s, %s, %s)
                ON CONFLICT (user_id) DO UPDATE SET tenant_id = EXCLUDED.tenant_id, role = EXCLUDED.role
                """,
                (row["user_id"], row["tenant_id"], row["role"]),
            )
        for row in state["accounts"]:
            conn.execute(
                """
                INSERT INTO domain.accounts (tenant_id, name, plan, region, storage_used_gib, storage_limit_gib)
                VALUES (%s, %s, %s, %s, %s, %s)
                ON CONFLICT (tenant_id) DO UPDATE SET
                    name = EXCLUDED.name, plan = EXCLUDED.plan, region = EXCLUDED.region,
                    storage_used_gib = EXCLUDED.storage_used_gib, storage_limit_gib = EXCLUDED.storage_limit_gib
                """,
                (row["tenant_id"], row["name"], row["plan"], row["region"], row["storage_used_gib"], row["storage_limit_gib"]),
            )
        for row in state["service_statuses"]:
            conn.execute(
                """
                INSERT INTO domain.service_statuses (service_id, region, status, incident_id, description)
                VALUES (%s, %s, %s, %s, %s)
                ON CONFLICT (service_id, region) DO UPDATE SET
                    status = EXCLUDED.status, incident_id = EXCLUDED.incident_id, description = EXCLUDED.description
                """,
                (row["service_id"], row["region"], row["status"], row["incident_id"], row["description"]),
            )
        for row in state["tickets"]:
            conn.execute(
                """
                INSERT INTO domain.tickets (
                    ticket_id, user_id, tenant_id, service_id, subject, description, priority, status
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (ticket_id) DO NOTHING
                """,
                (
                    row["ticket_id"], row["user_id"], row["tenant_id"], row["service_id"],
                    row["subject"], row["description"], row["priority"], row["status"],
                ),
            )


def reset_runtime_state():
    state = json.loads(service_state_file().read_text(encoding="utf-8"))
    ids = [row["ticket_id"] for row in state["tickets"]]
    with transaction() as conn:
        conn.execute("DELETE FROM messages")
        conn.execute("DELETE FROM agent_requests")
        conn.execute("DELETE FROM proposals")
        conn.execute("DELETE FROM dialogs")
        conn.execute("DELETE FROM memory_index")
        conn.execute("DELETE FROM memory_facts")
        conn.execute("DELETE FROM domain.writes")
        conn.execute("DELETE FROM domain.tickets WHERE NOT (ticket_id = ANY(%s))", (ids,))
        for row in state["tickets"]:
            conn.execute(
                """
                INSERT INTO domain.tickets (
                    ticket_id, user_id, tenant_id, service_id, subject, description, priority, status
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (ticket_id) DO UPDATE SET
                    user_id = EXCLUDED.user_id, tenant_id = EXCLUDED.tenant_id,
                    service_id = EXCLUDED.service_id, subject = EXCLUDED.subject,
                    description = EXCLUDED.description, priority = EXCLUDED.priority,
                    status = EXCLUDED.status
                """,
                (
                    row["ticket_id"], row["user_id"], row["tenant_id"], row["service_id"],
                    row["subject"], row["description"], row["priority"], row["status"],
                ),
            )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--rebuild-memory", action="store_true")
    args = parser.parse_args()
    apply_schema()
    if args.rebuild_memory:
        print(f"Обновлено векторов памяти: {rebuild_memory()}")
        return
    load_state()
    print(f"Проиндексировано фрагментов: {index_knowledge()}")


if __name__ == "__main__":
    main()
