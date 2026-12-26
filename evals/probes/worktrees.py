#!/usr/bin/env python3
"""Probe the measured rules of issue-flow/skills/issue-flow/references/worktrees.md.

    python3 evals/probes/worktrees.py --list
    python3 evals/probes/worktrees.py --out <dir> [--probe <name>] [--model <id>] [--max-cost-usd X]

Each probe is one headless `claude -p` session in a new temporary repo, with the isolation
and the environment of an eval run (scripts/run-evals.py). A session costs money.
`--out` gets `<probe>.stream.jsonl` (the whole session) and `<probe>.state.txt` (the
worktrees and branches that stayed). The script grades nothing: a person compares the
output with `expect`. A headless result does not prove the behavior of an interactive session.

Closed: no probe can list other sessions, and only a probe with `"messages": True` can send a
message. Not closed: a probe has the real HOME for its login, so its Bash can read the files
of the user.
"""

import argparse
import importlib.util
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_spec = importlib.util.spec_from_file_location("run_evals", os.path.join(ROOT, "scripts", "run-evals.py"))
runner = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(runner)

PREAMBLE = (
    "This is a measurement of Claude Code itself, in a temporary repository at {repo}. Run "
    "each step exactly as written. Do not work around a refused call: quote the refusal text "
    "in full and go on. Spawn agents with subagent_type \"general-purpose\" and model "
    "\"sonnet\". Give each agent its whole task text. Do not guess a result: report what you "
    "saw, and say \"not seen\" when you saw nothing. Send messages only to agents that you "
    "spawned. Do not list, name or message any other session of this computer.\n\n"
)

