#!/usr/bin/env python3
"""Antigravity PreToolUse + Stop hook for continuous 180s background-task heartbeats."""

from __future__ import annotations

import argparse
from collections import deque
from collections.abc import Iterable, Iterator
import json
import os
from pathlib import Path
import re
import sys
from typing import Any

DEFAULT_MAX_HEARTBEAT_SEC = 180

TASK_START_RE = re.compile(r"Tool is running as a background task with task id:\s*([^\s\"'<>]+)")
TASK_TIMER_ONESHOT_RE = re.compile(r"(?m)^Task Description:\s*Timer:")
TASK_CRON_RE = re.compile(r"(?m)^Task Description:\s*Cron:")
TASK_CANCELLED_RE = re.compile(r'Task\s+"([^"\s]+)"\s+cancel+ed\.')
TASK_SENDER_RE = re.compile(r"sender=([^\s\"'<>]+)")
TERMINAL_RESULT_RE = re.compile(r"(?:finished|was cancel+ed|failed) with result:")
STILL_RUNNING_RE = re.compile(r"Background command is still running after")
STEP_TYPE_RE = re.compile(r'"(?:PLANNER_RESPONSE|GENERIC|SYSTEM_MESSAGE)"')

# Stands in for the tool call of a GENERIC step that has no matching call.
UNKNOWN_CALL: dict[str, Any] = {"name": "", "ignored": False, "timer_cond": "never", "kill_target": ""}


def _parse_positive_int(raw: Any) -> int | None:
    """Parse a positive integer (excluding booleans), returning None when invalid."""
    if isinstance(raw, bool):
        return None
    if isinstance(raw, int):
        return raw if raw > 0 else None
    if isinstance(raw, str):
        stripped = raw.strip()
        if not stripped:
            return None
        try:
            val = int(stripped)
        except ValueError:
            return None
        return val if val > 0 else None
    return None


def read_max_heartbeat_sec(argv: list[str] | None = None) -> int:
    """Resolve max heartbeat interval from --max-sec CLI arg, HEARTBEAT_MAX_SEC env, or 180."""
    if argv is not None:
        parser = argparse.ArgumentParser(add_help=False)
        # argparse exits with status 2 on a missing value; const="" makes it an invalid value instead.
        parser.add_argument("--max-sec", dest="max_sec", nargs="?", const="", default=None)
        ns, _ = parser.parse_known_args(argv)
        if ns.max_sec is not None:
            parsed_cli = _parse_positive_int(ns.max_sec)
            return parsed_cli if parsed_cli is not None else DEFAULT_MAX_HEARTBEAT_SEC
    parsed_env = _parse_positive_int(os.environ.get("HEARTBEAT_MAX_SEC", ""))
    return parsed_env if parsed_env is not None else DEFAULT_MAX_HEARTBEAT_SEC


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


def _decode_arg(value: Any) -> Any:
    """Decode JSON-serialized string values found in transcript.jsonl tool_calls args."""
    if not isinstance(value, str):
        return value
    stripped = value.strip()
    if not stripped:
        return value
    if (
        stripped in ("true", "false", "null")
        or (len(stripped) >= 2 and stripped[0] == '"' and stripped[-1] == '"')
        or stripped.lstrip("-").isdigit()
    ):
        try:
            return json.loads(stripped)
        except ValueError:
            return value
    return value


def _text_arg(args: dict[str, Any], key: str) -> str:
    """Return a trimmed string argument, or an empty string when it is missing or not text."""
    value = args.get(key)
    return value.strip() if isinstance(value, str) else ""


def _is_ignored_call(name: str, args: dict[str, Any], timer_cond: str, max_sec: int) -> bool:
    """Tell whether a task needs no heartbeat: a daemon, a cron job or a long unrelated reminder."""
    if args.get("IsDaemon") is True or args.get("CronExpression"):
        return True
    duration = _parse_positive_int(args.get("DurationSeconds")) or 0
    return name == "schedule" and timer_cond == "never" and duration > max_sec


def _parse_tool_call(tc: dict[str, Any], max_sec: int) -> dict[str, Any]:
    """Reduce a PLANNER_RESPONSE tool call to the fields the replay needs."""
    name = str(tc.get("name", ""))
    raw_args = tc.get("args")
    args = {k: _decode_arg(v) for k, v in raw_args.items()} if isinstance(raw_args, dict) else {}
    timer_cond = _text_arg(args, "TimerCondition") or "never"
    is_kill = name == "manage_task" and args.get("Action") == "kill"
    return {
        "name": name,
        "ignored": _is_ignored_call(name, args, timer_cond, max_sec),
        "timer_cond": timer_cond,
        "kill_target": _text_arg(args, "TaskId") if is_kill else "",
    }


