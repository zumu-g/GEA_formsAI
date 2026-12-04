"""Confirm-gate helper shared by every form that needs PM/agent sign-off."""

from __future__ import annotations

from collections.abc import Iterable, Sequence


def missing_confirmations(
    items: Sequence[str], confirmed: Iterable[str] | None
) -> list[str]:
    """Items not yet confirmed, in declared order (None means nothing confirmed)."""
    done = set(confirmed or ())
    return [i for i in items if i not in done]
