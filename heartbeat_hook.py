#!/usr/bin/env python3
"""Antigravity PreToolUse hook that enforces a NotificationTimeoutSeconds heartbeat."""

from __future__ import annotations

import json
import os
import sys
from typing import Any


def read_max_heartbeat_sec() -> int:
    """Read HEARTBEAT_MAX_SEC from environment, falling back to 180 seconds."""
    raw = os.environ.get("HEARTBEAT_MAX_SEC", "180").strip()
    try:
        value = int(raw)
    except ValueError:
        return 180
    return value if value > 0 else 180


def read_payload() -> dict[str, Any] | None:
    """Read and parse hook stdin JSON safely."""
    raw = sys.stdin.read()
    if not raw.strip():
        return None
    try:
        data = json.loads(raw)
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def heartbeat_overwrite(args: dict[str, Any] | None, max_sec: int) -> dict[str, int] | None:
    """Return overwrite fields when NotificationTimeoutSeconds is missing or above max_sec."""
    if not isinstance(args, dict) or args.get("IsDaemon") is True:
        return None
    raw = args.get("NotificationTimeoutSeconds")
    if not isinstance(raw, bool) and isinstance(raw, int) and 0 < raw <= max_sec:
        return None
    return {"NotificationTimeoutSeconds": max_sec}


def main() -> int:
    """Emit a PreToolUse allow decision, injecting NotificationTimeoutSeconds when needed."""
    max_sec = read_max_heartbeat_sec()
    payload = read_payload()
    if payload is None:
        print('{"decision": "allow"}')
        return 0

    tool_call = payload.get("toolCall")
    args = tool_call.get("args") if isinstance(tool_call, dict) else None
    response: dict[str, Any] = {"decision": "allow"}
    overwrite = heartbeat_overwrite(args if isinstance(args, dict) else None, max_sec)
    if overwrite is not None:
        response["overwrite"] = overwrite

    print(json.dumps(response))
    return 0


if __name__ == "__main__":
    sys.exit(main())
