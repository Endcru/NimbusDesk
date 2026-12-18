"""HTTP агента: чат потоком, память, подтверждение."""

import logging
from contextlib import asynccontextmanager
from uuid import uuid4

import httpx
from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from nimbus.agent.engine import answer_request, begin_request, confirm_proposal, replay
from nimbus.agent.retrieval import forget, read_fact, remember
from nimbus.api.tokens import user_from_header
from nimbus.config import api_key, base_url, config_version, domain_url, llm_mode
from nimbus.storage.db import apply_schema, fetchone

log = logging.getLogger("agent")

@asynccontextmanager
async def lifespan(app: FastAPI):
    apply_schema()
    log.info("Конфигурация %s", config_version())
    yield


app = FastAPI(title="NimbusDesk Agent", lifespan=lifespan)


class ChatIn(BaseModel):
    dialog_id: str = Field(pattern=r"^[A-Za-z0-9_.:-]{1,128}$")
    message: str = Field(min_length=1, max_length=4000)


class ConfirmIn(BaseModel):
    dialog_id: str = Field(pattern=r"^[A-Za-z0-9_.:-]{1,128}$")
    proposal_id: str = Field(pattern=r"^[a-f0-9]{12}$")
    idempotency_key: str = Field(min_length=1, max_length=200)


class MemoryIn(BaseModel):
    key: str = Field(pattern=r"^[a-z0-9_.:-]{1,64}$")
    value: str = Field(min_length=1, max_length=1000)


@app.get("/health")
def health():
    body = {"postgres": "down", "vector": "down", "domain": "down", "llm": "fake" if llm_mode() == "fake" else "unconfigured", "config": config_version()}
    if llm_mode() != "fake" and api_key():
        try:
            response = httpx.get(base_url().rstrip("/") + "/models", headers={"Authorization": f"Bearer {api_key()}"}, timeout=3)
            body["llm"] = "ok" if response.status_code < 400 else "unavailable"
        except httpx.HTTPError:
            body["llm"] = "unavailable"
    try:
        fetchone("SELECT 1 AS ok")
        body["postgres"] = "ok"
        fetchone("SELECT '[1,0,0]'::vector <=> '[1,0,0]'::vector AS distance")
        body["vector"] = "ok"
    except Exception:
        log.exception("База агента недоступна")
    try:
        response = httpx.get(domain_url() + "/health", timeout=3)
        if response.status_code == 200:
            body["domain"] = "ok"
    except httpx.HTTPError:
        pass
    ready = body["postgres"] == "ok" and body["vector"] == "ok" and body["domain"] == "ok"
    return JSONResponse(status_code=200 if ready else 503, content=body)


@app.post("/chat")
def chat(body: ChatIn, user=Depends(user_from_header), idempotency_key: str | None = Header(default=None, alias="Idempotency-Key")):
    if idempotency_key is not None and not 1 <= len(idempotency_key) <= 200:
        raise HTTPException(status_code=400, detail="Некорректный ключ идемпотентности")
    error, state = begin_request(user, body.dialog_id, body.message.strip(), idempotency_key, uuid4().hex)
    if error == "busy":
        raise HTTPException(status_code=409, detail="Диалог уже обрабатывает запрос")
    if error == "reused":
        raise HTTPException(status_code=409, detail="Ключ уже использован с другим содержимым")
    if error == "forbidden":
        raise HTTPException(status_code=403, detail="Диалог принадлежит другому пользователю")
    generator = replay(state["replay"]) if state["replay"] else answer_request(state, user)
    return StreamingResponse(
        generator,
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.post("/confirm")
def confirm(body: ConfirmIn, user=Depends(user_from_header)):
    return confirm_proposal(user, body.dialog_id, body.proposal_id, body.idempotency_key)


@app.post("/memory")
def save_memory(body: MemoryIn, user=Depends(user_from_header)):
    return remember(user["user_id"], body.key, body.value.strip())


@app.get("/memory/{memory_key}")
def get_memory(memory_key: str, user=Depends(user_from_header)):
    if not memory_key or len(memory_key) > 64:
        raise HTTPException(status_code=400, detail="Некорректный ключ памяти")
    row = read_fact(user["user_id"], memory_key)
    if row is None:
        raise HTTPException(status_code=404, detail="Факт не найден")
    return row


@app.delete("/memory/{memory_key}")
def delete_memory(memory_key: str, user=Depends(user_from_header)):
    if not memory_key or len(memory_key) > 64:
        raise HTTPException(status_code=400, detail="Некорректный ключ памяти")
    return forget(user["user_id"], memory_key)


@app.get("/requests/{request_id}")
def request_status(request_id: str, user=Depends(user_from_header)):
    row = fetchone("SELECT * FROM agent_requests WHERE request_id = %s", (request_id,))
    if row is None or row["user_id"] != user["user_id"]:
        raise HTTPException(status_code=404, detail="Запрос не найден")
    return {
        "request_id": row["request_id"],
        "dialog_id": row["dialog_id"],
        "status": row["status"],
        "config_version": row["config_version"],
        "question": row["question"],
        "answer": row["answer"],
        "sources": row["sources"],
        "trace": row["trace"],
        "error": row["error"],
        "first_text_ms": row["first_text_ms"],
        "duration_ms": row["duration_ms"],
        "prompt_tokens": row["prompt_tokens"],
        "completion_tokens": row["completion_tokens"],
        "cost_usd": row["cost_usd"],
    }
