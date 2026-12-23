#!/usr/bin/env python3
"""Antigravity PreToolUse + Stop hook for continuous 180s background-task heartbeats."""

from __future__ import annotations

import argparse
from collections import deque
from collections.abc import Iterable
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


def _discard_task(
    tid: str,
    active_cmds: set[str],
    notified_cmds: set[str],
    active_timers: dict[str, str],
    needs_timer: set[str],
) -> None:
    """Remove a terminated/killed task and any timers conditioned on it."""
    if not tid:
        return
    active_cmds.discard(tid)
    notified_cmds.discard(tid)
    active_timers.pop(tid, None)
    needs_timer.discard(tid)
    for t_id, cond in list(active_timers.items()):
        if cond == tid:
            del active_timers[t_id]
    if not active_cmds:
        active_timers.clear()
        needs_timer.clear()
    elif not active_timers and (active_cmds & notified_cmds):
        needs_timer.update(active_cmds & notified_cmds)


def _extract_tool_meta(
    tc: dict[str, Any],
    max_sec: int,
    active_cmds: set[str],
    notified_cmds: set[str],
    active_timers: dict[str, str],
    needs_timer: set[str],
) -> dict[str, Any]:
    """Parse a single tool_call entry from PLANNER_RESPONSE and apply side effects like kill."""
    name = str(tc.get("name", ""))
    raw_args = tc.get("args")
    args = raw_args if isinstance(raw_args, dict) else {}
    decoded = {k: _decode_arg(v) for k, v in args.items()}

    if name == "manage_task" and decoded.get("Action") == "kill":
        target = decoded.get("TaskId")
        if isinstance(target, str):
            _discard_task(target.strip(), active_cmds, notified_cmds, active_timers, needs_timer)

    is_daemon = decoded.get("IsDaemon") is True
    is_cron = bool(decoded.get("CronExpression"))
    cond_raw = decoded.get("TimerCondition")
    timer_cond = cond_raw.strip() if isinstance(cond_raw, str) and cond_raw.strip() else "never"
    duration = _parse_positive_int(decoded.get("DurationSeconds"))
    is_long_unrelated_timer = (
        name == "schedule"
        and duration is not None
        and duration > max_sec
        and timer_cond == "never"
    )
    return {
        "name": name,
        "is_daemon": is_daemon,
        "is_cron": is_cron,
        "is_long_unrelated_timer": is_long_unrelated_timer,
        "timer_cond": timer_cond,
    }


def _record_generic_step(
    content: str,
    tc_meta: dict[str, Any] | None,
    active_cmds: set[str],
    notified_cmds: set[str],
    active_timers: dict[str, str],
    needs_timer: set[str],
) -> None:
    """Process a GENERIC step (task cancellation or newly backgrounded task/timer)."""
    cancel_m = TASK_CANCELLED_RE.search(content)
    if cancel_m:
        _discard_task(cancel_m.group(1), active_cmds, notified_cmds, active_timers, needs_timer)
        return

    match = TASK_START_RE.search(content)
    if not match:
        return
    tid = match.group(1)

    if TASK_CRON_RE.search(content):
        return
    if tc_meta is not None and (
        tc_meta["is_daemon"] or tc_meta["is_cron"] or tc_meta["is_long_unrelated_timer"]
    ):
        return

    tool_name = tc_meta["name"] if tc_meta is not None else ""
    is_timer = bool(TASK_TIMER_ONESHOT_RE.search(content)) or tool_name == "schedule"
    if is_timer:
        cond = tc_meta["timer_cond"] if tc_meta is not None else "never"
        active_timers[tid] = cond
        needs_timer.clear()
        return

    if tool_name in ("run_command", ""):
        active_cmds.add(tid)


def _record_system_event(
    content: str,
    active_cmds: set[str],
    notified_cmds: set[str],
    active_timers: dict[str, str],
    needs_timer: set[str],
) -> None:
    """Update active commands/timers from a SYSTEM_MESSAGE delivery."""
    sender_m = TASK_SENDER_RE.search(content)
    sender = sender_m.group(1) if sender_m else ""

    # Any incoming message cancels open timers with TimerCondition="any" or matching sender.
    if sender:
        for t_id, cond in list(active_timers.items()):
            if t_id != sender and cond in ("any", sender):
                del active_timers[t_id]

    if TERMINAL_RESULT_RE.search(content):
        _discard_task(sender, active_cmds, notified_cmds, active_timers, needs_timer)
        return

    if STILL_RUNNING_RE.search(content) and sender in active_cmds:
        notified_cmds.add(sender)
        needs_timer.add(sender)
        return

    if sender in active_timers:
        del active_timers[sender]
        needs_timer.update(active_cmds & notified_cmds)
    elif not active_timers and (active_cmds & notified_cmds):
        needs_timer.update(active_cmds & notified_cmds)


def _inspect_transcript_lines(
    lines: Iterable[str],
    max_sec: int = DEFAULT_MAX_HEARTBEAT_SEC,
) -> tuple[set[str], set[str], set[str]]:
    """Stream transcript JSONL lines and return (active_cmds, active_timer_ids, needs_timer)."""
    active_cmds: set[str] = set()
    notified_cmds: set[str] = set()
    active_timers: dict[str, str] = {}
    needs_timer: set[str] = set()
    pending_tools: deque[dict[str, Any]] = deque()

    for raw_line in lines:
        if (
            '"PLANNER_RESPONSE"' not in raw_line
            and '"GENERIC"' not in raw_line
            and '"SYSTEM_MESSAGE"' not in raw_line
        ):
            continue
        try:
            obj = json.loads(raw_line)
        except ValueError:
            continue
        if not isinstance(obj, dict):
            continue
        kind = obj.get("type")
        if kind == "PLANNER_RESPONSE":
            tcs = obj.get("tool_calls")
            pending_tools.clear()
            if isinstance(tcs, list):
                for tc in tcs:
                    if isinstance(tc, dict):
                        pending_tools.append(
                            _extract_tool_meta(
                                tc, max_sec, active_cmds, notified_cmds, active_timers, needs_timer
                            )
                        )
        elif kind == "GENERIC":
            tc_meta = pending_tools.popleft() if pending_tools else None
            _record_generic_step(
                str(obj.get("content", "")),
                tc_meta,
                active_cmds,
                notified_cmds,
                active_timers,
                needs_timer,
            )
        elif kind == "SYSTEM_MESSAGE":
            _record_system_event(
                str(obj.get("content", "")),
                active_cmds,
                notified_cmds,
                active_timers,
                needs_timer,
            )
    return active_cmds, set(active_timers.keys()), needs_timer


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
            active_cmds, active_timers, needs_timer = _inspect_transcript_lines(handle, max_sec)
    except OSError:
        return {"decision": "allow"}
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
