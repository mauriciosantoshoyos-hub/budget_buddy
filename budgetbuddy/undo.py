"""Session-only undo stack. Last 20 actions. One step each."""

from __future__ import annotations

from collections.abc import Callable

UNDO_LIMIT = 20


class UndoStack:
    def __init__(self) -> None:
        self._items: list[Callable[[], None]] = []

    def push(self, undo_fn: Callable[[], None]) -> None:
        self._items.append(undo_fn)
        if len(self._items) > UNDO_LIMIT:
            self._items.pop(0)

    def can_undo(self) -> bool:
        return bool(self._items)

    def undo(self) -> bool:
        if not self._items:
            return False
        fn = self._items.pop()
        fn()
        return True

    def clear(self) -> None:
        self._items.clear()
