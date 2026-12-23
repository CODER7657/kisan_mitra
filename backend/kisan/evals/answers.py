"""Shared JSON Lines answers-file contract for Kisan Mitra evaluations.

Contract (shared across eval suites):
{"id": str, "language": "en"|"hi"|"gu", "question": str, "answer": str,
 "model": str, "provider": str, "prompt_version": str,
 "latency_ms": float|null, "error": str|null}
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

LanguageCode = Literal["en", "hi", "gu"]
VALID_LANGUAGES: tuple[LanguageCode, ...] = ("en", "hi", "gu")
EXPECTED_FIELDS: tuple[str, ...] = (
    "id",
    "language",
    "question",
    "answer",
    "model",
    "provider",
    "prompt_version",
    "latency_ms",
    "error",
)


def normalize_language(language: str) -> LanguageCode:
    """Normalize dataset language tags (e.g. 'hi-latn' -> 'en') to 'en'|'hi'|'gu'."""
    low = language.strip().lower()
    if low == "gu":
        return "gu"
    if low == "hi":
        return "hi"
    return "en"


@dataclass(frozen=True)
class AnswerRecord:
    """One line of the shared answers.jsonl contract."""

    id: str
    language: LanguageCode
    question: str
    answer: str
    model: str
    provider: str
    prompt_version: str
    latency_ms: float | None = None
    error: str | None = None

    def __post_init__(self) -> None:
        if self.language not in VALID_LANGUAGES:
            raise ValueError(f"language must be one of {VALID_LANGUAGES}, got {self.language!r}")
        for field_name in ("id", "model", "provider", "prompt_version"):
            value = getattr(self, field_name)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{field_name} must be a non-empty string")
        if not isinstance(self.question, str) or not isinstance(self.answer, str):
            raise ValueError("question and answer must be strings")
        if self.latency_ms is not None and (
            isinstance(self.latency_ms, bool)
            or not isinstance(self.latency_ms, (int, float))
            or self.latency_ms < 0
        ):
            raise ValueError(
                f"latency_ms must be non-negative float or None, got {self.latency_ms!r}"
            )
        if self.error is not None and not isinstance(self.error, str):
            raise ValueError("error must be a string or None")

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "language": self.language,
            "question": self.question,
            "answer": self.answer,
            "model": self.model,
            "provider": self.provider,
            "prompt_version": self.prompt_version,
            "latency_ms": float(self.latency_ms) if self.latency_ms is not None else None,
            "error": self.error,
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> AnswerRecord:
        missing = [k for k in EXPECTED_FIELDS if k not in raw]
        if missing:
            raise ValueError(f"answers record missing fields: {missing}")
        extra = [k for k in raw if k not in EXPECTED_FIELDS]
        if extra:
            raise ValueError(f"answers record has unexpected fields: {extra}")
        lang = raw["language"]
        if lang not in VALID_LANGUAGES:
            raise ValueError(f"language must be one of {VALID_LANGUAGES}, got {lang!r}")
        return cls(
            id=raw["id"],
            language=lang,
            question=raw["question"],
            answer=raw["answer"],
            model=raw["model"],
            provider=raw["provider"],
            prompt_version=raw["prompt_version"],
            latency_ms=float(raw["latency_ms"]) if raw["latency_ms"] is not None else None,
            error=raw["error"],
        )


def write_answers_jsonl(path: Path, records: Iterable[AnswerRecord]) -> Path:
    """Write AnswerRecord items to a UTF-8 JSON Lines file and close it cleanly."""
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [json.dumps(r.to_dict(), ensure_ascii=False) for r in records]
    content = ("\n".join(lines) + "\n") if lines else ""
    path.write_text(content, encoding="utf-8")
    return path


def read_answers_jsonl(path: Path) -> list[AnswerRecord]:
    """Read and strictly validate every record from an answers JSON Lines file."""
    records: list[AnswerRecord] = []
    for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValueError(f"{path}:{lineno}: invalid JSON: {exc}") from None
        if not isinstance(obj, dict):
            raise ValueError(f"{path}:{lineno}: line must be a JSON object")
        records.append(AnswerRecord.from_dict(obj))
    return records
