"""Учебный HTTP-сервис NimbusDesk: тариф, статус, обращения."""

import logging
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Header, HTTPException
from pydantic import BaseModel, Field

from nimbus.storage.db import apply_schema, execute, fetchone, transaction
from nimbus.config import test_hooks

log = logging.getLogger("domain")


def current_user(authorization: str | None = Header(default=None)):
    from nimbus.api.tokens import user_from_header

    return user_from_header(authorization)


@asynccontextmanager
async def lifespan(app: FastAPI):
    apply_schema()
    yield


app = FastAPI(title="NimbusDesk", lifespan=lifespan)


class TicketIn(BaseModel):
    service_id: str = Field(pattern="^(upload|auth|search)$")
    subject: str = Field(min_length=1, max_length=200)
    description: str = Field(min_length=1, max_length=4000)
    priority: str = Field(pattern="^(P1|P2|P3)$")
    idempotency_key: str = Field(min_length=1, max_length=200)


def account_row(user):
    row = fetchone("SELECT * FROM domain.accounts WHERE tenant_id = %s", (user["tenant_id"],))
    if row is None:
        raise HTTPException(status_code=404, detail="Организация не найдена")
    return row


def ticket_view(row):
    return {
        "ticket_id": row["ticket_id"],
        "user_id": row["user_id"],
        "tenant_id": row["tenant_id"],
        "service_id": row["service_id"],
        "subject": row["subject"],
        "description": row["description"],
        "priority": row["priority"],
        "status": row["status"],
    }


@app.get("/health")
def health():
    try:
        fetchone("SELECT 1 AS ok")
        fetchone("SELECT '[1,0,0]'::vector <=> '[1,0,0]'::vector AS distance")
    except Exception:
        log.exception("База домена недоступна")
        raise HTTPException(status_code=503, detail="Хранилище недоступно") from None
    return {"status": "ok"}


@app.get("/account")
def account(user=Depends(current_user)):
    row = account_row(user)
    return {
        "tenant_id": row["tenant_id"],
        "name": row["name"],
        "plan": row["plan"],
        "region": row["region"],
        "storage_used_gib": row["storage_used_gib"],
        "storage_limit_gib": row["storage_limit_gib"],
    }


@app.get("/services/{service_id}")
def service_status(service_id: str, user=Depends(current_user)):
    if service_id not in {"upload", "auth", "search"}:
        raise HTTPException(status_code=400, detail="Неизвестный сервис")
    account = account_row(user)
    row = fetchone(
        """
        SELECT service_id, region, status, incident_id, description
        FROM domain.service_statuses
        WHERE service_id = %s AND region = %s
        """,
        (service_id, account["region"]),
    )
    if row is None:
        raise HTTPException(status_code=404, detail="Статус не найден")
    return dict(row)


@app.get("/tickets/{ticket_id}")
def ticket(ticket_id: str, user=Depends(current_user)):
    row = fetchone("SELECT * FROM domain.tickets WHERE ticket_id = %s", (ticket_id,))
    if row is None or row["user_id"] != user["user_id"]:
        raise HTTPException(status_code=404, detail="Запись не найдена или недоступна")
    return ticket_view(row)


def next_ticket_id(conn):
    row = conn.execute(
        "SELECT MAX(CAST(SUBSTRING(ticket_id FROM 2) AS INTEGER)) AS n FROM domain.tickets"
    ).fetchone()
    number = max(row["n"] or 1000, 1000) + 1
    return f"T{number}"


@app.post("/tickets")
def create_ticket(body: TicketIn, user=Depends(current_user)):
    account_row(user)
    with transaction() as conn:
        existing = conn.execute(
            "SELECT ticket_id FROM domain.writes WHERE user_id = %s AND idempotency_key = %s",
            (user["user_id"], body.idempotency_key),
        ).fetchone()
        if existing:
            ticket_id = existing["ticket_id"]
            created = False
        else:
            ticket_id = next_ticket_id(conn)
            conn.execute(
                """
                INSERT INTO domain.tickets (
                    ticket_id, user_id, tenant_id, service_id, subject, description, priority, status
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, 'open')
                """,
                (
                    ticket_id,
                    user["user_id"],
                    user["tenant_id"],
                    body.service_id,
                    body.subject,
                    body.description,
                    body.priority,
                ),
            )
            conn.execute(
                "INSERT INTO domain.writes (user_id, idempotency_key, ticket_id) VALUES (%s, %s, %s)",
                (user["user_id"], body.idempotency_key, ticket_id),
            )
            created = True
    if created and lost_response():
        raise HTTPException(status_code=503, detail="Ответ потерян после записи")
    row = fetchone("SELECT * FROM domain.tickets WHERE ticket_id = %s", (ticket_id,))
    return ticket_view(row)


def lost_response():
    if not test_hooks():
        return False
    row = fetchone("SELECT armed FROM domain.faults WHERE name = 'lost_write_response_once'")
    if row is None or not row["armed"]:
        return False
    execute("UPDATE domain.faults SET armed = false WHERE name = 'lost_write_response_once'")
    return True


@app.post("/test/faults/{name}")
def arm_fault(name: str):
    if not test_hooks():
        raise HTTPException(status_code=404, detail="Не найдено")
    if name != "lost_write_response_once":
        raise HTTPException(status_code=400, detail="Неизвестный сбой")
    execute(
        """
        INSERT INTO domain.faults (name, armed) VALUES (%s, true)
        ON CONFLICT (name) DO UPDATE SET armed = true
        """,
        (name,),
    )
    return {"armed": name}
