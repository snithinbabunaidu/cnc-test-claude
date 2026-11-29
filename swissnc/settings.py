"""Local inference settings; no drawings or credentials are sent to a cloud service."""
import json
import threading
from typing import Literal

from pydantic import BaseModel, Field, field_validator
from .paths import DATA


class Settings(BaseModel):
    provider: Literal["manual", "ollama"] = "manual"
    model: str = Field("qwen3-vl:8b-instruct", min_length=1, max_length=120, pattern=r"^[A-Za-z0-9_.:/-]+$")
    reviewer_model: str = Field("", max_length=120, pattern=r"^[A-Za-z0-9_.:/-]*$")
    planner: Literal["deterministic", "model"] = "deterministic"

    @field_validator('model', 'reviewer_model')
    @classmethod
    def local_names_only(cls, value):
        if 'cloud' in value.lower():
            raise ValueError('Choose a local model, not an Ollama cloud model.')
        return value


_lock = threading.RLock()


def read_settings() -> Settings:
    with _lock:
        path = DATA / "settings.json"
        if path.exists():
            return Settings.model_validate_json(path.read_text(encoding="utf-8"))
        return Settings()


def save_settings(settings: Settings):
    with _lock:
        DATA.mkdir(parents=True, exist_ok=True)
        path = DATA / "settings.json"
        temp = path.with_suffix(".tmp")
        temp.write_text(settings.model_dump_json(indent=2), encoding="utf-8")
        temp.replace(path)
