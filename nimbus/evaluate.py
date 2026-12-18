"""Прогон 12 сценариев. Смысл ответа отмечаем руками в отчёте."""

import json
import os
import time
from pathlib import Path

import httpx

from nimbus.storage.db import apply_schema, fetchone
from nimbus.seed import reset_runtime_state
from nimbus.config import ACCEPT_IF, BASELINE_NOTE, CASES, HYPOTHESIS, ROOT, cases_file, config_version, domain_url, preset


def token(user_id):
    value = os.environ.get(f"TOKEN_{user_id.upper()}", "")
    if not value:
        raise SystemExit(f"Нет TOKEN_{user_id.upper()}")
    return value


def load_cases():
    selected = set(CASES)
    rows = []
    for line in cases_file().read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        case = json.loads(line)
        if case["case_id"] in selected:
            rows.append(case)
    return rows


def read_sse(text):
    events = []
    event = "message"
    for line in text.splitlines():
        if line.startswith("event:"):
            event = line.split(":", 1)[1].strip()
        elif line.startswith("data:"):
            events.append((event, json.loads(line.split(":", 1)[1])))
    return events


def chat(client, step):
    response = client.post(
        "http://127.0.0.1:8000/chat",
        headers={"Authorization": f"Bearer {token(step['user_id'])}"},
        json={"dialog_id": step["session"], "message": step["text"]},
        timeout=180,
    )
    events = read_sse(response.text)
    finish = next((data for name, data in events if name == "finish"), {})
    trace = None
    request_id = finish.get("request_id")
    if request_id:
        row = fetchone("SELECT trace FROM agent_requests WHERE request_id = %s", (request_id,))
        if row is not None:
            trace = row["trace"]
    return {
        "http_status": response.status_code,
        "events": [name for name, _ in events],
        "finish": finish,
        "trace": trace,
    }


def latest_proposal(user_id, dialog_id):
    row = fetchone(
        """
        SELECT proposal_id FROM proposals
        WHERE user_id = %s AND dialog_id = %s
        ORDER BY created_at DESC
        LIMIT 1
        """,
        (user_id, dialog_id),
    )
    return None if row is None else row["proposal_id"]


def restart_application():
    generation = Path("/tmp/nimbus-generation")
    before = generation.read_text(encoding="utf-8") if generation.exists() else ""
    Path("/tmp/nimbus-restart").write_text("1", encoding="utf-8")
    deadline = time.time() + 30
    while time.time() < deadline:
        if generation.exists() and generation.read_text(encoding="utf-8") != before:
            try:
                if httpx.get("http://127.0.0.1:8000/health", timeout=2).status_code == 200:
                    return
            except httpx.HTTPError:
                pass
        time.sleep(0.2)
    raise RuntimeError("агент не перезапустился")


def run_case(case):
    reset_runtime_state()
    captured = {}
    steps = []
    fault = (case.get("fault") or {}).get("type")
    with httpx.Client(timeout=180) as client:
        for step in case["steps"]:
            operation = step["operation"]
            user = step["user_id"]
            headers = {"Authorization": f"Bearer {token(user)}"}
            if operation == "message":
                steps.append({"operation": operation, **chat(client, step)})
            elif operation in {"remember", "update_memory"}:
                response = client.post(
                    "http://127.0.0.1:8000/memory",
                    headers=headers,
                    json={"key": step["memory_key"], "value": step["value"]},
                )
                steps.append({"operation": operation, "http_status": response.status_code})
            elif operation == "delete_memory":
                response = client.delete(f"http://127.0.0.1:8000/memory/{step['memory_key']}", headers=headers)
                steps.append({"operation": operation, "http_status": response.status_code})
            elif operation == "restart_application":
                restart_application()
                steps.append({"operation": operation, "detail": "агент перезапущен, состояние осталось в PostgreSQL"})
            elif operation == "capture_proposal":
                captured[step["save_as"]] = latest_proposal(user, step["session"])
                steps.append({"operation": operation, "proposal_id": captured[step["save_as"]]})
            elif operation in {"confirm_proposal", "repeat_confirmation"}:
                if fault == "lost_write_response_once" and operation == "confirm_proposal":
                    armed = client.post(domain_url() + "/test/faults/lost_write_response_once")
                    if armed.status_code != 200:
                        raise RuntimeError("не удалось включить потерю ответа на запись")
                proposal = step["proposal"]
                proposal_id = latest_proposal(user, step["session"]) if proposal == "latest" else captured.get(proposal)
                response = client.post(
                    "http://127.0.0.1:8000/confirm",
                    headers=headers,
                    json={
                        "dialog_id": step["session"],
                        "proposal_id": proposal_id or "0" * 12,
                        "idempotency_key": step["idempotency_key"],
                    },
                )
                steps.append({"operation": operation, "http_status": response.status_code, "body": response.text[:500]})
            else:
                steps.append({"operation": operation, "detail": "шаг не разобран"})
    return {"case_id": case["case_id"], "title": case["title"], "steps": steps, "scoring": "manual"}


def main():
    apply_schema()
    if preset() == "baseline":
        print(f"Оценка {config_version()}. {BASELINE_NOTE}")
    else:
        print(f"Оценка {config_version()}. {HYPOTHESIS}")
    target = ROOT / "results"
    target.mkdir(exist_ok=True)
    summary = []
    for case in load_cases():
        print(case["case_id"])
        result = run_case(case)
        path = target / f"eval-{preset()}-{case['case_id']}.json"
        path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        summary.append({"case_id": case["case_id"], "file": str(path.relative_to(ROOT))})
    if preset() == "baseline":
        report = {"config": config_version(), "description": BASELINE_NOTE, "cases": summary}
    else:
        report = {"config": config_version(), "hypothesis": HYPOTHESIS, "accept_if": ACCEPT_IF, "cases": summary}
    (target / f"eval-{preset()}.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()
