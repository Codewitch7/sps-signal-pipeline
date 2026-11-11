"""Central settings. Everything comes from the .env file locally, or from GitHub secrets in the
cloud, so no code ever needs editing.

Values are cleaned on the way in: stray spaces, line breaks and quote marks around a value are
removed. This protects against the most common copy and paste mistakes with keys and URLs."""
import os

from dotenv import load_dotenv

load_dotenv()


def _clean(value):
    if value is None:
        return None
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
        value = value[1:-1].strip()
    return value


def get(name, default=None, required=False):
    value = _clean(os.getenv(name))
    if not value:
        value = default
    if required and not value:
        raise RuntimeError(f"Missing {name}. Add it to your .env file (see .env.example).")
    return value


def database_url():
    return get("DATABASE_URL", required=True)


def exa_api_key():
    return get("EXA_API_KEY", required=True)


def llm_settings():
    return {
        "base_url": get("LLM_BASE_URL", "https://api.deepseek.com").rstrip("/"),
        "model": get("LLM_MODEL", "deepseek-chat"),
        "api_key": get("LLM_API_KEY", required=True),
    }


def slack_webhook():
    return get("SLACK_WEBHOOK_URL")
