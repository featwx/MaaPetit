from __future__ import annotations

from pathlib import Path
from file_io import data_root, read_json, write_json

ROOT = Path(__file__).resolve().parents[1]
STATE_PATH = data_root(ROOT) / "config" / "account_state.json"


def load_account_state() -> dict:
    return read_json(STATE_PATH, default={"current_uid": None, "accounts": {}})


def save_account_state(state: dict) -> None:
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    write_json(STATE_PATH, state)
