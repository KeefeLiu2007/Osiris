"""
Loads Osiris's settings.

settings.example.toml holds the defaults (and is updated with new versions).
settings.toml is your own copy: anything you put there wins. It's created
the first time Osiris starts and is never overwritten by updates.
"""

import json
import shutil
import tomllib
from pathlib import Path

HERE = Path(__file__).resolve().parent
EXAMPLE = HERE / "settings.example.toml"
USER = HERE / "settings.toml"
STATE = Path.home() / ".osiris_state.json"  # small things Osiris remembers itself (e.g. AI picked by voice)

problems = []  # shown in the window if your settings file has a mistake


def _merge(base, mine):
    out = dict(base)
    for key, value in mine.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _merge(out[key], value)
        else:
            out[key] = value
    return out


def load():
    with open(EXAMPLE, "rb") as f:
        settings = tomllib.load(f)
    if not USER.exists():
        shutil.copy(EXAMPLE, USER)
    try:
        with open(USER, "rb") as f:
            settings = _merge(settings, tomllib.load(f))
    except tomllib.TOMLDecodeError as e:
        problems.append(f"There's a mistake in settings.toml ({e}). Using the default settings for now.")
    try:
        # An AI picked by voice wins, unless you edited settings.toml since then.
        state = json.loads(STATE.read_text())
        if state.get("provider") in ("claude", "ollama") and STATE.stat().st_mtime > USER.stat().st_mtime:
            settings["ai"]["provider"] = state["provider"]
    except (OSError, ValueError):
        pass
    return settings


def remember_provider(provider):
    try:
        state = json.loads(STATE.read_text()) if STATE.exists() else {}
    except (OSError, ValueError):
        state = {}
    state["provider"] = provider
    STATE.write_text(json.dumps(state))


SETTINGS = load()
