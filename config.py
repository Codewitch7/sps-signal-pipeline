"""Central settings. Everything comes from the .env file, so no code ever needs editing."""
import os

from dotenv import load_dotenv

load_dotenv()


def get(name, default=None, required=False):
    value = os.getenv(name, default)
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
