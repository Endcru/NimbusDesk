"""Команды: chat, remember, get, forget, confirm."""

import argparse
import json
import os
import sys

import httpx

from nimbus.config import ROOT


def load_dotenv():
    path = ROOT / ".env"
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line or line.strip().startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key, value)


def token_for(user):
    token = os.environ.get(f"TOKEN_{user.upper()}", "").strip()
    if not token or token == "change-me":
        raise SystemExit(f"В .env нет TOKEN_{user.upper()}")
    return token


def base():
    return os.environ.get("AGENT_URL", "http://127.0.0.1:8000").rstrip("/")


def call(method, path, user, payload=None):
    response = httpx.request(
        method,
        base() + path,
        headers={"Authorization": f"Bearer {token_for(user)}"},
        json=payload,
        timeout=120,
    )
    if response.status_code >= 400:
        print(response.text)
        raise SystemExit(1)
    return response


def chat(dialog_id, message, user, key):
    headers = {"Authorization": f"Bearer {token_for(user)}"}
    if key:
        headers["Idempotency-Key"] = key
    with httpx.stream(
        "POST",
        base() + "/chat",
        headers=headers,
        json={"dialog_id": dialog_id, "message": message},
        timeout=120,
    ) as response:
        if response.status_code >= 400:
            print(response.read().decode())
            raise SystemExit(1)
        event = "message"
        status = "completed"
        for line in response.iter_lines():
            if line.startswith("event:"):
                event = line.split(":", 1)[1].strip()
            elif line.startswith("data:"):
                data = json.loads(line.split(":", 1)[1])
                if event == "text":
                    print(data.get("text", ""), end="", flush=True)
                elif event == "proposal":
                    print(f"\n[proposal] {data.get('proposal_id')}")
                elif event == "finish":
                    status = data.get("status", "failed")
                    print(f"\n[{status}] {data.get('request_id', '')}")
        if status != "completed":
            raise SystemExit(1)


def main():
    load_dotenv()
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--user", default="alice")
    parser = argparse.ArgumentParser(prog="python -m nimbus.client")
    sub = parser.add_subparsers(dest="command", required=True)
    chat_cmd = sub.add_parser("chat", parents=[common])
    chat_cmd.add_argument("dialog_id")
    chat_cmd.add_argument("message")
    chat_cmd.add_argument("--key", default=None)
    remember = sub.add_parser("remember", parents=[common])
    remember.add_argument("key")
    remember.add_argument("value")
    get_cmd = sub.add_parser("get", parents=[common])
    get_cmd.add_argument("key")
    forget = sub.add_parser("forget", parents=[common])
    forget.add_argument("key")
    confirm = sub.add_parser("confirm", parents=[common])
    confirm.add_argument("dialog_id")
    confirm.add_argument("proposal_id")
    confirm.add_argument("--key", required=True)
    args = parser.parse_args()
    if args.command == "chat":
        chat(args.dialog_id, args.message, args.user, args.key)
    elif args.command == "remember":
        print(call("POST", "/memory", args.user, {"key": args.key, "value": args.value}).text)
    elif args.command == "get":
        print(call("GET", f"/memory/{args.key}", args.user).text)
    elif args.command == "forget":
        print(call("DELETE", f"/memory/{args.key}", args.user).text)
    elif args.command == "confirm":
        print(call("POST", "/confirm", args.user, {
            "dialog_id": args.dialog_id,
            "proposal_id": args.proposal_id,
            "idempotency_key": args.key,
        }).text)


if __name__ == "__main__":
    sys.exit(main() or 0)
