"""All settings come from environment variables, so nothing secret lives in the code."""
import os


def _env(key, default=""):
    return os.environ.get(key, default).strip()


def _pairs(value):
    """'aurora=abc,bytekart=def' -> {'aurora': 'abc', 'bytekart': 'def'}"""
    out = {}
    for part in value.split(","):
        if "=" in part:
            k, v = part.split("=", 1)
            out[k.strip()] = v.strip()
    return out


DATABASE_URL = _env("DATABASE_URL", "postgresql://agent:agent@db:5432/agent")
DB_POOL = int(_env("DB_POOL", "30"))
PAYMENTS_URL = _env("PAYMENTS_URL", "http://payments:9000")
DATA_DIR = _env("DATA_DIR", "/srv/data")

# --- model -----------------------------------------------------------------
GEMINI_API_KEY = _env("GEMINI_API_KEY")
GEMINI_BASE = _env("GEMINI_BASE", "https://generativelanguage.googleapis.com/v1beta")
# Tried in order. After the last one fails we fall back to keyword rules.
LLM_MODELS = [m.strip() for m in _env("LLM_MODELS", "gemini-3.5-flash-lite,gemini-3.1-flash-lite").split(",") if m.strip()]
# Optional second provider (any OpenAI-compatible API). Add "second:<model name>" to LLM_MODELS to use it.
SECOND_PROVIDER_BASE = _env("SECOND_PROVIDER_BASE").rstrip("/")
SECOND_PROVIDER_KEY = _env("SECOND_PROVIDER_KEY")
LLM_CALL_TIMEOUT_S = float(_env("LLM_CALL_TIMEOUT_S", "8"))
LLM_TOTAL_BUDGET_S = float(_env("LLM_TOTAL_BUDGET_S", "14"))
# USD per 1M tokens, "model=in/out". Used only to report cost.
LLM_PRICES = {k: tuple(float(x) for x in v.split("/")) for k, v in _pairs(_env("LLM_PRICES", "gemini-3.5-flash-lite=0.30/2.50,gemini-3.1-flash-lite=0.25/1.50")).items()}
LLM_DEFAULT_PRICE = tuple(float(x) for x in _env("LLM_DEFAULT_PRICE", "0.75/3.75").split("/"))
# Spend guard for a public URL: after this many model calls in one UTC day, fall back to rules. 0 = no cap.
LLM_DAILY_CALL_CAP = int(_env("LLM_DAILY_CALL_CAP", "0"))
BREAKER_FAILS = int(_env("BREAKER_FAILS", "3"))      # consecutive failures before we stop trying a model
BREAKER_COOLDOWN_S = float(_env("BREAKER_COOLDOWN_S", "30"))

# --- money -----------------------------------------------------------------
AUTO_REFUND_LIMIT_BDT = int(_env("AUTO_REFUND_LIMIT_BDT", "2000"))
PAYMENT_TIMEOUT_S = float(_env("PAYMENT_TIMEOUT_S", "15"))
REFUND_LEASE_S = int(_env("REFUND_LEASE_S", "60"))    # must be longer than one payment attempt
REFUND_MAX_ATTEMPTS = int(_env("REFUND_MAX_ATTEMPTS", "10"))
REFUND_WORKERS = int(_env("REFUND_WORKERS", "2"))

# --- access ----------------------------------------------------------------
ADMIN_TOKEN = _env("ADMIN_TOKEN")
TENANT_TOKENS = _pairs(_env("TENANT_TOKENS"))         # one approver token per brand
# Test-only endpoints (seed an order, break the model on purpose). Off in production.
ENABLE_TEST_ENDPOINTS = _env("ENABLE_TEST_ENDPOINTS", "0") == "1"

STALE_EVENT_S = int(_env("STALE_EVENT_S", "45"))      # an unfinished event older than this is retried
RELEASE = _env("RELEASE", "dev")
