# antigravity-cache-fix

[Türkçe](README.tr.md)

A `PreToolUse` and `Stop` hook for Google Antigravity. While a command runs in the background, the hook wakes the session every `180` seconds until the command finishes, so the prompt cache stays warm. It needs no rule in `AGENTS.md`.

## Why This Exists

Community reports describe a short prompt cache TTL of about 5 minutes in Antigravity sessions. When a test suite, build, lint run or deployment runs past that window without waking the session, the next call sends the full conversation again on a cold cache.

## How It Works

The hook works in two layers, because `NotificationTimeoutSeconds` fires only once per command and Antigravity has no built-in repeating interval.

1. **`PreToolUse` sets the first wake-up.** The hook sets `NotificationTimeoutSeconds` to `180` on `run_command` calls when the value is missing, invalid or longer than the interval. It does not change a shorter valid value.
2. **`Stop` sets every later wake-up.** When the agent is about to stop, the hook reads the transcript. If a command is still running, its last wake-up has fired and no timer is open, the hook asks the agent to call `schedule(DurationSeconds=180, TimerCondition="<task-id>")`. This repeats until the command finishes.

```mermaid
flowchart TD
    Start(["Agent calls run_command"]) --> PreHook["PreToolUse hook"]

    subgraph Layer1["Layer 1: PreToolUse (first wake-up)"]
        PreHook --> IsDaemon{"IsDaemon: true or valid timeout ≤ 180s?"}
        IsDaemon -->|Yes| PreAllow["allow (leave unchanged)"]
        IsDaemon -->|No| PreOverwrite["allow + overwrite: NotificationTimeoutSeconds = 180"]
    end

    PreAllow --> BgRun["Command runs in background"]
    PreOverwrite --> BgRun

    BgRun --> FastFinish{"Finishes within 180s?"}
    FastFinish -->|Yes| Done(["Command finishes, no extra wake-up"])
    FastFinish -->|No| FirstWake["180s wake-up fires (cache stays warm)"]
    FirstWake --> AgentStops["Agent finishes turn → Stop hook"]

    subgraph Layer2["Layer 2: Stop (later wake-ups)"]
        AgentStops --> Guards{"NO_TOOL_CALL, fullyIdle: false, continuationActive ≠ true?"}
        Guards -->|No| StopAllow1["allow (stop normally)"]
        Guards -->|Yes| Replay["Replay transcript.jsonl (active commands, wake-ups, open timers)"]
        Replay --> NeedTimer{"Notified command still running and no open timer?"}
        NeedTimer -->|No| StopAllow2["allow (stop normally)"]
        NeedTimer -->|Yes| AskSchedule["continue: ask agent to call schedule(180s, TimerCondition=task-id)"]
    end

    AskSchedule --> ScheduleTimer["Agent sets 180s timer and stops"]
    ScheduleTimer --> WaitOutcome{"What happens first?"}
    WaitOutcome -->|"Command finishes"| CancelTimer(["TimerCondition cancels timer → Done"])
    WaitOutcome -->|"180s timer fires"| NextWake["Session wakes (cache stays warm)"]
    NextWake --> AgentStops
```

What this means in practice:

- Commands that finish within `180` seconds cause no extra wake-up.
- When several commands run together, one timer covers all of them. If the command that the timer waits for finishes first, the hook asks for a new timer as soon as another command needs one.
- Daemon calls (`IsDaemon: true`), such as dev servers, and cancelled commands get no heartbeat.
- The session is not woken while it only waits for your input (`fullyIdle: true`), so no quota is wasted.
- The hook does not sleep or poll, and it asks at most once per stop, so it cannot cause an endless loop.

## Installation

You need Python 3.10 or later. The hook has no other dependencies.

Use only one of the two options. With both, the hook is registered twice.

### Option 1: Antigravity Plugin (Recommended)

Clone the repository into your Antigravity plugins directory. You do not have to edit `~/.gemini/config/hooks.json`, and you can turn the plugin on or off under **Customizations → Plugins**.

**macOS / Linux:**

```bash
git clone https://github.com/KilimcininKorOglu/antigravity-cache-fix.git ~/.gemini/config/plugins/antigravity-cache-fix
```

**Windows (PowerShell):**

```powershell
git clone https://github.com/KilimcininKorOglu/antigravity-cache-fix.git "$env:USERPROFILE\.gemini\config\plugins\antigravity-cache-fix"
```

To update, run `git pull` in that directory.

### Option 2: Manual Installation

1. Copy `heartbeat_hook.py` into your Antigravity hooks directory:

```bash
mkdir -p ~/.gemini/config/hooks
cp heartbeat_hook.py ~/.gemini/config/hooks/heartbeat_hook.py
```

2. Add the `PreToolUse` and `Stop` entries to `~/.gemini/config/hooks.json`:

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

To update, copy the new `heartbeat_hook.py` over the old one.

## Configuration

The default interval is `180` seconds. An invalid value also gives `180`.

| Option              | Meaning                                                                                 |
|---------------------|-----------------------------------------------------------------------------------------|
| `--max-sec <sec>`   | Interval in seconds. Works on every operating system and overrides `HEARTBEAT_MAX_SEC`. |
| `HEARTBEAT_MAX_SEC` | The same interval as an environment variable.                                           |

Add the flag to both the `PreToolUse` and the `Stop` command, so that both layers use the same interval.

Plugin, in the `hooks.json` file of the cloned directory:

```json
"command": "[ -d / ] && python3 ./heartbeat_hook.py --max-sec 150 || python ./heartbeat_hook.py --max-sec 150"
```

Manual installation, in `~/.gemini/config/hooks.json`:

```json
"command": "python3 ~/.gemini/config/hooks/heartbeat_hook.py --max-sec 150"
```

> **Windows, manual installation:** Antigravity runs hook commands with `cmd /c`. Use `python` instead of `python3`, because `python3` often starts the Microsoft Store stub (`exit code 9009`). Set the interval with `--max-sec`, because the inline form `HEARTBEAT_MAX_SEC=150 ...` does not work in `cmd`. The plugin selects the correct Python command itself.

## Verification

In the Antigravity CLI, `/hooks` lists the active hooks.

To test the script itself, run these commands in the directory that contains `heartbeat_hook.py`.

A command with a timeout above the interval:

```bash
printf '%s' '{"hookEventName":"PreToolUse","toolCall":{"args":{"CommandLine":"make gate","NotificationTimeoutSeconds":300}}}' \
  | python3 heartbeat_hook.py
```

Expected output:

```json
{"decision": "allow", "overwrite": {"NotificationTimeoutSeconds": 180}}
```

A daemon call:

```bash
printf '%s' '{"hookEventName":"PreToolUse","toolCall":{"args":{"CommandLine":"npm run dev","IsDaemon":true}}}' \
  | python3 heartbeat_hook.py
```

Expected output:

```json
{"decision": "allow"}
```

In a session, Antigravity adds this line to the output of each command that the hook changed:

```text
A pre-tool hook changed the arguments of this tool call before it ran. Changed: NotificationTimeoutSeconds.
```

## Development

The tests need only Python. CI runs them on Linux, macOS and Windows, and also rejects functions with a cyclomatic complexity above 10.

```bash
python3 -m unittest discover -s tests
lizard -C 10 -w heartbeat_hook.py tests
```

## License

MIT. See [LICENSE](LICENSE).
