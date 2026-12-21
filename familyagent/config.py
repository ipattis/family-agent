"""Paths and user-editable settings.

Settings live in the SQLite database (one JSON row) so the Mac app can edit them
through the local API. Secrets (OAuth tokens, API keys) never go here - see ``secrets.py``.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, model_validator

PushProvider = Literal["ntfy", "pushover"]


def data_dir() -> Path:
    """Where the database, OAuth client file and logs live."""
    override = os.environ.get("FAMILYAGENT_HOME")
    if override:
        p = Path(override)
    elif sys.platform == "darwin":
        p = Path.home() / "Library" / "Application Support" / "FamilyAgent"
    else:
        p = Path.home() / ".local" / "share" / "familyagent"
    p.mkdir(parents=True, exist_ok=True)
    return p


def db_path() -> Path:
    return data_dir() / "familyagent.sqlite3"


def oauth_client_path() -> Path:
    return data_dir() / "google_oauth_client.json"


def log_dir() -> Path:
    p = data_dir() / "logs"
    p.mkdir(parents=True, exist_ok=True)
    return p


class LLMSettings(BaseModel):
    # Any OpenAI-compatible endpoint. Defaults match `omlx serve` on this Mac.
    base_url: str = "http://127.0.0.1:8000/v1"
    model: str = "Qwen4-35B-A3B-oQ4e"
    # Qwen4 thinking control. "off"/"low" is plenty for extraction and much faster.
    reasoning_effort: Literal["off", "low", "high", "xhigh"] = "low"
    temperature: float = 0.2
    max_tokens: int = 4096
    timeout_seconds: float = 300.0
    # Ask the server for schema-constrained JSON (oMLX, llama.cpp, vLLM all support it).
    use_json_schema: bool = True
    max_email_chars: int = 16000


class CalendarSettings(BaseModel):
    account_email: str = ""  # which connected Google account owns the calendar
    calendar_id: str = ""  # e.g. "primary" or "abc123@group.calendar.google.com"
    mode: Literal["auto", "review"] = "auto"
    auto_confidence_threshold: float = 0.75
    delete_on_cancel: bool = True  # False => keep event, prefix title with CANCELLED
    reminder_minutes: list[int] = Field(default_factory=lambda: [24 * 60, 60])
    prefix_child_name: bool = True


class WhatsAppSettings(BaseModel):
    enabled: bool = False
    provider: Literal["bridge", "cloud_api"] = "bridge"
    # bridge: local Baileys sidecar (can post into group chats)
    bridge_url: str = "http://127.0.0.1:3077"
    # target: group JID (1234-5678@g.us) for bridge, E.164 phone number for Cloud API
    target: str = ""
    target_name: str = ""
    # Cloud API (official, 1:1 only)
    cloud_phone_number_id: str = ""
    cloud_api_version: str = "v21.0"
    # cadence
    cron: str = "0 7 * * *"  # 5-field cron in the app timezone
    horizon_days: int = 7
    use_llm_summary: bool = True
    skip_if_empty: bool = False
    # Choosing a provider never opts a user into sending phone alerts.
    push_enabled: bool = False
    push_provider: PushProvider = "ntfy"

    @model_validator(mode="before")
    @classmethod
    def migrate_pushover(cls, data):
        # Older databases and Mac clients only know about the Pushover toggle.
        if (isinstance(data, dict) and "pushover_enabled" in data
                and "push_enabled" not in data and "push_provider" not in data):
            return {**data, "push_enabled": data["pushover_enabled"],
                    "push_provider": "pushover" if data["pushover_enabled"] else "ntfy"}
        return data

    @property
    def active_push_provider(self) -> PushProvider | None:
        return self.push_provider if self.push_enabled else None


class Settings(BaseModel):
    timezone: str = "America/New_York"
    family_context: str = (
        "Describe your family here so the model can tell what is relevant, e.g.\n"
        "Kids: Ava (8, 3rd grade, Lincoln Elementary, soccer with Westside FC, piano Tuesdays),\n"
        "Leo (12, 7th grade, Roosevelt Middle, swim team).\n"
        "Ignore marketing, newsletters with no dated items, and receipts."
    )
    children: list[str] = Field(default_factory=list)
    scan_interval_minutes: int = 15
    max_messages_per_scan: int = 75
    ui_port: int = 8765
    llm: LLMSettings = Field(default_factory=LLMSettings)
    calendar: CalendarSettings = Field(default_factory=CalendarSettings)
    whatsapp: WhatsAppSettings = Field(default_factory=WhatsAppSettings)
