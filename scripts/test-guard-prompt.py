#!/usr/bin/env python3
"""Tests for issue-flow/hooks/guard-prompt.py.

    python3 scripts/test-guard-prompt.py

Runs the hook as Claude Code runs it: a subprocess that reads a PermissionRequest
payload on stdin. The hook must refuse the prompt of an issue-flow agent only,
and it must give no answer for each input that it does not understand.
"""

import json
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HOOK = os.path.join(ROOT, "issue-flow", "hooks", "guard-prompt.py")
HOOKS_JSON = os.path.join(ROOT, "issue-flow", "hooks", "hooks.json")
AGENTS = os.path.join(ROOT, "issue-flow", "agents")

failures = []


def run(payload, env=None):
    """Return the parsed hook output, or None when the hook gives no answer."""
    environment = dict(os.environ)
    environment.pop("ISSUE_FLOW_PROMPT_GUARD", None)
    environment.update(env or {})
    result = subprocess.run(
        [sys.executable, HOOK],
        input=payload if isinstance(payload, str) else json.dumps(payload),
        capture_output=True,
        text=True,
        env=environment,
    )
    if result.returncode != 0:
        failures.append(f"hook exited {result.returncode}: {result.stderr.strip()}")
        return None
    if not result.stdout.strip():
        return None
    try:
        return json.loads(result.stdout)
    except json.JSONDecodeError:
        failures.append(f"hook emitted non-JSON: {result.stdout[:120]!r}")
        return None


def request(**fields):
    """Return a PermissionRequest payload with the fields of a background agent."""
    payload = {
        "hook_event_name": "PermissionRequest",
        "session_id": "s",
        "cwd": "/tmp",
        "permission_mode": "bypassPermissions",
        "tool_name": "Bash",
        "tool_input": {"command": "touch x"},
        "agent_id": "a1",
        "agent_type": "issue-flow:issue-worker",
    }
    payload.update(fields)
    return {key: value for key, value in payload.items() if value is not None}


def silent(name, payload, env=None):
    output = run(payload, env)
    if output is not None:
        failures.append(f"{name}: expected no answer, got {output}")


def refused(name, payload, env=None):
    """Return the refusal message, or "" when the hook did not refuse."""
    output = run(payload, env) or {}
    message = output.get("hookSpecificOutput", {}).get("decision", {}).get("message", "")
    # The whole object: a field such as `interrupt` changes what Claude Code does.
    expected = {
        "hookSpecificOutput": {
            "hookEventName": "PermissionRequest",
            "decision": {"behavior": "deny", "message": message},
        }
    }
    if not message or output != expected:
        failures.append(f"{name}: expected a refusal, got {output}")
    return message


# --- each issue-flow agent type ------------------------------------------------
agent_types = sorted(
    f"issue-flow:{entry[:-3]}" for entry in os.listdir(AGENTS) if entry.endswith(".md")
)
for agent_type in agent_types:
    refused(f"{agent_type} is refused", request(agent_type=agent_type))
refused("a tool other than Bash is refused", request(tool_name="Write", tool_input={}))
refused("another permission mode is refused", request(permission_mode="default"))

message = refused("the refusal has a message", request())
for expected in ("background", "scope of the issue", "`blocked`", "exact command", "Do not repeat"):
    if expected not in message:
        failures.append(f"the refusal message should mention {expected!r}: {message}")

# The PM sees a settings gap only when the verdict names the call. An agent can
# continue without it, and the criteria checker has no `blocked` outcome.
if (
    "In each case, name the exact command or tool call in your verdict, also when you "
    "have no `blocked` outcome."
) not in message:
    failures.append(f"the refusal message should ask each agent to name the call: {message}")

# --- callers that keep the usual prompt ---------------------------------------
silent("the main session", request(agent_id=None, agent_type=None))
# Claude Code gives `agent_type` without `agent_id` to a session started with `--agent`.
silent("a main session started with --agent", request(agent_id=None))
silent("an agent of another plugin", request(agent_type="other-plugin:worker"))
silent("a general-purpose child of a worker", request(agent_type="general-purpose"))
silent("a type that only contains the prefix", request(agent_type="x-issue-flow:worker"))
silent("a plugin whose name starts the same", request(agent_type="issue-flow-x:worker"))
silent("an empty agent_id", request(agent_id=""))

# --- a fault gives no answer ---------------------------------------------------
silent("a payload that is not JSON", "not json{")
silent("an empty payload", "")
silent("a payload that is a list", "[1]")
silent("a non-string agent_type", request(agent_type=["issue-flow:issue-worker"]))
silent("a different event", request(hook_event_name="PreToolUse"))

# --- the switch ------------------------------------------------------------------
for value in ("off", "OFF", " 0 ", "false", "no"):
    silent(f"ISSUE_FLOW_PROMPT_GUARD={value!r}", request(), env={"ISSUE_FLOW_PROMPT_GUARD": value})
for value in ("deny", "", "ask"):
    refused(
        f"ISSUE_FLOW_PROMPT_GUARD={value!r}", request(), env={"ISSUE_FLOW_PROMPT_GUARD": value}
    )

# --- the wiring ------------------------------------------------------------------
with open(HOOKS_JSON, encoding="utf-8") as handle:
    entries = json.load(handle)["hooks"].get("PermissionRequest", [])
# The whole entry: a matcher, `async`, `onFailure` or another directory changes the guard.
expected_entries = [
    {
        "hooks": [
            {
                "type": "command",
                "command": 'python3 "${CLAUDE_PLUGIN_ROOT}/hooks/guard-prompt.py"',
                "timeout": 10,
            }
        ]
    }
]
if entries != expected_entries:
    failures.append(f"hooks.json PermissionRequest differs from the expected entry: {entries}")

if failures:
    for failure in failures:
        print(f"FAIL {failure}")
    print(f"\n{len(failures)} failure(s)")
    sys.exit(1)
print("prompt guard: all cases pass")
