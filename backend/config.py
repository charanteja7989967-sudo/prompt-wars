from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

ROOT_DIR = Path(__file__).resolve().parent.parent
DATA_FILE = ROOT_DIR / "data" / "bengaluru_world.json"
FRONTEND_DIR = ROOT_DIR / "frontend"
DEFAULT_GEMINI_MODEL = "gemini-3.5-flash-lite"

load_dotenv(ROOT_DIR / ".env", override=False)


def reload_env() -> None:
    load_dotenv(ROOT_DIR / ".env", override=False)


def get_gemini_api_key() -> str:
    """Read GEMINI_API_KEY from .env / environment dynamically."""
    reload_env()
    key = os.getenv("GEMINI_API_KEY", "").strip().strip('"').strip("'")
    if not key or key == "your_gemini_api_key_here":
        return ""
    return key


def get_gemini_model() -> str:
    """Read GEMINI_MODEL from .env / environment dynamically."""
    reload_env()
    model = os.getenv("GEMINI_MODEL", DEFAULT_GEMINI_MODEL).strip().strip('"').strip("'")
    return model or DEFAULT_GEMINI_MODEL


GEMINI_MODEL: str = get_gemini_model()
PORT: int = int(os.getenv("PORT", "8080"))

# Origins allowed to call the API cross-origin (e.g. the Vercel-hosted frontend).
# Comma-separated list; "*" allows any origin (no cookies are used, so this is safe).
CORS_ALLOW_ORIGINS: list[str] = [
    o.strip() for o in os.getenv("CORS_ALLOW_ORIGINS", "*").split(",") if o.strip()
] or ["*"]

# Simulation timing
SIM_TICK_SECONDS: float = 0.25
VEHICLE_SPEED_KMH: float = 42.0
VEHICLE_SIM_TIME_SCALE: float = 18.0
