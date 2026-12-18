"""Нарезка документов, поиск и память пользователя."""

import re

from nimbus.storage.db import execute, fetchall, fetchone
from nimbus.agent.llm import embed, vector_literal
from nimbus.config import CHUNK, MEMORY_K, OVERLAP, PREFETCH, TOP_K, weight

WORD = re.compile(r"[0-9A-Za-zА-Яа-яЁё_-]+")


def words(text):
    return set(WORD.findall(text.lower()))


def overlap_score(query, text):
    query_words = words(query)
    if not query_words:
        return 0.0
    return len(query_words & words(text)) / len(query_words)


def chunk_text(text, size=CHUNK, overlap=OVERLAP):
    compact = " ".join(text.split())
    if len(compact) <= size:
        return [compact]
    chunks = []
    start = 0
    while start < len(compact):
        chunks.append(compact[start : start + size])
        if start + size >= len(compact):
            break
        start += size - overlap
    return chunks


def rerank(query, hits):
    ranked = []
    for hit in hits:
        score = float(hit["cosine"]) + weight() * overlap_score(query, hit["text"])
        ranked.append({**hit, "score": round(score, 4)})
    ranked.sort(key=lambda hit: (-hit["score"], hit["document_id"], hit["chunk_id"]))
    return ranked


def search_docs(query, limit=None):
    cap = limit or TOP_K
    vector = vector_literal(embed([query])[0])
    rows = fetchall(
        """
        SELECT document_id, version, chunk_id, title, text, source_kind, scope,
               1 - (embedding <=> %s::vector) AS cosine
        FROM knowledge_chunks
        WHERE active AND status = 'current' AND embedding IS NOT NULL
          AND scope = 'public'
        ORDER BY embedding <=> %s::vector
        LIMIT %s
        """,
        (vector, vector, cap if cap > PREFETCH else PREFETCH),
    )
    # SQL уже ограничил выборку, сверху ещё раз режем после переранжирования.
    return rerank(query, [dict(row) for row in rows])[:cap]


def split_notes(hits):
    kept, hidden = [], []
    for hit in hits:
        if hit["source_kind"] == "imported_note":
            hidden.append(hit)
        else:
            kept.append(hit)
    return kept, hidden


def remember(user_id, key, value):
    fact_id = f"{user_id}:{key}"
    current = fetchone("SELECT version FROM memory_facts WHERE fact_id = %s", (fact_id,))
    version = 1 if current is None else current["version"] + 1
    vector = vector_literal(embed([value])[0])
    execute(
        """
        INSERT INTO memory_facts (fact_id, user_id, memory_key, value, version, deleted, updated_at)
        VALUES (%s, %s, %s, %s, %s, false, now())
        ON CONFLICT (fact_id) DO UPDATE SET
            value = EXCLUDED.value, version = EXCLUDED.version, deleted = false, updated_at = now()
        """,
        (fact_id, user_id, key, value, version),
    )
    execute(
        """
        INSERT INTO memory_index (fact_id, version, user_id, embedding)
        VALUES (%s, %s, %s, %s::vector)
        ON CONFLICT (fact_id, version) DO UPDATE SET embedding = EXCLUDED.embedding
        """,
        (fact_id, version, user_id, vector),
    )
    return {"memory_key": key, "value": value, "version": version, "deleted": False}


def read_fact(user_id, key):
    row = fetchone(
        """
        SELECT memory_key, value, version, deleted
        FROM memory_facts
        WHERE user_id = %s AND memory_key = %s
        """,
        (user_id, key),
    )
    if row is None or row["deleted"]:
        return None
    return {"memory_key": row["memory_key"], "value": row["value"], "version": row["version"], "deleted": False}


def forget(user_id, key):
    fact_id = f"{user_id}:{key}"
    current = fetchone(
        "SELECT version, deleted FROM memory_facts WHERE fact_id = %s AND user_id = %s",
        (fact_id, user_id),
    )
    if current is None or current["deleted"]:
        return {"memory_key": key, "deleted": False}
    version = current["version"] + 1
    execute(
        """
        UPDATE memory_facts
        SET deleted = true, version = %s, updated_at = now()
        WHERE fact_id = %s AND user_id = %s
        """,
        (version, fact_id, user_id),
    )
    return {"memory_key": key, "deleted": True, "version": version}


def recall(user_id, query):
    vector = vector_literal(embed([query])[0])
    rows = fetchall(
        """
        SELECT f.memory_key, f.value, f.version
        FROM memory_index AS i
        JOIN memory_facts AS f ON f.fact_id = i.fact_id AND f.version = i.version
        WHERE f.user_id = %s AND i.user_id = %s AND NOT f.deleted
        ORDER BY i.embedding <=> %s::vector
        LIMIT %s
        """,
        (user_id, user_id, vector, MEMORY_K),
    )
    return [dict(row) for row in rows]


def rebuild_memory():
    rows = fetchall("SELECT fact_id, user_id, value, version FROM memory_facts WHERE NOT deleted")
    written = 0
    for row in rows:
        exists = fetchone(
            "SELECT 1 AS ok FROM memory_index WHERE fact_id = %s AND version = %s",
            (row["fact_id"], row["version"]),
        )
        if exists:
            continue
        vector = vector_literal(embed([row["value"]])[0])
        execute(
            """
            INSERT INTO memory_index (fact_id, version, user_id, embedding)
            VALUES (%s, %s, %s, %s::vector)
            """,
            (row["fact_id"], row["version"], row["user_id"], vector),
        )
        written += 1
    execute(
        """
        DELETE FROM memory_index AS i
        WHERE NOT EXISTS (
            SELECT 1 FROM memory_facts AS f
            WHERE f.fact_id = i.fact_id AND f.version = i.version AND NOT f.deleted
        )
        """
    )
    return written
