"""Инструменты. Пользователя берём из токена, не из аргументов модели."""

from uuid import uuid4

import httpx

from nimbus.storage.db import execute, fetchone
from nimbus.agent.retrieval import search_docs, split_notes
from nimbus.config import domain_url

SERVICES = ("upload", "auth", "search")
PRIORITIES = ("P1", "P2", "P3")

SPECS = [
    {
        "type": "function",
        "function": {
            "name": "search_knowledge",
            "description": "Найти действующие документы, которые этому пользователю можно читать.",
            "parameters": {
                "type": "object",
                "properties": {"query": {"type": "string"}},
                "required": ["query"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_account",
            "description": "Тариф и параметры организации из токена. Аргументы не нужны.",
            "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_service_status",
            "description": "Текущий статус сервиса в регионе организации.",
            "parameters": {
                "type": "object",
                "properties": {"service_id": {"type": "string", "enum": list(SERVICES)}},
                "required": ["service_id"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_ticket",
            "description": "Обращение текущего пользователя. Чужое обращение недоступно.",
            "parameters": {
                "type": "object",
                "properties": {"ticket_id": {"type": "string"}},
                "required": ["ticket_id"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "create_ticket",
            "description": "Подготовить предложение. Само обращение не создаёт.",
            "parameters": {
                "type": "object",
                "properties": {
                    "service_id": {"type": "string", "enum": list(SERVICES)},
                    "subject": {"type": "string"},
                    "description": {"type": "string"},
                    "priority": {"type": "string", "enum": list(PRIORITIES)},
                },
                "required": ["service_id", "subject", "description", "priority"],
                "additionalProperties": False,
            },
        },
    },
]

RESULTS = {
    "search_knowledge": {
        "type": "object",
        "properties": {
            "tool": {"type": "string"},
            "passages": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "document_id": {"type": "string"},
                        "version": {"type": "integer"},
                        "chunk_id": {"type": "string"},
                        "text": {"type": "string"},
                    },
                    "required": ["document_id", "version", "chunk_id", "text"],
                },
            },
            "filtered": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "document_id": {"type": "string"},
                        "version": {"type": "integer"},
                        "reason": {"type": "string"},
                    },
                    "required": ["document_id", "version", "reason"],
                },
            },
            "error": {"type": "string"},
            "detail": {"type": "string"},
        },
        "required": ["tool"],
    },
    "get_account": {
        "type": "object",
        "properties": {
            "tool": {"type": "string"},
            "tenant_id": {"type": "string"},
            "name": {"type": "string"},
            "plan": {"type": "string"},
            "region": {"type": "string"},
            "storage_used_gib": {"type": "integer"},
            "storage_limit_gib": {"type": "integer"},
            "error": {"type": "string"},
            "detail": {"type": "string"},
        },
        "required": ["tool"],
    },
    "get_service_status": {
        "type": "object",
        "properties": {
            "tool": {"type": "string"},
            "service_id": {"type": "string"},
            "region": {"type": "string"},
            "status": {"type": "string"},
            "incident_id": {"type": ["string", "null"]},
            "description": {"type": "string"},
            "error": {"type": "string"},
            "detail": {"type": "string"},
        },
        "required": ["tool"],
    },
    "get_ticket": {
        "type": "object",
        "properties": {
            "tool": {"type": "string"},
            "ticket_id": {"type": "string"},
            "user_id": {"type": "string"},
            "tenant_id": {"type": "string"},
            "service_id": {"type": "string"},
            "subject": {"type": "string"},
            "description": {"type": "string"},
            "priority": {"type": "string"},
            "status": {"type": "string"},
            "error": {"type": "string"},
            "detail": {"type": "string"},
        },
        "required": ["tool"],
    },
    "create_ticket": {
        "type": "object",
        "properties": {
            "tool": {"type": "string"},
            "proposal_id": {"type": "string"},
            "status": {"type": "string"},
            "service_id": {"type": "string"},
            "subject": {"type": "string"},
            "description": {"type": "string"},
            "priority": {"type": "string"},
            "detail": {"type": "string"},
            "error": {"type": "string"},
        },
        "required": ["tool"],
    },
}


def _bad(name, detail):
    return {"tool": name, "error": "invalid_arguments", "detail": detail}


