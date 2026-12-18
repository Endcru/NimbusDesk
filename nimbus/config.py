"""Hydra собирает группы из conf/. Вес переранжирования берётся из preset."""

import os
from pathlib import Path

from hydra import compose, initialize_config_dir
from hydra.core.global_hydra import GlobalHydra

ROOT = Path(__file__).resolve().parents[1]
_loaded = {}


def cfg():
    name = os.environ.get("CONFIG", "baseline")
    if name not in {"baseline", "candidate"}:
        raise SystemExit(f"Неизвестный CONFIG={name}")
    if _loaded.get("name") != name:
        GlobalHydra.instance().clear()
        with initialize_config_dir(version_base="1.3", config_dir=str(ROOT / "conf")):
            built = compose(config_name="config", overrides=[f"preset={name}"])
        _loaded["name"] = name
        _loaded["cfg"] = built
    return _loaded["cfg"]


def preset():
    return os.environ.get("CONFIG", "baseline")


def weight():
    return float(cfg().preset.lexical_weight)


def config_version():
    return f"{preset()}:lexical={weight():g}"


def knowledge_file():
    return ROOT / str(cfg().data.knowledge)


def service_state_file():
    return ROOT / str(cfg().data.service_state)


def cases_file():
    return ROOT / str(cfg().data.cases_eval)


def database_url():
    return os.environ.get("DATABASE_URL", "postgresql://nimbus:nimbus@localhost:5432/nimbus")


def domain_url():
    return os.environ.get("DOMAIN_URL", "http://127.0.0.1:8001")


def llm_mode():
    return os.environ.get("LLM_MODE", "openai")


def api_key():
    return os.environ.get("LLM_API_KEY", "")


def base_url():
    return os.environ.get("LLM_BASE_URL", str(cfg().model.base_url))


def chat_model():
    return os.environ.get("LLM_MODEL", str(cfg().model.name))


def embed_model():
    return os.environ.get("EMBEDDING_MODEL", str(cfg().model.embedding))


def temperature():
    return float(cfg().model.temperature)


def test_hooks():
    return os.environ.get("DOMAIN_TEST_HOOKS", "0") == "1"


def prompt_price():
    return float(os.environ.get("LLM_PROMPT_PRICE", "0") or 0)


def completion_price():
    return float(os.environ.get("LLM_COMPLETION_PRICE", "0") or 0)


def cost_usd(prompt_tokens, completion_tokens):
    return prompt_tokens / 1_000_000 * prompt_price() + completion_tokens / 1_000_000 * completion_price()


_file = cfg()
CHUNK = int(_file.retrieval.chunk_size)
OVERLAP = int(_file.retrieval.overlap)
PREFETCH = int(_file.retrieval.prefetch_k)
TOP_K = int(_file.retrieval.top_k)
MEMORY_K = int(_file.retrieval.memory_k)
MAX_STEPS = int(_file.runtime.max_steps)
MAX_CALLS = int(_file.runtime.max_tool_calls)
TIMEOUT_S = int(_file.runtime.timeout_s)
MAX_CHARS = int(_file.runtime.max_context_chars)
MAX_OUTPUT = int(_file.runtime.max_output_tokens)
DIM = int(_file.model.embedding_dim)
CASES = [str(item) for item in _file.evaluation.scenarios]
BASELINE_NOTE = str(_file.evaluation.baseline)
HYPOTHESIS = str(_file.evaluation.hypothesis)
ACCEPT_IF = str(_file.evaluation.accept_if)