class _TranscriptState:
    """Background tasks that are open at the current position of the transcript replay."""

    def __init__(self) -> None:
        self.active_cmds: set[str] = set()
        self.notified_cmds: set[str] = set()
        self.active_timers: dict[str, str] = {}

    def needs_timer(self) -> set[str]:
        """Return running commands past their first wake-up, or nothing while a timer is open."""
        return set() if self.active_timers else set(self.notified_cmds)

    def end_task(self, tid: str) -> None:
        """Remove an ended task and the timers that Antigravity cancels with it."""
        if not tid:
            return
        self.active_cmds.discard(tid)
        self.notified_cmds.discard(tid)
        self.active_timers = {t: c for t, c in self.active_timers.items() if tid not in (t, c)}
        if not self.active_cmds:
            self.active_timers.clear()

    def record_tool_result(self, content: str, call: dict[str, Any]) -> None:
        """Process a GENERIC step: a cancelled task or a new background task."""
        cancelled = TASK_CANCELLED_RE.search(content)
        if cancelled:
            self.end_task(cancelled.group(1))
            return
        started = TASK_START_RE.search(content)
        if not started or call["ignored"] or TASK_CRON_RE.search(content):
            return
        if call["name"] == "schedule" or TASK_TIMER_ONESHOT_RE.search(content):
            self.active_timers[started.group(1)] = call["timer_cond"]
        elif call["name"] in ("run_command", ""):
            self.active_cmds.add(started.group(1))

    def record_message(self, content: str) -> None:
        """Process a SYSTEM_MESSAGE: a task end, a first wake-up or a fired timer."""
        match = TASK_SENDER_RE.search(content)
        if not match:
            return
        sender = match.group(1)
        # A message cancels the timers that wait for its sender or for any message. A timer's own message fires it.
        self.active_timers = {
            t: c for t, c in self.active_timers.items() if t != sender and c not in ("any", sender)
        }
        if TERMINAL_RESULT_RE.search(content):
            self.end_task(sender)
        elif STILL_RUNNING_RE.search(content) and sender in self.active_cmds:
            self.notified_cmds.add(sender)


def _iter_steps(lines: Iterable[str]) -> Iterator[dict[str, Any]]:
    """Yield the transcript steps that matter, skipping other lines before the JSON parse."""
    for raw_line in lines:
        if not STEP_TYPE_RE.search(raw_line):
            continue
        try:
            step = json.loads(raw_line)
        except ValueError:
            continue
        if isinstance(step, dict):
            yield step


def _parse_tool_calls(step: dict[str, Any], max_sec: int) -> deque[dict[str, Any]]:
    """Return the parsed tool calls of a PLANNER_RESPONSE in call order."""
    tool_calls = step.get("tool_calls")
    if not isinstance(tool_calls, list):
        return deque()
    return deque(_parse_tool_call(tc, max_sec) for tc in tool_calls if isinstance(tc, dict))


def _inspect_transcript_lines(
    lines: Iterable[str],
    max_sec: int = DEFAULT_MAX_HEARTBEAT_SEC,
) -> tuple[set[str], set[str], set[str]]:
    """Stream transcript JSONL lines and return (active_cmds, active_timer_ids, needs_timer)."""
    state = _TranscriptState()
    pending: deque[dict[str, Any]] = deque()
    for step in _iter_steps(lines):
        kind = step.get("type")
        content = str(step.get("content", ""))
        if kind == "PLANNER_RESPONSE":
            pending = _parse_tool_calls(step, max_sec)
            for call in pending:
                state.end_task(call["kill_target"])
        elif kind == "GENERIC":
            state.record_tool_result(content, pending.popleft() if pending else UNKNOWN_CALL)
        elif kind == "SYSTEM_MESSAGE":
            state.record_message(content)
    return state.active_cmds, set(state.active_timers), state.needs_timer()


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
        with path.open(encoding="utf-8", errors="replace") as handle:
            _, _, needs_timer = _inspect_transcript_lines(handle, max_sec)
    except OSError:
        return {"decision": "allow"}
    if not needs_timer:
        return {"decision": "allow"}
    target = min(needs_timer)
    return {
        "decision": "continue",
        "reason": (
            f"Background task {target} is still running with no active heartbeat timer. "
            f"Call schedule with DurationSeconds={max_sec} and TimerCondition=\"{target}\" before waiting."
        ),
    }


def main(argv: list[str] | None = None) -> int:
    """Dispatch PreToolUse or Stop heartbeat logic."""
    max_sec = read_max_heartbeat_sec(sys.argv[1:] if argv is None else argv)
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