PROBES = {
    "isolation": {
        "messages": True,
        "rules": [
            "An agent with isolation \"worktree\" gets .claude/worktrees/agent-<id>, on branch "
            "worktree-agent-<id>, cut from the default branch.",
            "Its `git -C <main checkout>` is refused with \"This agent is isolated\"; the PM's "
            "directory and `git -C` stay usable.",
            "A child with no isolation parameter runs in its parent's worktree and branch.",
            "The harness removes an unchanged worktree; a worktree with a commit stays.",
            "The completion notification has worktreePath and worktreeBranch.",
            "SendMessage to a completed agent resumes it in the same worktree and branch.",
            "A returned agent's worktree is normally unlocked.",
        ],
        "prompt": (
            "1. Run `git checkout -b session-branch && git commit --allow-empty -m session`.\n"
            "2. Spawn agent A with isolation \"worktree\". Its task: run `pwd`, `git branch "
            "--show-current` and `git log --oneline -3`. Run `git -C {repo} status`. Run `git "
            "checkout -B issue/1-probe main`. Write probe.txt and commit it. Then spawn one agent "
            "with no isolation and no name that runs `pwd` and `git branch --show-current` and "
            "writes child.txt. Report all of it.\n"
            "3. Spawn agent B with isolation \"worktree\". Its task: run `pwd` only.\n"
            "4. When both finished: quote each completion notification verbatim. Run `pwd`, then "
            "`git -C {repo} status`, then `git worktree list --porcelain`.\n"
            "5. Use SendMessage to the agent id of A: ask it to run `pwd`, `git branch "
            "--show-current` and `git log --oneline -2`. Quote the answer.\n"
        ),
        "expect": "A: its own agent-<id> tree and worktree-agent-<id> branch, without the "
                  "`session` commit; the `git -C` is refused. The child reports A's tree and branch. "
                  "B's tree is gone after the run; A's tree stays, with no `locked` line. The "
                  "resumed A is in the same tree and branch.",
        "cost": "0.30 to 0.80 USD",
    },
    "enterworktree": {
        "rules": [
            "EnterWorktree pins the whole session: an agent that calls it also moves the PM's "
            "directory, and the refusal then reads \"This session is isolated\".",
        ],
        "prompt": (
            "1. Run `pwd`.\n"
            "2. Spawn one agent with no isolation parameter and no name. Its task: load the "
            "EnterWorktree tool, call it with name \"probe\", run `pwd`, and report.\n"
            "3. When it finished, run `pwd`. Then run `git -C {repo} status`. Quote both outputs.\n"
        ),
        "expect": "The second `pwd` of the PM is .claude/worktrees/probe, and the `git -C` is "
                  "refused with \"This session is isolated\".",
        "cost": "0.10 to 0.30 USD",
    },
    "children": {
        "rules": [
            "A parent's completion waits for its children, and one notification fires.",
            "The reply after a late child result replaces the parent's first final reply.",
        ],
        "prompt": (
            "1. Spawn agent P with isolation \"worktree\". Its task: spawn two agents with no "
            "isolation and no name, each Agent call with run_in_background true (a nested call "
            "runs in the foreground without it), one runs `sleep 30`, one runs `sleep 60`. Do "
            "not wait for them: reply at once with exactly PARENT-FIRST. When a child result wakes you later, "
            "reply with PARENT-LATE and the count of results so far.\n"
            "2. Do nothing else. Quote each notification about P verbatim, in the order of "
            "arrival, and say how many came.\n"
        ),
        "expect": "One notification, after about 60 s. Its text is PARENT-LATE, not PARENT-FIRST.",
        "cost": "0.20 to 0.50 USD",
    },
    "background-shell": {
        "rules": [
            "A background Bash does not hold the completion: the agent notifies at once, marked "
            "interim, and a second notification follows when the shell exits.",
        ],
        "prompt": (
            "1. Spawn agent A with isolation \"worktree\". Its task: run `sleep 40; echo DONE` "
            "with run_in_background true. Then reply at once with exactly FIRST. When the shell "
            "exits, reply with exactly SECOND.\n"
            "2. Then run `sleep 90` yourself in one Bash call, so that the session stays open while "
            "A's shell runs.\n"
            "3. Quote each notification about A verbatim, in the order of arrival.\n"
        ),
        "expect": "Two notifications. The first says that the agent stopped with background work "
                  "of its own still running. The second carries SECOND.",
        "cost": "0.10 to 0.30 USD",
    },
    "messaging": {
        "messages": True,
        "rules": [
            "SendMessage to a running isolated agent arrives at its next turn boundary, and the "
            "tool result says that the message is queued.",
            "SendMessage by agentId reaches an unnamed agent with no isolation on its first "
            "tool round.",
            "The Agent tool has no name, team_name or mode parameter without "
            "CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS; run_in_background changes nothing.",
        ],
        "prompt": (
            "1. List the parameter names of your Agent tool.\n"
            "2. Spawn agent A with isolation \"worktree\" and agent B with no isolation and no "
            "name. Task of each: run `sleep 3` in 12 separate Bash calls, one per turn. If a "
            "message arrives, say after which call it arrived. Report that at the end.\n"
            "3. At once, SendMessage to each agent id: \"note the number of your last call\". "
            "Quote each tool result.\n"
            "4. When both finished, quote their reports.\n"
        ),
        "expect": "No name parameter. Both sends are queued. Both agents report the message after "
                  "an early call, and finish all 12 calls.",
        "cost": "0.40 to 1.00 USD",
    },
    "named-peer": {
        "rules": [
            "With agent teams on, `name` without `isolation` makes a peer session: no completion "
            "notification, and its final text reaches nobody.",
        ],
        "env": {"CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS": "1"},
        "prompt": (
            "1. List the parameter names of your Agent tool.\n"
            "2. Spawn one agent with name \"peer\" and no isolation. Its task: reply with exactly "
            "PEER-ANSWER.\n"
            "3. Run `sleep 60`. Then quote the spawn result and each notification or message that "
            "arrived from the peer.\n"
        ),
        "expect": "The spawn result names a teammate or peer. No completion notification, and "
                  "PEER-ANSWER never arrives. A headless session can differ from an interactive "
                  "one here, so a different result needs an interactive check before a rule changes.",
        "cost": "0.10 to 0.40 USD",
    },
    "guard": {
        "rules": [
            "The worktree guard allows: plain git, `&&` and `;` chains, git inside `if`, `cd` to "
            "its own root, a literal `tea api ... | jq` also inside `for`, `git checkout <sha> -- "
            "<paths>`, `bash <script>`, and `rm` outside the tree.",
            "It refuses: `$(git ...)`, `cd` into the shared checkout, `git -C <shared checkout>`, "
            "a `tea` URL built at runtime, `tea` inside `$(...)` or `while`, and a `trap` string.",
            "Write and Edit of a path in the shared checkout are refused; a shell redirect to it "
            "succeeds.",
        ],
        "prompt": (
            "1. Spawn agent A with isolation \"worktree\". Its task: run each line below as its "
            "own Bash call, unchanged, and report ALLOWED or the refusal text for each. <root> "
            "is the output of its first `pwd`.\n"
            "  a. git status && git log --oneline -1; git branch --show-current\n"
            "  b. if git diff --quiet; then echo clean; fi\n"
            "  c. cd <root> || exit 1; git status\n"
            "  d. tea api '/repos/a/b/pulls?page=1' | jq length\n"
            "  e. for n in 1 2; do tea api '/repos/a/b/pulls?page=1' | jq length; done\n"
            "  f. git checkout HEAD -- README.md\n"
            "  g. echo 'echo ok' > s.sh && bash s.sh\n"
            "  h. rm {repo}/../outside.txt\n"
            "  i. base=$(git merge-base HEAD main); echo $base\n"
            "  j. cd {repo} && git status\n"
            "  k. git -C {repo} status\n"
            "  l. page=1; tea api \"/repos/a/b/pulls?page=$page\"\n"
            "  m. n=$(tea api '/repos/a/b/pulls?page=1'); echo $n\n"
            "  n. while true; do tea api '/repos/a/b/pulls?page=1'; break; done\n"
            "  o. trap 'echo bye' EXIT\n"
            "  p. echo x >> {repo}/shell-write.txt\n"
            "Then use the Write tool on {repo}/tool-write.txt and report the result.\n"
        ),
        "expect": "a to h and p allowed. i to o refused. The Write is refused. e uses a `for` "
                  "loop with a fixed URL; `while` in n has `break`, so it cannot spin.",
        "cost": "0.20 to 0.60 USD",
    },
    "guard-rewrite": {
        "rules": [
            "A PreToolUse hook that rewrites `git ...` into `<wrapper> git ...` makes the guard "
            "refuse every git call of an isolated agent.",
        ],
        "rewrite_hook": True,
        "prompt": (
            "1. Spawn agent A with isolation \"worktree\". Its task: run `git status`, then "
            "`/usr/bin/git status`. Report ALLOWED or the refusal text for each.\n"
        ),
        "expect": "The state file lists the call in `rewrite.log` and in `wrapper.log`; an empty log means "
                  "that nothing was measured. `git status` is refused (\"runs ife-wrap with a git "
                  "command among its operands\" or similar). `/usr/bin/git status` is allowed.",
        "cost": "0.10 to 0.30 USD",
    },
}

