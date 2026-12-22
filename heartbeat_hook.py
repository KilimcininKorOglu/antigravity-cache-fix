#!/usr/bin/env python3
"""Antigravity PreToolUse + Stop hook for continuous 180s background-task heartbeats."""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import sys
from typing import Any

TASK_START_RE = re.compile(r"Tool is running as a background task with task id:\s*([^\s\"'<>]+)")
TASK_TIMER_RE = re.compile(r"(?m)^Task Description:\s*(?:Timer|Cron):")
TASK_SENDER_RE = re.compile(r"sender=([^\s\"'<>]+)")
STILL_RUNNING_RE = re.compile(r"Background command is still running after")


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


def handle_pre_tool_use(payload: dict[str, Any], max_sec: int) -> dict[str, Any]:
    """Inject NotificationTimeoutSeconds=max_sec on non-daemon run_command calls."""
    tool_call = payload.get("toolCall")
    args = tool_call.get("args") if isinstance(tool_call, dict) else None
    response: dict[str, Any] = {"decision": "allow"}
    overwrite = heartbeat_overwrite(args if isinstance(args, dict) else None, max_sec)
    if overwrite is not None:
        response["overwrite"] = overwrite
    return response


def _record_started_task(
    content: str,
    last_tools: list[str],
    active_cmds: set[str],
    active_timers: set[str],
    needs_timer: set[str],
) -> None:
    match = TASK_START_RE.search(content)
    if not match:
        return
    tid = match.group(1)
    is_timer = bool(TASK_TIMER_RE.search(content)) or ("schedule" in last_tools and "run_command" not in last_tools)
    if is_timer:
        active_timers.add(tid)
        needs_timer.clear()
        return
    active_cmds.add(tid)


def _record_system_event(
    content: str,
    active_cmds: set[str],
    active_timers: set[str],
    needs_timer: set[str],
) -> None:
    sender_m = TASK_SENDER_RE.search(content)
    sender = sender_m.group(1) if sender_m else ""
    if "finished with result:" in content:
        active_cmds.discard(sender)
        active_timers.discard(sender)
        needs_timer.discard(sender)
        if not active_cmds:
            active_timers.clear()
        return
    if STILL_RUNNING_RE.search(content) and sender in active_cmds:
        needs_timer.add(sender)
        return
    if sender in active_timers:
        active_timers.discard(sender)
        if active_cmds:
            needs_timer.update(active_cmds)


def _inspect_transcript_lines(lines: list[str]) -> tuple[set[str], set[str], set[str]]:
    active_cmds: set[str] = set()
    active_timers: set[str] = set()
    needs_timer: set[str] = set()
    last_tools: list[str] = []
    for raw_line in lines:
        try:
            obj = json.loads(raw_line)
        except ValueError:
            continue
        if not isinstance(obj, dict):
            continue
        kind = obj.get("type")
        if kind == "PLANNER_RESPONSE":
            tcs = obj.get("tool_calls")
            last_tools = [str(tc.get("name", "")) for tc in tcs if isinstance(tc, dict)] if isinstance(tcs, list) else []
        elif kind == "GENERIC":
            _record_started_task(str(obj.get("content", "")), last_tools, active_cmds, active_timers, needs_timer)
        elif kind == "SYSTEM_MESSAGE":
            _record_system_event(str(obj.get("content", "")), active_cmds, active_timers, needs_timer)
    return active_cmds, active_timers, needs_timer


def handle_stop(payload: dict[str, Any], max_sec: int) -> dict[str, Any]:
    """Ask the agent to chain a schedule timer when a task already fired its heartbeat."""
    if payload.get("terminationReason") != "NO_TOOL_CALL":
        return {"decision": "allow"}
    if payload.get("fullyIdle") is not False:
        return {"decision": "allow"}
    if payload.get("continuationActive") is True:
        return {"decision": "allow"}
    t_path = str(payload.get("transcriptPath", "")).strip()
    if not t_path:
        return {"decision": "allow"}
    path = Path(t_path)
    if not path.is_file():
        return {"decision": "allow"}
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return {"decision": "allow"}
    active_cmds, active_timers, needs_timer = _inspect_transcript_lines(lines)
    if not active_cmds or active_timers or not needs_timer:
        return {"decision": "allow"}
    target = sorted(needs_timer)[0]
    return {
        "decision": "continue",
        "reason": (
            f"Background task {target} is still running with no active heartbeat timer. "
            f"Call schedule with DurationSeconds={max_sec} and TimerCondition=\"{target}\" before waiting."
        ),
    }


def main() -> int:
    """Dispatch PreToolUse or Stop heartbeat logic."""
    max_sec = read_max_heartbeat_sec()
    payload = read_payload()
    if payload is None:
        print('{"decision": "allow"}')
        return 0
    event = str(payload.get("hookEventName", "PreToolUse"))
    response = handle_stop(payload, max_sec) if event == "Stop" else handle_pre_tool_use(payload, max_sec)
    print(json.dumps(response, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
