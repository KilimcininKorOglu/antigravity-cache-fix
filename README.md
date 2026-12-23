# antigravity-cache-fix

[Türkçe](README.tr.md)

A minimal `PreToolUse` + `Stop` hook for Google Antigravity that keeps background commands waking every `180` seconds until they finish, without relying on `AGENTS.md`.

## Why This Exists

Community reports describe a short (around 5-minute) prompt cache TTL in Antigravity sessions. When a test suite, build, lint run, or deployment runs in the background past that window without waking the session, the next call resends the full conversation on a cold cache.

## How It Works (Two Layers, Any Command Duration)

1. **`PreToolUse` (`run_command`)**: Uses Antigravity's `overwrite` contract to inject `NotificationTimeoutSeconds: 180` whenever it is missing, invalid, or above `HEARTBEAT_MAX_SEC`. Daemon calls (`IsDaemon: true`) and valid `1..HEARTBEAT_MAX_SEC` values are left untouched.
2. **`Stop` (no sleeping, no polling loop)**: Because `NotificationTimeoutSeconds` only fires once per command, Antigravity does not offer a built-in repeating interval. When a background task is still running (`fullyIdle: false`) and its previous heartbeat has already fired with no active `schedule` timer in `transcriptPath`, the `Stop` hook returns `decision: "continue"` once and instructs the agent to call `schedule(DurationSeconds=180, TimerCondition="<task-id>")`.
   - Short commands that finish before `180` seconds never trigger a heartbeat.
   - Idle turns (`fullyIdle: true`) are never pinged, avoiding wasted quota while waiting for user input.
   - Commands running 20 minutes or longer chain a fresh 180-second timer every 3 minutes until completion. When the task finishes, `TimerCondition` cancels the open timer.
   - `continuationActive: true` prevents loops if the agent still stops.

## Installation

### Option 1: Install as an Antigravity Plugin (Recommended)

Clone the repository directly into your Antigravity plugins directory — no manual editing of global `~/.gemini/config/hooks.json` required, and you can toggle it live from **Customizations → Plugins**:

**macOS / Linux:**
```bash
git clone https://github.com/KilimcininKorOglu/antigravity-cache-fix.git ~/.gemini/config/plugins/antigravity-cache-fix
```

**Windows (PowerShell):**
```powershell
git clone https://github.com/KilimcininKorOglu/antigravity-cache-fix.git "$env:USERPROFILE\.gemini\config\plugins\antigravity-cache-fix"
```

### Option 2: Manual Installation

1. Copy `heartbeat_hook.py` into your Antigravity hooks directory:

```bash
mkdir -p ~/.gemini/config/hooks
cp heartbeat_hook.py ~/.gemini/config/hooks/heartbeat_hook.py
chmod +x ~/.gemini/config/hooks/heartbeat_hook.py
```

2. Add both `PreToolUse` and `Stop` entries to `~/.gemini/config/hooks.json`:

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
    ],
    "Stop": [
      {
        "type": "command",
        "command": "python3 ~/.gemini/config/hooks/heartbeat_hook.py",
        "timeout": 10
      }
    ]
  }
}
```

## Configuration

| Option / Variable   | Default | Meaning                                                                                              |
|---------------------|---------|------------------------------------------------------------------------------------------------------|
| `--max-sec <sec>`   | `180`   | Preferred cross-platform CLI flag (overrides `HEARTBEAT_MAX_SEC`). Invalid values fall back to `180`. |
| `HEARTBEAT_MAX_SEC` | `180`   | Heartbeat interval in seconds (positive integer). Invalid or non-positive values fall back to `180`. |

To customize the limit in `~/.gemini/config/hooks.json` (recommended cross-platform form):

```json
"command": "python3 ~/.gemini/config/hooks/heartbeat_hook.py --max-sec 150"
```

> **Windows note:** Antigravity runs hook commands via `cmd /c` on Windows, where inline `HEARTBEAT_MAX_SEC=150 ...` fails and `python3` often resolves to the Microsoft Store stub (`exit code 9009`). Use `python` instead of `python3` and pass `--max-sec 150` as a CLI flag.

## Verification

`PreToolUse` check:

```bash
printf '%s' '{"hookEventName":"PreToolUse","toolCall":{"args":{"CommandLine":"make gate","NotificationTimeoutSeconds":300}}}' \
  | python3 ~/.gemini/config/hooks/heartbeat_hook.py
```

Expected output:

```json
{"decision": "allow", "overwrite": {"NotificationTimeoutSeconds": 180}}
```

Daemon call check:

```bash
printf '%s' '{"hookEventName":"PreToolUse","toolCall":{"args":{"CommandLine":"npm run dev","IsDaemon":true}}}' \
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

## License

MIT. See [LICENSE](LICENSE).
