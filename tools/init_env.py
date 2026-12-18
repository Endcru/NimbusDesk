"""Создаёт .env и подставляет токены, если их ещё нет."""

import secrets
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
USERS = ("ALICE", "ANTON", "OLGA", "BORIS")


def main():
    target = ROOT / ".env"
    example = ROOT / ".env.example"
    if not target.exists():
        target.write_text(example.read_text(encoding="utf-8"), encoding="utf-8")
    text = target.read_text(encoding="utf-8")
    lines = text.splitlines()
    changed = False
    for user in USERS:
        key = f"TOKEN_{user}"
        prefix = key + "="
        for index, line in enumerate(lines):
            if line.startswith(prefix):
                value = line[len(prefix):].strip()
                if not value or value == "change-me":
                    lines[index] = prefix + secrets.token_urlsafe(24)
                    changed = True
                break
        else:
            lines.append(prefix + secrets.token_urlsafe(24))
            changed = True
    if changed:
        target.write_text("\n".join(lines) + "\n", encoding="utf-8")
        print("Учебные токены записаны в .env")
    else:
        print(".env на месте")


if __name__ == "__main__":
    main()