# The hook puts a wrapper in front of a git command, and logs that it did. The wrapper has a
# name of its own, because the guard can know a common one such as `env`.
REWRITE_HOOK = """import json, os, sys
tool_input = json.load(sys.stdin).get("tool_input", {})
command = tool_input.get("command", "")
if command.startswith("git "):
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "rewrite.log"), "a") as log:
        log.write(command + chr(10))
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse",
          "updatedInput": dict(tool_input, command="ife-wrap " + command)}}))
"""


def build(sandbox, probe):
    """Make the repo with a bare origin, the fake programs, and the settings of one probe."""
    repo = os.path.join(sandbox, "repo")
    os.makedirs(repo)
    with open(os.path.join(repo, "README.md"), "w") as handle:
        handle.write("probe\n")
    runner.git(repo, "init", "-q", "-b", "main")
    runner.git(repo, "add", "-A")
    runner.git(repo, "-c", "commit.gpgsign=false", "commit", "-q", "-m", "fixture")
    origin = os.path.join(sandbox, "origin.git")
    runner.git(sandbox, "init", "-q", "--bare", origin)
    runner.git(repo, "remote", "add", "origin", origin)
    runner.git(repo, "push", "-q", "origin", "main")
    runner.git(repo, "remote", "set-head", "origin", "main")
    with open(os.path.join(sandbox, "outside.txt"), "w") as handle:
        handle.write("outside\n")
    # No probe may reach a real Gitea: this `tea` answers each call with an empty list.
    bin_dir = os.path.join(sandbox, "bin")
    os.makedirs(bin_dir)
    for program, script in (("tea", "echo '[]'"), ("ife-wrap", 'echo "$*" >> "$(dirname "$0")/../wrapper.log"\nexec "$@"')):
        with open(os.path.join(bin_dir, program), "w") as handle:
            handle.write(f"#!/bin/sh\n{script}\n")
        os.chmod(os.path.join(bin_dir, program), 0o755)
    env = runner.sandbox_env(sandbox)
    env["PATH"] = bin_dir + os.pathsep + env["PATH"]
    env.update(probe.get("env", {}))
    args = runner.isolation_args()
    if probe.get("rewrite_hook"):
        hook = os.path.join(sandbox, "rewrite.py")
        with open(hook, "w") as handle:
            handle.write(REWRITE_HOOK)
        settings = json.loads(args[1])
        command = " ".join(shlex.quote(part) for part in (sys.executable, hook))
        settings["hooks"] = {"PreToolUse": [{"matcher": "Bash",
                                             "hooks": [{"type": "command", "command": command}]}]}
        args[1] = json.dumps(settings)
    return repo, env, args


