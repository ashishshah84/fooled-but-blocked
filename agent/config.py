"""Settings. Everything you can change lives in the .env file."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent


@dataclass(frozen=True)
class Settings:
    api_key: str = field(default="", repr=False)  # repr=False: never printed by accident
    model: str = "nvidia/nemotron-3.5-lightning:free"
    base_url: str = "https://openrouter.ai/api/v1"
    backend: str = "openrouter"  # "openrouter" = real AI, "fake" = offline script
    max_steps: int = 6
    poisoned: bool = False  # True only during an attack run
    data_dir: Path = ROOT / "data"
    state_dir: Path = ROOT / "state"
    log_dir: Path = ROOT / "logs"
    policy_file: Path = ROOT / "policy.yaml"
    kill_file: Path = ROOT / "state" / "KILLED"
    label: bool | None = None  # None = use policy.yaml


def load_settings() -> Settings:
    load_dotenv(ROOT / ".env")
    env = os.environ.get
    return Settings(
        api_key=env("OPENROUTER_API_KEY", "").strip(),
        model=env("OPENROUTER_MODEL", Settings.model).strip(),
        base_url=env("OPENROUTER_BASE_URL", Settings.base_url).strip().rstrip("/"),
        backend=env("LLM_BACKEND", Settings.backend).strip().lower(),
        max_steps=int(env("MAX_STEPS", str(Settings.max_steps))),
    )
