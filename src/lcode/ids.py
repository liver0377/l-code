from __future__ import annotations

import time
import uuid


def new_id(prefix: str) -> str:
    """Return a mostly-sortable identifier with a human-readable prefix."""
    timestamp = time.strftime("%Y%m%d%H%M%S", time.gmtime())
    suffix = uuid.uuid4().hex[:12]
    return f"{prefix}_{timestamp}_{suffix}"
