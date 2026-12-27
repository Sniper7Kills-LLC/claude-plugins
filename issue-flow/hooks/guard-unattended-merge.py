#!/usr/bin/env python3
"""PreToolUse guard: in an unattended run, merge only into an integration branch.

`hooks.json` starts this file only when `ISSUE_FLOW_UNATTENDED` is set to a value
other than "" and "0". The guard is an allow-list. It lets a merge of a `Bash`
command through only in the form `gh pr merge <number> ...` or
`tea pr merge <number> ...` (also `tea pulls`, `tea pull` and `m`), with the flags
that SKILL.md and references/forge.md use. It reads the base branch of the pull
request from the forge, and the base must start with `epic/` or `batch/`. It
refuses each other merge call, and each `gh api` or `tea api` call that merges. It
also refuses a read of a merge endpoint that has other options, for example `--jq`.
When it cannot read a base, it refuses. It reads the base before the command runs.

Its purpose is to stop a merge that the PM makes by habit, or by a wrong reading of
`prAuthority`. It does not protect against a command that hides a merge, for
example `gh pr mer''ge 5` or `echo 'gh pr merge 5' | sh`.

It does not see:

- a `git push` to a branch, a `gh api` call that moves a branch
  (`git/refs/heads/...`), and `gh repo sync --branch`;
- a merge through an MCP tool or through `curl`;
- a call inside a script file, or a program that a variable or an alias names;
- an API endpoint or a GraphQL query that a variable, a file or the standard input holds;
- a call behind a wrapper program that the parser does not know (`setsid`, `flock`);
- a change of directory or of base in the same command (`cd`, `gh pr edit --base`).

A branch protection rule on the forge that requires a review is the strong protection.

Checked with `gh` 2.88.1 (`gh pr merge --help`, `gh api --help`) and `tea` 0.15.1
(`tea pulls merge --help`, `tea api --help`).
"""

import importlib.util
import json
import os
import re
import subprocess
import sys

# The parser of the tracker-read guard reads the command: one shell parser for both.
spec = importlib.util.spec_from_file_location(
    "guard_tracker_read", os.path.join(os.path.dirname(os.path.abspath(__file__)), "guard-tracker-read.py"))
shell = importlib.util.module_from_spec(spec)
spec.loader.exec_module(shell)

PULLS = {"gh": (["pr"],), "tea": (["pr"], ["pulls"], ["pull"])}
MERGE = {"gh": (["merge"],), "tea": (["merge"], ["m"])}
# The flags of the accepted form. A TARGET flag names the repository, so the lookup takes it.
TARGET = {"gh": {"-R", "--repo"}, "tea": {"-r", "--repo", "-l", "--login", "-R", "--remote"}}
VALUES = {"gh": {"--subject", "--body", "--match-head-commit"}, "tea": {"--style", "--title", "--message"}}
SWITCHES = {"gh": {"--squash", "--merge", "--delete-branch"}, "tea": set()}
# The flags with a value, so that a merge call is found also when a different flag stands before `merge`.
FIND = {"gh": {"-R", "--repo", "-b", "--body", "-F", "--body-file", "-t", "--subject", "-A",
               "--author-email", "--match-head-commit"},
        "tea": shell.TEA_VALUES | {"-s", "--style", "-t", "--title", "-m", "--message"}}


def merge_call(name, args):
    """Return (pull request number, repository flags) of a merge call, or None when it merges nothing."""
    if args[:1] not in PULLS[name] or args[1:2] not in MERGE[name]:
        raise ValueError("this form of a merge call is not accepted")
    target, rest = [], iter(args[2:])
    for at, arg in enumerate(rest):
        flag, equals, value = arg.partition("=")
        if arg in ("--help", "-h", "--disable-auto"):
            return None
        if flag in TARGET[name] | VALUES[name]:
            value = value if equals else next(rest, "")
            target += [flag, value] if flag in TARGET[name] else []
        elif arg not in SWITCHES[name] and not (at == 0 and arg.isdigit()):
            raise ValueError(f"`{arg[:40]}` is not part of the accepted form")
    if not args[2:] or not args[2].isdigit():
        raise ValueError("the pull request number does not follow `merge`")
    return args[2], target


def api_merges(args):
    """True when the arguments of a `gh api` or `tea api` call can merge."""
    if any(re.fullmatch(r"(https?://[^/]+)?/?(api/)?graphql/?", arg) for arg in args):
        return bool(re.search(r"(merge|enqueue)PullRequest|enablePullRequestAutoMerge|mergeBranch", " ".join(args)))
    # With no method and no field, the call is a GET: it reads whether the pull request is merged.
    ends = [arg for arg in args if re.fullmatch(r"[^=\s]*(pulls/[^/\s]+/merge|/merges)/?(\?\S*)?", arg)]
    return bool(ends) and bool(set(args) - {"api", "--silent", "-i", "--include", *ends})


def merge_base(name, args, cwd):
    """Return the base branch that a `gh` or `tea` call merges into, or None when it merges nothing."""
    positionals, _ = shell.split_flags(args, FIND[name])
    if positionals[:1] == ["api"]:
        if api_merges(args):
            raise ValueError("an API call that merges")
        return None
    call = positionals[:1] in PULLS[name] and positionals[1:2] in MERGE[name] and merge_call(name, args)
    if not call:
        return None
    number, target = call
    command = (["gh", "pr", "view", number, "--json", "baseRefName"] if name == "gh"
               else ["tea", "api", "/repos/{owner}/{repo}/pulls/" + number])
    result = subprocess.run(command + target, cwd=cwd, capture_output=True, text=True, timeout=15, check=True)
    answer = json.loads(result.stdout)
    return str(answer["baseRefName"] if name == "gh" else answer["base"]["ref"])


def refusal(command, cwd):
    """Return why `command` must not run, or None."""
    for words, _ in shell.simple_commands(command):
        # `time -p` and `builtin` stay out of the shared parser, so the read guard decides as before.
        while words[:1] in (["-p"], ["builtin"]):
            words = shell.program_words(words[1:])
        name = os.path.basename(words[0]) if words else ""
        base = merge_base(name, words[1:], cwd) if name in ("gh", "tea") else None
        if base is not None and re.search(r"\bGH_(REPO|HOST)=", command):
            return "`GH_REPO` or `GH_HOST` moves the call to a repository that the guard did not read"
        if base is not None and not base.startswith(("epic/", "batch/")):
            return f"`{' '.join(words)[:200]}` merges into `{base}`"
    return None


def main():
    try:
        payload = json.load(sys.stdin)
        if payload.get("tool_name") != "Bash":
            return
        command = payload["tool_input"]["command"]
        # `tea pulls m` is the short form of `tea pulls merge`.
        if not re.search(r"\b(gh|tea)\b", command) or not re.search(r"merge|enqueue|\bm\b", command, re.I):
            return
        why = refusal(command, payload.get("cwd") or os.getcwd())
    except Exception as error:  # fail closed: nobody watches this run
        why = f"the guard cannot accept this merge ({str(error)[:200]})"
    if why:
        reason = (f"issue-flow unattended guard: {why}. An unattended run merges only into an `epic/` or "
                  "`batch/` branch. Do not use a different command for a merge into a different branch. Instead, "
                  "open the pull request, request the review, set `status:awaiting-review`, and go on. The "
                  "accepted form of a merge into an integration branch is `gh pr merge <number>` or "
                  "`tea pr merge <number>`, with the number written out directly after `merge`, and with the "
                  "flags of references/forge.md.")
        json.dump({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                          "permissionDecisionReason": reason}}, sys.stdout)


if __name__ == "__main__":
    main()
