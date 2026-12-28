#!/usr/bin/env python3
"""PermissionRequest guard: refuse a permission prompt of an issue-flow agent.

Wired by `issue-flow/hooks/hooks.json` with no matcher, so it sees each tool. It
reads the PermissionRequest payload on stdin. When the caller is an issue-flow
agent, it returns a `deny` decision whose message gives the permitted next steps.

A worker and a checker run in the background. Their prompts come in the main
session, but usually nobody looks at that moment. In `bypassPermissions` mode,
Claude Code still asks about some commands, for example a dangerous `rm`. A
background agent then waits until a person finds the prompt.

The hook refuses only when the payload has `agent_id` and an `agent_type` that
starts with `issue-flow:`. A main session started with `--agent` has
`agent_type` but no `agent_id`, so it keeps its prompts
(https://code.claude.com/docs/en/hooks, common input fields).

A child that a worker starts with another type, for example `general-purpose`, is
not covered: its payload does not name the parent.

Each other input, and each internal fault, gets no output. The usual prompt then
comes, so a fault of this hook never changes what Claude Code permits.

`ISSUE_FLOW_PROMPT_GUARD` selects the behavior: `deny` (default) or `off`. A hook
reads the environment of the session start, so set it in `.claude/settings.json`
and start a new session:

    { "env": { "ISSUE_FLOW_PROMPT_GUARD": "off" } }
"""

import json
import os
import sys

MESSAGE = (
    "issue-flow prompt guard: usually nobody looks when a background agent has a "
    "permission prompt, so issue-flow refused this one. Do not repeat the call, and do "
    "not hide the same operation from the permission check. If the work in the scope of the issue "
    "does not need it, continue with work that needs no permission. If the work needs "
    "it, return `blocked` with the exact command or tool call. An agent with no "
    "`blocked` outcome names the exact command in its verdict."
)


def main():
    if os.environ.get("ISSUE_FLOW_PROMPT_GUARD", "").strip().lower() in {"off", "0", "false", "no"}:
        return
    try:
        payload = json.load(sys.stdin)
        refuse = (
            payload["hook_event_name"] == "PermissionRequest"
            and bool(payload["agent_id"])
            and payload["agent_type"].startswith("issue-flow:")
        )
    except Exception:  # no answer on a fault, see the module docstring
        return
    if not refuse:
        return
    json.dump(
        {
            "hookSpecificOutput": {
                "hookEventName": "PermissionRequest",
                "decision": {"behavior": "deny", "message": MESSAGE},
            }
        },
        sys.stdout,
    )


if __name__ == "__main__":
    main()
