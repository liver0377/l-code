from __future__ import annotations

import threading
from collections.abc import Callable


class TurnCancelled(Exception):
    def __init__(self, reason: str = "") -> None:
        super().__init__(reason or "turn cancelled")
        self.reason = reason


class CancellationToken:
    def __init__(self, on_check: Callable[[], None] | None = None) -> None:
        self._event = threading.Event()
        self._reason = ""
        self._on_check = on_check

    def cancel(self, reason: str = "") -> None:
        self._reason = reason
        self._event.set()

    def reset(self) -> None:
        self._event.clear()
        self._reason = ""

    @property
    def cancelled(self) -> bool:
        if self._on_check is not None:
            self._on_check()
        return self._event.is_set()

    @property
    def reason(self) -> str:
        return self._reason

    def raise_if_cancelled(self) -> None:
        if self.cancelled:
            raise TurnCancelled(self.reason)

    def set_check_hook(self, on_check: Callable[[], None] | None) -> None:
        self._on_check = on_check
