# antigravity-cache-fix

[Türkçe](README.tr.md)

A minimal `PreToolUse` hook for Google Antigravity that automatically injects `NotificationTimeoutSeconds: 180` into non-daemon `run_command` tool calls whenever the field is missing, invalid, or higher than the configured limit.

## Why This Exists

Community reports describe a short (around 5-minute) prompt cache TTL in Antigravity sessions. When a test suite, build, lint run, or deployment executes in the background longer than the cache TTL with no wake-up notification, the next model call pays for a cold cache resend of the full conversation context.

Using Antigravity's `PreToolUse` `overwrite` contract, this hook guarantees a periodic wake-up heartbeat (default `180` seconds) without relying on the model remembering to pass `NotificationTimeoutSeconds` manually.

Note: Commands that finish before the timeout never fire an extra notification. Only commands still running after `180` seconds trigger a wake-up.

## What It Does

- Inspects every `run_command` call before execution.
- Leaves daemon calls (`IsDaemon: true`) untouched.
- Leaves valid timeouts within `1..HEARTBEAT_MAX_SEC` untouched.
- Rewrites missing, zero, negative, boolean, non-integer, or oversized (`> HEARTBEAT_MAX_SEC`) `NotificationTimeoutSeconds` values to `HEARTBEAT_MAX_SEC` (default `180`).
- Fails open with `{"decision": "allow"}` on empty or malformed JSON input.
- Requires only Python 3 standard library.

## Important Limitation

`NotificationTimeoutSeconds` fires once per `run_command`. For commands that run longer than 6 minutes, pair this hook with an instruction in your `AGENTS.md` telling the agent to check progress and schedule a follow-up timer (`schedule` with `DurationSeconds: 180` and `TimerCondition: "<task-id>"`) when a heartbeat notification arrives.

Do **not** schedule idle wake-ups after a turn finishes while waiting for the user. Pinging every 180 seconds during idle time consumes unnecessary API calls and quota.

## Installation

1. Copy `heartbeat_hook.py` into your Antigravity hooks directory:

```bash
mkdir -p ~/.gemini/config/hooks
cp heartbeat_hook.py ~/.gemini/config/hooks/heartbeat_hook.py
chmod +x ~/.gemini/config/hooks/heartbeat_hook.py
```

2. Add the hook entry to `~/.gemini/config/hooks.json`:

```json
{
  "cache-heartbeat": {
    "PreToolUse": [
      {
        "matcher": "run_command",
        "hooks": [
          {
            "type": "command",
            "command": "python3 ~/.gemini/config/hooks/heartbeat_hook.py",
            "timeout": 5
          }
        ]
      }
    ]
  }
}
```

3. Optional: add this section near the top of `~/.gemini/AGENTS.md` for commands that exceed 6 minutes:

```markdown
## Prompt Cache Heartbeat

- When running any long command, test suite, build, or deployment in the background, keep `NotificationTimeoutSeconds: 180`.
- If the command is still running after the 180-second notification fires, check progress once and set a follow-up `schedule` timer (`DurationSeconds: 180`, `TimerCondition: "<task-id>"`) until it finishes. Never use a shell `sleep` command as a timer.
```

## Configuration

| Environment variable | Default | Meaning                                                                                                                   |
|----------------------|---------|---------------------------------------------------------------------------------------------------------------------------|
| `HEARTBEAT_MAX_SEC`  | `180`   | Maximum allowed `NotificationTimeoutSeconds` value (positive integer). Invalid or non-positive values fall back to `180`. |

To customize the limit in `~/.gemini/config/hooks.json`:

```json
"command": "HEARTBEAT_MAX_SEC=150 python3 ~/.gemini/config/hooks/heartbeat_hook.py"
```

## Verification

Run this check locally:

```bash
printf '%s' '{"toolCall":{"args":{"CommandLine":"make gate","NotificationTimeoutSeconds":300}}}' \
  | python3 ~/.gemini/config/hooks/heartbeat_hook.py
```

Expected output:

```json
{"decision": "allow", "overwrite": {"NotificationTimeoutSeconds": 180}}
```

Daemon call check:

```bash
printf '%s' '{"toolCall":{"args":{"CommandLine":"npm run dev","IsDaemon":true}}}' \
  | python3 ~/.gemini/config/hooks/heartbeat_hook.py
```

Expected output:

```json
{"decision": "allow"}
```

When active inside Antigravity, rewritten calls show this prefix in the tool output:

```text
A pre-tool hook changed the arguments of this tool call before it ran. Changed: NotificationTimeoutSeconds.
```

## Merging Into an Existing `PreToolUse` Hook

If you already run a `PreToolUse` Python script for `run_command`, copy `read_max_heartbeat_sec()` and `heartbeat_overwrite()` into it and attach `"overwrite"` only when returning `"decision": "allow"`.

## License

MIT. See [LICENSE](LICENSE).
