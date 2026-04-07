import os
import json
import base64
from dataclasses import dataclass
from dotenv import load_dotenv

load_dotenv()


@dataclass
class Config:
    groq_api_key: str
    telegram_bot_token: str
    google_sheets_id: str
    google_credentials: dict
    apps_script_url: str
    alert_threshold_pct: float


def load_config() -> Config:
    required = [
        "GROQ_API_KEY",
        "TELEGRAM_BOT_TOKEN",
        "GOOGLE_SHEETS_ID",
        "GOOGLE_CREDENTIALS_JSON",
        "APPS_SCRIPT_URL",
    ]
    missing = [k for k in required if not os.environ.get(k)]
    if missing:
        raise ValueError(f"Eksik environment değişkenleri: {', '.join(missing)}")

    raw_creds = os.environ["GOOGLE_CREDENTIALS_JSON"]
    try:
        credentials = json.loads(base64.b64decode(raw_creds).decode("utf-8"))
    except Exception as e:
        raise ValueError(f"GOOGLE_CREDENTIALS_JSON decode hatası: {e}")

    return Config(
        groq_api_key=os.environ["GROQ_API_KEY"],
        telegram_bot_token=os.environ["TELEGRAM_BOT_TOKEN"],
        google_sheets_id=os.environ["GOOGLE_SHEETS_ID"],
        google_credentials=credentials,
        apps_script_url=os.environ["APPS_SCRIPT_URL"],
        alert_threshold_pct=float(os.environ.get("ALERT_THRESHOLD_PCT", "0.25")),
    )
