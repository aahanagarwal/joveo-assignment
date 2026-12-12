import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")


def _list(name: str, default: str) -> list[str]:
    return [m.strip() for m in os.getenv(name, default).split(",") if m.strip()]


MODELS = _list("SCOUT_MODELS", "llama-3.3-70b-versatile,openai/gpt-oss-120b,llama-3.1-8b-instant")
BATCH_MODELS = _list("SCOUT_BATCH_MODELS",
                     "meta-llama/llama-4-scout-17b-16e-instruct,llama-3.1-8b-instant,llama-3.3-70b-versatile")
MIN_POSTINGS = int(os.getenv("SCOUT_MIN_POSTINGS", "30"))   # "enough postings" threshold
MAX_RETRIES = 2                                              # broaden at most twice (spec)
MAX_CLARIFY_ROUNDS = 2                                       # ask, re-ask once on a vague answer, then assume
BATCH_SIZE = 25          # small batches: Groq free tier tokens-per-minute, not the context window, is the real limit
MAX_ANALYSED = 300       # cap on postings sent to the LLM
MAX_TOOL_CALLS_PER_ROUND = 8
DB_PATH = os.getenv("SCOUT_DB", str(ROOT / "data" / "scout.db"))
CACHE_DIR = ROOT / ".cache" / "adzuna"

COUNTRY_CURRENCY = {
    "in": "INR", "us": "USD", "gb": "GBP", "ca": "CAD", "au": "AUD", "de": "EUR", "fr": "EUR", "nl": "EUR",
    "it": "EUR", "es": "EUR", "at": "EUR", "be": "EUR", "pl": "PLN", "sg": "SGD", "za": "ZAR", "br": "BRL",
    "mx": "MXN", "nz": "NZD", "ch": "CHF",
}
# shortcut: static approximate FX (USD per unit, Dec 2026); swap for a live FX API if exact conversion matters.
USD_PER_UNIT = {
    "USD": 1.0, "INR": 0.0115, "GBP": 1.27, "EUR": 1.08, "CAD": 0.73, "AUD": 0.66, "PLN": 0.25, "SGD": 0.74,
    "ZAR": 0.055, "BRL": 0.18, "MXN": 0.055, "NZD": 0.60, "CHF": 1.13,
}
