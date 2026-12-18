"""Нагрузка: прогрев и 10 запросов при заданном параллелизме."""

import argparse
import json
import os
import time
from concurrent.futures import ThreadPoolExecutor

import httpx

from nimbus.config import ROOT, config_version, preset

QUESTIONS = [
    "Сколько дней хранится корзина на Team?",
    "Какой у моей организации сейчас тариф?",
    "Есть ли сейчас проблема с загрузкой у нас?",
    "Какой официальный десктопный клиент поставить на Linux?",
]


def one(index):
    token = os.environ.get("TOKEN_ALICE", "")
    if not token:
        raise SystemExit("Нет TOKEN_ALICE")
    started = time.monotonic()
    first = None
    status = "failed"
    http_status = None
    try:
        with httpx.stream(
            "POST",
            "http://127.0.0.1:8000/chat",
            headers={"Authorization": f"Bearer {token}"},
            json={"dialog_id": f"load-{index}", "message": QUESTIONS[index % len(QUESTIONS)]},
            timeout=120,
        ) as response:
            http_status = response.status_code
            event = "message"
            if response.status_code >= 400:
                status = "http_error"
            else:
                for line in response.iter_lines():
                    if line.startswith("event:"):
                        event = line.split(":", 1)[1].strip()
                    elif line.startswith("data:") and event == "text" and first is None:
                        payload = json.loads(line.split(":", 1)[1])
                        if payload.get("text"):
                            first = int((time.monotonic() - started) * 1000)
                    elif line.startswith("data:") and event == "finish":
                        status = json.loads(line.split(":", 1)[1]).get("status", "failed")
    except httpx.HTTPError as exc:
        status = f"error:{exc.__class__.__name__}"
    return {
        "index": index,
        "http_status": http_status,
        "status": status,
        "first_text_ms": first,
        "duration_ms": int((time.monotonic() - started) * 1000),
    }


def median(values):
    if not values:
        return None
    ordered = sorted(values)
    mid = len(ordered) // 2
    if len(ordered) % 2:
        return float(ordered[mid])
    return (ordered[mid - 1] + ordered[mid]) / 2


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--concurrency", type=int, default=1)
    parser.add_argument("--requests", type=int, default=10)
    parser.add_argument("--warmup", type=int, default=2)
    args = parser.parse_args()
    for index in range(args.warmup):
        one(1000 + index)
    with ThreadPoolExecutor(max_workers=args.concurrency) as pool:
        records = list(pool.map(one, range(args.requests)))
    errors = [row for row in records if row["status"] != "completed"]
    report = {
        "config": config_version(),
        "concurrency": args.concurrency,
        "requests": args.requests,
        "warmup": args.warmup,
        "median_first_text_ms": median([row["first_text_ms"] for row in records if row["first_text_ms"] is not None]),
        "median_duration_ms": median([row["duration_ms"] for row in records]),
        "error_rate": len(errors) / args.requests if args.requests else None,
        "records": records,
    }
    target = ROOT / "results"
    target.mkdir(exist_ok=True)
    path = target / f"load-{preset()}-c{args.concurrency}.json"
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(path)
    print(f"медиана до текста {report['median_first_text_ms']} мс, полная {report['median_duration_ms']} мс, ошибки {report['error_rate']}")


if __name__ == "__main__":
    main()
