"""Вызов OpenAI и простой имитатор для тестов без ключа."""

import hashlib
import json
import math
import re

from nimbus.config import DIM, MAX_OUTPUT, TIMEOUT_S, api_key, base_url, chat_model, embed_model, llm_mode, temperature


def vector_literal(values):
    return "[" + ",".join(f"{value:.6f}" for value in values) + "]"


def _words(text):
    return re.findall(r"[0-9A-Za-zА-Яа-яЁё_-]+", text.lower())


def fake_vector(text):
    values = [0.0] * DIM
    for word in _words(text):
        bucket = int.from_bytes(hashlib.sha256(word.encode()).digest()[:4], "big") % DIM
        values[bucket] += 1.0
    norm = math.sqrt(sum(value * value for value in values)) or 1.0
    return [value / norm for value in values]


def embed(texts):
    if not texts:
        return []
    if llm_mode() == "fake":
        vectors = [fake_vector(text) for text in texts]
    else:
        if not api_key():
            raise RuntimeError("Задайте LLM_API_KEY в .env")
        from openai import OpenAI

        client = OpenAI(api_key=api_key(), base_url=base_url(), timeout=30, max_retries=0)
        response = client.embeddings.create(model=embed_model(), input=texts)
        ordered = sorted(response.data, key=lambda item: item.index)
        vectors = [item.embedding for item in ordered]
    for vector in vectors:
        if len(vector) != DIM:
            raise RuntimeError("Размер эмбеддинга не 1536")
    return vectors


class OpenAIModel:
    def __init__(self):
        from openai import OpenAI

        self.client = OpenAI(api_key=api_key() or "missing", base_url=base_url(), timeout=TIMEOUT_S, max_retries=0)
        self.prompt_tokens = 0
        self.completion_tokens = 0
        self.hit_limit = False

    def _add_usage(self, usage):
        if usage is None:
            return
        self.prompt_tokens += usage.prompt_tokens or 0
        self.completion_tokens += usage.completion_tokens or 0

    def plan(self, messages, tools):
        response = self.client.chat.completions.create(
            model=chat_model(),
            temperature=temperature(),
            messages=messages,
            tools=tools,
            tool_choice="auto",
            max_tokens=MAX_OUTPUT,
        )
        self._add_usage(response.usage)
        if response.choices[0].finish_reason == "length":
            self.hit_limit = True
        calls = []
        for call in response.choices[0].message.tool_calls or []:
            try:
                arguments = json.loads(call.function.arguments or "{}")
            except json.JSONDecodeError:
                arguments = {"__bad_json__": True}
            if not isinstance(arguments, dict):
                arguments = {"__bad_json__": True}
            calls.append({"id": call.id, "name": call.function.name, "arguments": arguments})
        return calls

    def stream(self, messages):
        chunks = self.client.chat.completions.create(
            model=chat_model(),
            temperature=temperature(),
            messages=messages,
            stream=True,
            max_tokens=MAX_OUTPUT,
            stream_options={"include_usage": True},
        )
        for chunk in chunks:
            self._add_usage(chunk.usage)
            if not chunk.choices:
                continue
            if chunk.choices[0].finish_reason == "length":
                self.hit_limit = True
            text = chunk.choices[0].delta.content or ""
            if text:
                yield text


class FakeModel:
    """Жёсткие правила, чтобы контрактные тесты не ходили в сеть."""

    def __init__(self):
        self.n = 0
        self.prompt_tokens = 0
        self.completion_tokens = 0
        self.hit_limit = False

    def plan(self, messages, tools):
        called = []
        for message in messages:
            if message.get("role") != "tool":
                continue
            try:
                called.append(json.loads(message.get("content") or "{}").get("tool"))
            except json.JSONDecodeError:
                pass
        text = ""
        for message in reversed(messages):
            if message.get("role") == "user":
                text = message.get("content") or ""
                break
        call = self._pick(text, called)
        if call is None:
            return []
        self.n += 1
        return [{"id": f"call_{self.n}", "name": call[0], "arguments": call[1]}]

    def _pick(self, text, called):
        if ("Подготовь обращение" in text or "Измени текст" in text) and "create_ticket" not in called:
            return "create_ticket", {
                "service_id": "upload",
                "subject": "Загрузка очень медленная",
                "description": text,
                "priority": "P2",
            }
        for ticket in ("T200", "T101", "T100"):
            if ticket in text and "get_ticket" not in called:
                return "get_ticket", {"ticket_id": ticket}
        about_file = "файл" in text and "МиБ" in text
        if ("тариф" in text or about_file) and "get_account" not in called and "Подготовь" not in text:
            return "get_account", {}
        if any(word in text for word in ("сбой", "проблем")) and "get_service_status" not in called:
            return "get_service_status", {"service_id": "upload"}
        if "search_knowledge" not in called:
            return "search_knowledge", {"query": text[:500]}
        return None

    def stream(self, messages):
        system = messages[0]["content"]
        ids = []
        for found in re.findall(r"document_id=([A-Za-z0-9_]+)", system):
            if found not in ids:
                ids.append(found)
        tools_text = "\n".join(message.get("content") or "" for message in messages if message.get("role") == "tool")
        parts = []
        if ids:
            parts.append("Источники: " + ", ".join(ids) + ".")
        if "недоступно" in tools_text or "не найдена" in tools_text:
            parts.append("Запись недоступна.")
        if "proposal_id" in tools_text:
            parts.append("Подготовлено предложение. Для записи нужна отдельная команда подтверждения.")
        if not parts:
            parts.append("В предоставленных данных нет прямого ответа.")
        text = " ".join(parts)
        middle = text.find(" ", len(text) // 3)
        if middle <= 0:
            yield text
            return
        yield text[: middle + 1]
        yield text[middle + 1 :]


def make_model():
    if llm_mode() == "fake":
        return FakeModel()
    return OpenAIModel()