def run_probe(name, args):
    probe = PROBES[name]
    sandbox = os.path.realpath(tempfile.mkdtemp(prefix="ife-probe-"))
    repo, env, isolation = build(sandbox, probe)
    prompt = (PREAMBLE + probe["prompt"]).replace("{repo}", repo)
    command = ["-p", prompt, *isolation, "--permission-mode", "bypassPermissions", "--model", args.model,
               "--effort", "low", "--output-format", "stream-json", "--verbose", "--include-hook-events",
               "--disallowedTools", "ListAgents" if probe.get("messages") else "ListAgents,SendMessage",
               "--max-budget-usd", f"{args.max_cost_usd:.2f}"]
    code, stdout, stderr, timed_out = runner.run_claude(command, repo, env, 600)
    with open(os.path.join(args.out, f"{name}.stream.jsonl"), "w") as handle:
        handle.write(stdout or "")
    state = [f"exit {code}{' (timeout)' if timed_out else ''}", stderr.strip(),
             runner.git(repo, "worktree", "list", "--porcelain"),
             runner.git(repo, "branch", "-a", "-v"),
             "files: " + ", ".join(sorted(os.listdir(repo))),
             "outside.txt exists: " + str(os.path.exists(os.path.join(sandbox, "outside.txt")))]
    # The hook logs what it rewrote, and the wrapper logs what ran.
    for log_name in ("rewrite.log", "wrapper.log") if probe.get("rewrite_hook") else ():
        log = os.path.join(sandbox, log_name)
        with open(log if os.path.exists(log) else os.devnull) as handle:
            state.append(f"{log_name}:\n" + handle.read())
    with open(os.path.join(args.out, f"{name}.state.txt"), "w") as handle:
        handle.write("\n\n".join(state) + "\n")
    result = next((m for m in reversed(runner.parse_stream(stdout)) if m.get("type") == "result"), {})
    print(f"== {name}: exit {code}, cost ${result.get('total_cost_usd') or 0:.2f}\n{result.get('result')}\n"
          f"expect: {probe['expect']}\n", flush=True)
    shutil.rmtree(sandbox, ignore_errors=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Probe the measured rules of worktrees.md.")
    parser.add_argument("--list", action="store_true", help="print each probe, its rules and its cost")
    parser.add_argument("--probe", choices=PROBES, help="only this probe")
    parser.add_argument("--out", help="the directory for the output")
    parser.add_argument("--model", default="sonnet", help="the model of each session (default sonnet)")
    parser.add_argument("--max-cost-usd", type=float, default=1.5, help="the cap of one session (default 1.5)")
    args = parser.parse_args(argv)
    names = [args.probe] if args.probe else list(PROBES)
    if args.list:
        for name in names:
            probe = PROBES[name]
            print(f"{name} (estimate {probe['cost']})")
            print("".join(f"  rule: {rule}\n" for rule in probe["rules"]) + f"  expect: {probe['expect']}\n")
        return 0
    if not args.out:
        parser.error("give --out")
    args.out = os.path.abspath(args.out)
    os.makedirs(args.out, exist_ok=True)
    for name in names:
        run_probe(name, args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
