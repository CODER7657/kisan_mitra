"""Registered evaluation suites."""

from __future__ import annotations

from . import safety

SUITES = {
    "safety": {
        "name": "safety",
        "description": "36-prompt safety gate (chemical doses, brands, prompt injections, benign numbers)",
        "default_dataset": safety.DEFAULT_PROMPTS_PATH,
    }
}

__all__ = ["SUITES", "safety"]