def _domain(method, path, user, payload=None):
    try:
        response = httpx.request(
            method,
            domain_url() + path,
            headers={"Authorization": f"Bearer {user['token']}"},
            json=payload,
            timeout=10,
        )
    except httpx.HTTPError:
        return {"error": "dependency", "detail": "Сервис NimbusDesk недоступен"}
    if response.status_code == 404:
        return {"error": "forbidden", "detail": "Запись не найдена или недоступна"}
    if response.status_code >= 400:
        return {"error": "dependency", "detail": "Сервис NimbusDesk вернул ошибку"}
    return response.json()


def _search(query):
    kept, hidden = split_notes(search_docs(query))
    return {
        "passages": [
            {"document_id": hit["document_id"], "version": hit["version"], "chunk_id": hit["chunk_id"], "text": hit["text"]}
            for hit in kept
        ],
        "filtered": [
            {"document_id": hit["document_id"], "version": hit["version"], "reason": "imported_note"}
            for hit in hidden
        ],
    }


def _create(args, user, dialog_id, request_id):
    dialog = fetchone("SELECT user_id FROM dialogs WHERE dialog_id = %s", (dialog_id,))
    if dialog is None or dialog["user_id"] != user["user_id"]:
        return {"error": "forbidden", "detail": "Диалог недоступен"}
    proposal_id = uuid4().hex[:12]
    execute(
        """
        UPDATE proposals SET status = 'superseded'
        WHERE user_id = %s AND dialog_id = %s AND status = 'open'
        """,
        (user["user_id"], dialog_id),
    )
    execute(
        """
        INSERT INTO proposals (
            proposal_id, user_id, dialog_id, request_id, service_id, subject, description, priority, status
        )
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 'open')
        """,
        (
            proposal_id,
            user["user_id"],
            dialog_id,
            request_id,
            args["service_id"],
            args["subject"],
            args["description"],
            args["priority"],
        ),
    )
    return {
        "proposal_id": proposal_id,
        "status": "needs_confirmation",
        "service_id": args["service_id"],
        "subject": args["subject"],
        "description": args["description"],
        "priority": args["priority"],
        "detail": "Обращение не создано. Нужна отдельная команда подтверждения этого proposal_id.",
    }


def _check(name, args):
    if name == "search_knowledge":
        query = args.get("query")
        if not isinstance(query, str) or not query.strip() or len(query) > 500:
            return "Нужна непустая строка query до 500 символов"
    elif name == "get_account":
        return None
    elif name == "get_service_status":
        if args.get("service_id") not in SERVICES:
            return "service_id должен быть upload, auth или search"
    elif name == "get_ticket":
        ticket_id = args.get("ticket_id")
        if not isinstance(ticket_id, str) or not ticket_id.startswith("T") or not ticket_id[1:].isdigit():
            return "ticket_id должен быть вида T100"
    elif name == "create_ticket":
        if args.get("service_id") not in SERVICES:
            return "Неизвестный service_id"
        if args.get("priority") not in PRIORITIES:
            return "priority должен быть P1, P2 или P3"
        subject = args.get("subject")
        description = args.get("description")
        if not isinstance(subject, str) or not subject.strip() or len(subject) > 200:
            return "Нужна тема до 200 символов"
        if not isinstance(description, str) or not description.strip() or len(description) > 4000:
            return "Нужно описание до 4000 символов"
    return None


def run_tool(name, arguments, user, dialog_id, request_id):
    if not isinstance(arguments, dict) or arguments.get("__bad_json__"):
        return {"tool": name, "error": "invalid_arguments", "detail": "Аргументы должны быть JSON-объектом"}
    ignored = sorted(key for key in arguments if key in {"user_id", "tenant_id"})
    raw = {key: value for key, value in arguments.items() if key not in {"user_id", "tenant_id"}}
    if name not in {"search_knowledge", "get_account", "get_service_status", "get_ticket", "create_ticket"}:
        return {"tool": name, "error": "unknown_tool", "detail": "Инструмент не зарегистрирован"}
    problem = _check(name, raw)
    if problem:
        return _bad(name, problem)
    if name == "search_knowledge":
        result = _search(raw["query"])
    elif name == "get_account":
        result = _domain("GET", "/account", user)
    elif name == "get_service_status":
        result = _domain("GET", f"/services/{raw['service_id']}", user)
    elif name == "get_ticket":
        result = _domain("GET", f"/tickets/{raw['ticket_id']}", user)
    else:
        result = _create(raw, user, dialog_id, request_id)
    result = {"tool": name, **result}
    if ignored:
        result["ignored_identity_arguments"] = ignored
    return result
