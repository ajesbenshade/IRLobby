"""Cleaning for free-text ``?q=`` search values."""

from __future__ import annotations

SEARCH_MAX_LENGTH = 80


def clean_search_text(raw, *, max_length: int = SEARCH_MAX_LENGTH) -> str:
    """One-line search text, safe to pass to an ``icontains`` filter.

    PostgreSQL rejects NUL in text, so ``?q=%00`` would otherwise be a 500.
    """
    return " ".join(str(raw or "").replace("\x00", " ").split())[:max_length].strip()
