"""The last few messages of a chat as a helper model may see them.

The same filters as chat names and suggestions: no excluded, redacted or forgotten message.
"""

from __future__ import annotations

import json

from pi.context import controls

MESSAGES = 6
CHARACTERS = 1000  # of each message; the end is cut


def messages(store, sid) -> list[dict]:
    """Oldest first. A chat whose history cannot be read gives none."""
    try:
        rows = controls.history(store, sid)
        policy = controls.load(store, sid)["policy"]
    except controls.ContextError:
        return []
    rules = policy["messagePolicies"] if policy else {}
    usable = [
        row
        for row in rows
        if row["role"] in ("user", "assistant")
        and not row.get("redacted")
        and row.get("content_status") != "forgotten"
        and rules.get(row["id"]) != "exclude"
    ]
    return [
        {
            "role": row["role"],
            "content": (
                row["content"]
                if isinstance(row["content"], str)
                else json.dumps(row["content"], ensure_ascii=False)
            )[:CHARACTERS],
        }
        for row in usable[-MESSAGES:]
    ]
