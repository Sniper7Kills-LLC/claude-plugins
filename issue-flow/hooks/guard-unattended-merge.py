#!/usr/bin/env python3
"""PreToolUse guard: in an unattended run, merge only into an integration branch.

`hooks.json` starts this file only when `ISSUE_FLOW_UNATTENDED` is set to a value
other than "" and "0". The guard finds each merge call of a `Bash` command, reads
the base branch of the pull request from the forge, and lets the command through
only when each base starts with `epic/` or `batch/`. When it cannot read a base, it
refuses. It reads the base before the command runs.

It reads the usual forms of a merge call. Its purpose is to stop a merge that the PM
makes by habit, or by a wrong reading of `prAuthority`. It does not protect against a
command that hides a merge, for example `gh pr mer''ge 5` or `echo 'gh pr merge 5' | sh`.

It does not see:

- a direct `git push` to a branch;
- a merge through an MCP tool or through `curl`;
- a call inside a script file, or a program that a variable or an alias names;
- an API endpoint or a GraphQL query that a variable or a file holds;
- a change of directory or of base in the same command (`cd`, `gh pr edit --base`).

A branch protection rule on the forge that requires a review is the strong protection.

Checked with `gh` 2.88.1 (`gh pr merge --help`: `[<number> | <url> | <branch>]`) and
`tea` 0.15.1 (`tea pulls merge --help`, `tea api --help`).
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

INTEGRATION = ("epic/", "batch/")
MERGE_VALUES = {"-R", "--repo", "-b", "--body", "-F", "--body-file", "-t", "--subject", "-A",
                "--author-email", "--match-head-commit"}
TEA_MERGE_VALUES = shell.TEA_VALUES | {"-s", "--style", "-t", "--title", "-m", "--message"}
TEA_TARGET = ("-r", "--repo", "-l", "--login", "-R", "--remote")
FIELDS = ("-f", "--raw-field", "-F", "--field", "--Field")
LOOKUP_TIMEOUT = 15


class Unreadable(Exception):
    """A merge call whose base branch the guard cannot read."""


def lookup(command, cwd):
    result = subprocess.run(command, cwd=cwd, capture_output=True, text=True, timeout=LOOKUP_TIMEOUT)
    if result.returncode != 0:
        raise Unreadable(f"`{' '.join(command)}` failed")
    return json.loads(result.stdout)


def one_pull(selectors, *others):
    """Return the one pull request that a merge call names, written out."""
    if len(selectors) != 1 or any("$" in value for value in (*selectors, *others)):
        raise Unreadable("give one pull request, written out; the current branch can change before the call")
    return selectors[0]


def unbundle(args, value_flags):
    """Return `args` with each group of short options split, for example `-sR=o/r` to `-s -R o/r`."""
    out = []
    for arg in args:
        if (out and out[-1] in value_flags) or not re.match(r"-[A-Za-z]{2}", arg):
            out.append(arg)
            continue
        for at, letter in enumerate(arg[1:], 1):
            out.append("-" + letter)
            if out[-1] in value_flags:
                out += [arg[at + 1:].removeprefix("=")] if arg[at + 1:] else []
                break
    return out


def split(args, value_flags):
    return shell.split_flags(unbundle(args, value_flags), value_flags)


def asks_only(args, value_flags, *names):
    """True when a bare switch of `names` is in the call. `--help=false` is not bare."""
    args = unbundle(args, value_flags)
    return any(arg in names and (not at or args[at - 1] not in value_flags) for at, arg in enumerate(args))


def api_base(forge, endpoint, flags, cwd):
    """Return the base branch of a `gh api` or `tea api` merge, or None for a different call."""
    fields = shell.values(flags, *FIELDS)
    if re.sub(r"^https?://[^/]+", "", endpoint).strip("/") in ("graphql", "api/graphql"):
        mutations = r"mergePullRequest|enqueuePullRequest|enablePullRequestAutoMerge|mergeBranch"
        if any(re.search(mutations, value) for value in fields):
            raise Unreadable("a GraphQL mutation that merges")
        return None
    methods = shell.values(flags, "-X", "--method")
    body = any(name in flags for name in FIELDS + ("--input", "-d", "--data"))
    if (methods[-1].upper() if methods else "POST" if body else "GET") == "GET":
        return None
    path = endpoint.split("?")[0].rstrip("/")
    if path.endswith("/merges"):  # GitHub merges one branch into another.
        bases = [value[5:] for value in fields if value.startswith("base=")]
        return one_pull(bases[-1:])
    match = re.search(r"^(.*/pulls/([^/]+))/merge$", path)
    if not match:
        return None
    if not match[2].isdigit() or "$" in path:
        raise Unreadable("the endpoint has a variable")
    if forge == "gh":
        host = [part for value in shell.values(flags, "--hostname") for part in ("--hostname", value)]
        return str(lookup(["gh", "api", match[1], *host], cwd)["base"]["ref"])
    target = [part for name in TEA_TARGET for value in shell.values(flags, name) for part in (name, value)]
    return str(lookup(["tea", "api", match[1], *target], cwd)["base"]["ref"])


def gh_base(args, cwd):
    positionals, flags = split(args, MERGE_VALUES)
    if positionals[:2] == ["pr", "merge"]:
        if asks_only(args, MERGE_VALUES, "--help", "-h", "--disable-auto"):
            return None
        repos = shell.values(flags, "-R", "--repo")
        pull = one_pull(positionals[2:], *repos)
        repo = ["--repo", repos[-1]] if repos else []
        return str(lookup(["gh", "pr", "view", pull, "--json", "baseRefName", *repo], cwd)["baseRefName"])
    positionals, flags = split(args, shell.GH_VALUES)
    if positionals[:1] == ["api"] and len(positionals) > 1:
        return api_base("gh", positionals[1], flags, cwd)
    return None


def tea_base(args, cwd):
    positionals, flags = split(args, TEA_MERGE_VALUES)
    if positionals[:1] in (["pulls"], ["pull"], ["pr"]) and positionals[1:2] in (["merge"], ["m"]):
        if asks_only(args, TEA_MERGE_VALUES, "--help", "-h"):
            return None
        pull = one_pull(positionals[2:])
        if not pull.isdigit():
            raise Unreadable("`tea` takes a pull request number")
        target = [part for name in TEA_TARGET for value in shell.values(flags, name) for part in (name, value)]
        return str(lookup(["tea", "api", "/repos/{owner}/{repo}/pulls/" + pull, *target], cwd)["base"]["ref"])
    positionals, flags = split(args, shell.TEA_VALUES)
    if positionals[:1] == ["api"] and len(positionals) > 1:
        return api_base("tea", positionals[1], flags, cwd)
    return None


def refusal(command, cwd):
    """Return why `command` must not run, or None."""
    for words, _, _ in shell.simple_commands(command):
        # `time -p` and `builtin` stay out of the shared parser, so the read guard decides as before.
        while words[:1] in (["-p"], ["builtin"]):
            words = shell.program_words(words[1:])
        if not words:
            continue
        read = {"gh": gh_base, "tea": tea_base}.get(os.path.basename(words[0]))
        if not read:
            continue
        base = read(words[1:], cwd)
        if base is None:
            continue
        if re.search(r"\bGH_(REPO|HOST)=", command):
            raise Unreadable("`GH_REPO` or `GH_HOST` moves the call to a repository that the guard did not read")
        if not str(base).startswith(INTEGRATION):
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
        why = f"the guard cannot read the base branch of this merge ({str(error)[:200]})"
    if why:
        reason = (f"issue-flow unattended guard: {why}. An unattended run merges only into an `epic/` or "
                  "`batch/` branch. Do not use a different command for this merge. Instead, open the pull "
                  "request, request the review, set `status:awaiting-review`, and go on. For a merge into "
                  "an integration branch, run `gh pr merge <number>` or `tea pr merge <number>` with the "
                  "number written out.")
        json.dump({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                          "permissionDecisionReason": reason}}, sys.stdout)


if __name__ == "__main__":
    main()
