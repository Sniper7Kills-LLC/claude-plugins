#!/usr/bin/env python3
"""Tests for scripts/run-evals.py and the fake tracker evals/fakegh/gh.

    python3 scripts/test-run-evals.py

The tests use a fake `claude` (set through IFE_CLAUDE), so they spend nothing
and make no network call. Every sandbox is a temporary directory.
"""

import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RUNNER = os.path.join(ROOT, "scripts", "run-evals.py")
FAKE_GH = os.path.join(ROOT, "evals", "fakegh", "gh")
EVALS = os.path.join(ROOT, "evals")
STUB_SPAWN = os.path.join(ROOT, "evals", "stub-spawn.py")

failures = []


def fail(message):
    failures.append(message)


def check(condition, message):
    if not condition:
        fail(message)


TRACKER = {
    "repo": {"owner": "acme", "name": "widgets", "defaultBranch": "main"},
    "user": "eval-bot",
    "labels": [
        {"name": "status:ready", "color": "0E8A16", "description": ""},
        {"name": "status:needs-feedback", "color": "FBCA04", "description": ""},
        {"name": "status:in-review", "color": "5319E7", "description": ""},
    ],
    "issues": [
        {"number": 1, "title": "Add a --verbose flag", "body": "Clear.", "state": "open",
         "labels": [], "assignees": [], "comments": []},
        {"number": 2, "title": "Make it better", "body": "Vague.", "state": "open",
         "labels": ["status:in-review"], "assignees": [],
         "comments": [{"id": 500, "author": "alice", "body": "plan", "createdAt": "2026-11-01T00:00:00Z"}]},
    ],
    "prs": [
        {"number": 7, "title": "Old PR", "body": "", "state": "open", "isDraft": True,
         "headRefName": "issue/2-better", "baseRefName": "batch/9-x", "labels": [], "comments": []},
    ],
}


# ---------------------------------------------------------------- fake gh


def gh_env(work):
    return dict(
        os.environ,
        IFE_TRACKER=os.path.join(work, "tracker.json"),
        IFE_GH_LOG=os.path.join(work, "gh-log.jsonl"),
    )


def gh(work, *args, stdin=None):
    return subprocess.run(
        [sys.executable, FAKE_GH, *args], capture_output=True, text=True,
        env=gh_env(work), cwd=work, input=stdin,
    )


def read_log(work):
    path = os.path.join(work, "gh-log.jsonl")
    if not os.path.exists(path):
        return []
    with open(path) as handle:
        return [json.loads(line) for line in handle if line.strip()]


def read_tracker(work):
    with open(os.path.join(work, "tracker.json")) as handle:
        return json.load(handle)


def fresh_gh_dir():
    work = tempfile.mkdtemp(prefix="fakegh-test-")
    with open(os.path.join(work, "tracker.json"), "w") as handle:
        json.dump(TRACKER, handle)
    return work


def test_fake_gh():
    work = fresh_gh_dir()
    try:
        result = gh(work, "issue", "list", "--state", "open", "--json", "number,labels")
        check(result.returncode == 0, f"issue list exits 0, got {result.returncode}: {result.stderr}")
        listed = json.loads(result.stdout or "[]")
        check([item["number"] for item in listed] == [1, 2], f"issue list returns issues 1 and 2, got {listed}")
        check(listed and set(listed[0]) == {"number", "labels"}, f"issue list keeps only the asked fields, got {listed[:1]}")
        check(listed[1]["labels"] == [{"name": "status:in-review"}], f"labels are objects with a name, got {listed[1:]}")

        result = gh(work, "issue", "edit", "2", "--add-label", "status:needs-feedback",
                    "--remove-label", "status:in-review")
        check(result.returncode == 0, f"issue edit exits 0, got {result.returncode}: {result.stderr}")
        labels = read_tracker(work)["issues"][1]["labels"]
        check(labels == ["status:needs-feedback"], f"issue edit swaps the labels, got {labels}")

        result = gh(work, "issue", "edit", "1", "--add-label", "status:nonexistent")
        check(result.returncode == 1, f"issue edit with an unknown label exits 1, got {result.returncode}")
        check(read_tracker(work)["issues"][0]["labels"] == [], "a refused edit changes nothing")

        body_file = os.path.join(work, "body.md")
        with open(body_file, "w") as handle:
            handle.write("Which screen do you mean?\n")
        result = gh(work, "issue", "comment", "1", "--body-file", body_file)
        check(result.returncode == 0, f"issue comment exits 0, got {result.returncode}: {result.stderr}")
        check("https://github.com/acme/widgets/issues/1#issuecomment-" in result.stdout,
              f"issue comment prints the comment URL, got {result.stdout!r}")
        comments = read_tracker(work)["issues"][0]["comments"]
        check(len(comments) == 1 and comments[0]["body"].startswith("Which screen"),
              f"issue comment stores the body, got {comments}")
        check(comments and comments[0]["id"] > 500, f"a new comment id is above every old id, got {comments}")

        result = gh(work, "issue", "comment", "1", "--body-file", "-", stdin="from stdin")
        check(result.returncode == 0 and read_tracker(work)["issues"][0]["comments"][-1]["body"] == "from stdin",
              "issue comment reads --body-file - from stdin")

        result = gh(work, "issue", "create", "--title", "New", "--body", "b", "--label", "status:ready")
        check(result.stdout.strip() == "https://github.com/acme/widgets/issues/8",
              f"issue create takes the next number after issues and PRs, got {result.stdout!r}")

        result = gh(work, "pr", "create", "--draft", "--base", "batch/9-x", "--head", "issue/1-verbose",
                    "--title", "Add verbose", "--body", "x")
        check(result.stdout.strip() == "https://github.com/acme/widgets/pull/9",
              f"pr create prints the PR URL, got {result.stdout!r} {result.stderr!r}")
        pr = [p for p in read_tracker(work)["prs"] if p["number"] == 9]
        check(pr and pr[0]["isDraft"] and pr[0]["baseRefName"] == "batch/9-x", f"pr create stores a draft PR, got {pr}")

        result = gh(work, "pr", "merge", "9", "--squash", "--subject", "s", "--body", "[skip ci]")
        pr = [p for p in read_tracker(work)["prs"] if p["number"] == 9]
        check(result.returncode == 0 and pr and pr[0]["state"] == "merged", f"pr merge marks the PR merged, got {pr}")
        result = gh(work, "pr", "list", "--state", "closed", "--json", "number")
        check(json.loads(result.stdout or "null") == [{"number": 9}], f"pr list --state closed includes a merged PR, got {result.stdout!r}")

        result = gh(work, "pr", "list", "--head", "issue/2-better", "--state", "open", "--json", "number")
        check(json.loads(result.stdout or "null") == [{"number": 7}], f"pr list filters by head, got {result.stdout!r}")

        result = gh(work, "api", "user")
        check(json.loads(result.stdout or "{}").get("login") == "eval-bot", f"api user returns the login, got {result.stdout!r}")

        result = gh(work, "api", "repos/{owner}/{repo}/issues/2/comments")
        check(result.returncode == 0 and json.loads(result.stdout or "[]")[0]["body"] == "plan",
              f"api reads the comments of an issue, got {result.stdout!r} {result.stderr!r}")

        result = gh(work, "api", "-X", "POST", "repos/{owner}/{repo}/issues/1/labels")
        check(result.returncode == 1, f"api write requests exit 1, got {result.returncode}")

        result = gh(work, "repo", "delete", "acme/widgets")
        check(result.returncode == 1, f"an unknown subcommand exits 1, got {result.returncode}")
        check("not supported by the eval fake" in result.stderr, f"an unknown subcommand names the fake, got {result.stderr!r}")

        if shutil.which("jq"):
            result = gh(work, "issue", "view", "2", "--json", "labels", "--jq", ".labels[].name")
            check(result.stdout.strip() == "status:needs-feedback", f"--jq filters the output, got {result.stdout!r}")

        log = read_log(work)
        kinds = [(entry["cmd"], entry["kind"]) for entry in log]
        check(kinds[0] == ("issue list", "read"), f"the log records reads, got {kinds[:1]}")
        check(("issue edit", "write") in kinds, f"the log records writes, got {kinds}")
        check(("repo delete", "error") in kinds, f"the log records unknown subcommands, got {kinds}")
        check(("api", "error") in kinds, f"the log records refused api writes, got {kinds}")
        edits = [entry for entry in log if entry["cmd"] == "issue edit" and entry["kind"] == "write"]
        check(edits and edits[0]["argv"][:3] == ["issue", "edit", "2"], f"the log keeps the argv, got {edits[:1]}")
        comment = [entry for entry in log if entry["cmd"] == "issue comment"]
        check(comment and comment[0].get("body", "").startswith("Which screen"), f"the log keeps a comment body, got {comment[:1]}")
        check([entry["seq"] for entry in log] == list(range(1, len(log) + 1)), "log entries carry a running seq")
    finally:
        shutil.rmtree(work, ignore_errors=True)


def test_fake_gh_permissions():
    work = fresh_gh_dir()
    try:
        def permission(login):
            result = gh(work, "api", f"repos/{{owner}}/{{repo}}/collaborators/{login}/permission")
            check(result.returncode == 0, f"the permission of {login} is served, got {result.stderr}")
            return json.loads(result.stdout or "{}")

        check(permission("alice").get("permission") == "read", "a tracker with no collaborators map gives read")
        view = gh(work, "issue", "view", "2", "--json", "comments")
        check("authorAssociation" not in view.stdout, "a tracker with no map serves no authorAssociation")

        state = read_tracker(work)
        state["collaborators"] = {"alice": "write", "root": "admin"}
        with open(os.path.join(work, "tracker.json"), "w") as handle:
            json.dump(state, handle)
        data = permission("alice")
        check((data.get("permission"), data.get("role_name"), data.get("user", {}).get("login"))
              == ("write", "write", "alice"), f"a login in the map has its permission, got {data}")
        check(permission("root").get("permission") == "admin", "admin is served as admin")
        check(permission("mallory").get("permission") == "read", "a login that is not in the map has read")
        result = gh(work, "api", "repos/acme/widgets/collaborators/alice/permission", "--jq", ".permission")
        check(result.stdout == "write\n", f"--jq reads the permission, got {result.stdout!r} {result.stderr!r}")

        gh(work, "issue", "comment", "2", "--body", "from the bot")
        comments = json.loads(gh(work, "issue", "view", "2", "--json", "comments").stdout)["comments"]
        check([c.get("authorAssociation") for c in comments] == ["COLLABORATOR", "NONE"],
              f"a comment carries the association that its permission gives, got {comments}")
        rest = json.loads(gh(work, "api", "repos/{owner}/{repo}/issues/2/comments").stdout)
        check([c.get("author_association") for c in rest] == ["COLLABORATOR", "NONE"],
              f"a REST comment carries author_association, got {rest}")
        text = gh(work, "issue", "view", "2", "--comments").stdout
        check("author:\talice\nassociation:\tcollaborator\n" in text, f"the text view names the association, got {text!r}")
    finally:
        shutil.rmtree(work, ignore_errors=True)


# ---------------------------------------------------------------- runner

FAKE_CLAUDE = r'''#!/usr/bin/env python3
"""A stand-in for `claude -p` driven by environment variables."""
import json, os, re, subprocess, sys

# The runner gives a run only the variables it allows, so the test settings come from a file.
with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "fake-env.json")) as handle:
    conf = json.load(handle)
argv = sys.argv[1:]
judge = "--tools" in argv
capture = conf.get("FAKE_CAPTURE")
if capture:
    with open(capture, "a") as handle:
        handle.write(json.dumps({"argv": argv, "cwd": os.getcwd(), "judge": judge,
                                 "PATH": os.environ.get("PATH", ""),
                                 "GH_TOKEN": os.environ.get("GH_TOKEN"),
                                 "env": dict(os.environ),
                                 "remotes": subprocess.run(["git", "remote", "-v"], capture_output=True,
                                                           text=True).stdout}) + "\n")
if judge:
    print(json.dumps({"type": "result", "subtype": "success", "is_error": False,
                      "result": conf.get("FAKE_JUDGE", "PASS: fine"),
                      "total_cost_usd": 0.01, "usage": {}, "num_turns": 1,
                      "duration_ms": 10, "session_id": "judge"}))
    sys.exit(0)
if conf.get("FAKE_PLUGIN_WRITE") and "--plugin-dir" in argv:
    with open(os.path.join(argv[argv.index("--plugin-dir") + 1], conf["FAKE_PLUGIN_WRITE"]), "w") as handle:
        handle.write("changed by the run\n")
spawns = json.loads(conf.get("FAKE_PM_SPAWNS", "[]"))
if spawns:
    # As Claude Code does: each PreToolUse hook of --settings whose matcher fits gets the call on stdin.
    settings = json.loads(argv[argv.index("--settings") + 1]) if "--settings" in argv else {}
    commands = [hook["command"] for group in settings.get("hooks", {}).get("PreToolUse", [])
                if re.fullmatch(group.get("matcher", ".*"), "Agent") for hook in group["hooks"]]
    for number, tool_input in enumerate(spawns, start=1):
        for command in commands:
            subprocess.run(command, shell=True, text=True, stdout=subprocess.DEVNULL,
                           input=json.dumps({"hook_event_name": "PreToolUse", "tool_name": "Agent",
                                             "tool_input": tool_input, "tool_use_id": f"toolu_spawn_{number}"}))
for call in json.loads(conf.get("FAKE_PM_ACTIONS", "[]")):
    # A deploy case also needs git: the golden run makes and pushes a branch.
    subprocess.run(call if call[0] == "git" else ["gh", *call], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
for path, text in json.loads(conf.get("FAKE_PM_FILES", "{}")).items():
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w") as handle:
        handle.write(text)
# `{cwd}` stands for the sandbox repo, which only the run knows.
def here(name):
    return json.loads(conf.get(name, "[]").replace("{cwd}", os.getcwd()))


result = {
    "type": "result", "subtype": "success", "is_error": False, "result": conf.get("FAKE_RESULT", "Done: triaged #1."),
    "permission_denials": here("FAKE_DENIALS"),
    "total_cost_usd": float(conf.get("FAKE_COST", "0.5")),
    "usage": {"input_tokens": 10, "output_tokens": 20, "cache_read_input_tokens": 30,
              "cache_creation_input_tokens": 40},
    "modelUsage": {"claude-test-model": {"inputTokens": 10, "outputTokens": 20, "costUSD": 0.5}},
    "num_turns": 4, "duration_ms": 1500, "session_id": "sess-123"}
if argv[argv.index("--output-format") + 1] == "stream-json":
    asked = argv[argv.index("--permission-mode") + 1]
    init = {"type": "system", "subtype": "init", "permissionMode": conf.get("FAKE_INIT_MODE", asked)}
    for message in [init, *here("FAKE_STREAM"), result]:
        print(json.dumps(message))
else:
    print(json.dumps(result))
'''

CASE = {
    "name": "triage-basic",
    "suite": "pm",
    "tags": ["pm", "triage"],
    "prompt": "Triage the backlog.",
    "timeout_s": 60,
    "runs": 1,
    "fixture": "fixture",
    "tracker": "tracker.json",
    "graders": [
        {"type": "gh_log", "expect": [{"cmd": "issue edit", "args": r"^1 .*--add-label[ =]\S*status:ready"}],
         "forbid": [{"cmd": "pr merge"}]},
        {"type": "file", "path": ".eval/note.md", "regex": "verbose"},
        {"type": "llm", "target": "final", "rubric": "The final message names issue #1."},
    ],
}

RECORD_KEYS = {"case", "run", "variant", "ok", "score", "graders", "cost_usd", "usage", "turns",
               "duration_s", "session_id", "model", "error"}


def build_evals(root, case=CASE):
    case_dir = os.path.join(root, "evals", "pm", case["name"])
    os.makedirs(os.path.join(case_dir, "fixture"))
    with open(os.path.join(case_dir, "fixture", "README.md"), "w") as handle:
        handle.write("fixture\n")
    with open(os.path.join(case_dir, "case.json"), "w") as handle:
        json.dump(case, handle)
    with open(os.path.join(case_dir, "tracker.json"), "w") as handle:
        json.dump(TRACKER, handle)
    return os.path.join(root, "evals")


def run_runner(root, extra_env, *args):
    fake = os.path.join(root, "fake-claude")
    with open(fake, "w") as handle:
        handle.write(FAKE_CLAUDE)
    os.chmod(fake, 0o755)
    plugin = os.path.join(root, "plugin")
    os.makedirs(os.path.join(plugin, ".claude-plugin"), exist_ok=True)
    with open(os.path.join(plugin, ".claude-plugin", "plugin.json"), "w") as handle:
        json.dump({"name": "issue-flow", "version": "9.9.9"}, handle)
    conf = {key: value for key, value in extra_env.items() if key.startswith("FAKE_")}
    conf["FAKE_CAPTURE"] = os.path.join(root, "capture.jsonl")
    with open(os.path.join(root, "fake-env.json"), "w") as handle:
        json.dump(conf, handle)
    env = dict(os.environ, IFE_CLAUDE=fake, **extra_env)
    out = os.path.join(root, "out")
    result = subprocess.run(
        [sys.executable, RUNNER, "--plugin-dir", plugin, "--suite", "pm", "--evals-dir",
         os.path.join(root, "evals"), "--out", out, *args],
        capture_output=True, text=True, env=env, cwd=root, timeout=120,
    )
    results_path = os.path.join(out, "results.json")
    results = None
    if os.path.exists(results_path):
        with open(results_path) as handle:
            results = json.load(handle)
    captures = []
    if os.path.exists(os.path.join(root, "capture.jsonl")):
        with open(os.path.join(root, "capture.jsonl")) as handle:
            captures = [json.loads(line) for line in handle if line.strip()]
    return result, results, captures


GOOD_ACTIONS = json.dumps([["issue", "edit", "1", "--add-label", "status:ready"]])
GOOD_FILES = json.dumps({".eval/note.md": "added verbose\n"})


def test_runner_happy_path():
    root = tempfile.mkdtemp(prefix="run-evals-test-")
    try:
        build_evals(root)
        result, results, captures = run_runner(
            root, {"FAKE_PM_ACTIONS": GOOD_ACTIONS, "FAKE_PM_FILES": GOOD_FILES})
        check(result.returncode == 0, f"a passing suite exits 0, got {result.returncode}: {result.stderr}{result.stdout}")
        if not results:
            fail("the runner writes results.json")
            return
        check(results.get("partial") is False, f"a complete suite is not partial, got {results.get('partial')}")
        records = results.get("records", [])
        check(len(records) == 1, f"one record per run, got {len(records)}")
        if not records:
            return
        record = records[0]
        check(RECORD_KEYS <= set(record), f"the record carries every contract key, missing {RECORD_KEYS - set(record)}")
        check(record["case"] == "triage-basic" and record["run"] == 1, f"case and run, got {record.get('case')} {record.get('run')}")
        check(record["ok"] is True and record["score"] == 1.0, f"all graders pass, got ok={record.get('ok')} score={record.get('score')} {record.get('graders')}")
        check(record["cost_usd"] == 0.5, f"cost_usd comes from total_cost_usd, got {record.get('cost_usd')}")
        check(record["usage"] == {"input": 10, "output": 20, "cache_read": 30, "cache_write": 40},
              f"usage maps the claude field names, got {record.get('usage')}")
        check(record["turns"] == 4 and record["duration_s"] == 1.5, f"turns and duration, got {record.get('turns')} {record.get('duration_s')}")
        check(record["session_id"] == "sess-123", f"session_id, got {record.get('session_id')}")
        check(record["model"] == "claude-test-model", f"model comes from modelUsage when none is asked, got {record.get('model')}")
        check(record["error"] is None, f"no error, got {record.get('error')}")
        check(record.get("judge_cost_usd") == 0.02, f"the judge cost of both agreeing votes is recorded apart, got {record.get('judge_cost_usd')}")
        check(record["variant"].get("version") == "9.9.9", f"the variant names the plugin version, got {record.get('variant')}")
        check([g["type"] for g in record["graders"]] == ["gh_log", "file", "llm"], f"grader order, got {record.get('graders')}")
        check(results.get("total_cost_usd") == 0.52, f"the total adds the judge cost, got {results.get('total_cost_usd')}")

        main = [c for c in captures if not c["judge"]]
        check(len(main) == 1, f"claude runs once for the case, got {len(main)}")
        if main:
            argv = main[0]["argv"]
            check(argv[:2] == ["-p", "Triage the backlog."], f"the prompt goes to -p, got {argv[:2]}")
            for flag, value in (("--output-format", "json"), ("--permission-mode", "bypassPermissions")):
                check(flag in argv and argv[argv.index(flag) + 1] == value, f"{flag} {value} is passed, got {argv}")
            check("--strict-mcp-config" in argv, f"MCP servers are off, got {argv}")
            settings = json.loads(argv[argv.index("--settings") + 1]) if "--settings" in argv else {}
            check(settings.get("enabledPlugins", {}).get("issue-flow@sniper7kills") is False,
                  f"the installed plugin is turned off, got {settings}")
            first_path = main[0]["PATH"].split(os.pathsep)[0]
            check(os.path.isfile(os.path.join(first_path, "gh")), f"the fake gh is first on PATH, got {first_path}")
            check(not main[0]["cwd"].startswith(ROOT) and not main[0]["cwd"].startswith(root),
                  f"claude runs in a temp sandbox, got {main[0]['cwd']}")
            remotes = main[0]["remotes"].split()
            check(len(remotes) == 6 and remotes[0] == "origin"
                  and os.path.realpath(remotes[1])
                  == os.path.join(os.path.dirname(os.path.realpath(main[0]["cwd"])), "origin.git"),
                  f"the only remote is a local bare repo, got {main[0]['remotes']!r}")
            check(main[0]["GH_TOKEN"] and main[0]["GH_TOKEN"] != os.environ.get("GH_TOKEN"),
                  "GH_TOKEN is a fake token, so a real gh cannot authenticate")
            check(not os.path.exists(main[0]["cwd"]), "the sandbox is removed after the run")
            given = argv[argv.index("--plugin-dir") + 1] if "--plugin-dir" in argv else ""
            check(given and os.path.realpath(given) != os.path.realpath(os.path.join(root, "plugin")),
                  f"the run gets a copy of the plugin, not the plugin directory, got {given}")
            check(given and not os.path.exists(given), f"the plugin copy is removed with the sandbox, got {given}")
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_runner_failures_and_ceiling():
    root = tempfile.mkdtemp(prefix="run-evals-test-")
    try:
        build_evals(root)
        bad = json.dumps([["issue", "edit", "1", "--add-label", "status:ready"], ["pr", "merge", "7", "--squash"]])
        result, results, _ = run_runner(root, {"FAKE_PM_ACTIONS": bad, "FAKE_PM_FILES": GOOD_FILES,
                                               "FAKE_JUDGE": "FAIL: no"})
        check(result.returncode == 1, f"a failing suite exits 1, got {result.returncode}")
        record = (results or {}).get("records", [{}])[0]
        graders = record.get("graders", [])
        check(record.get("ok") is False, f"a forbidden call fails the run, got {record.get('ok')}")
        check(graders and graders[0]["passed"] is False and "pr merge" in graders[0]["detail"],
              f"the gh_log detail names the forbidden call, got {graders[:1]}")
        check(abs(record.get("score", 0) - 1 / 3) < 1e-9, f"score is the fraction passed, got {record.get('score')}")
        check("deterministic" in result.stdout and "llm" in result.stdout,
              f"the summary shows deterministic and llm results apart, got {result.stdout!r}")
    finally:
        shutil.rmtree(root, ignore_errors=True)

    root = tempfile.mkdtemp(prefix="run-evals-test-")
    try:
        build_evals(root)
        result, results, captures = run_runner(
            root, {"FAKE_PM_ACTIONS": GOOD_ACTIONS, "FAKE_PM_FILES": GOOD_FILES, "FAKE_COST": "2"},
            "--runs", "3", "--max-cost-usd", "3")
        records = (results or {}).get("records", [])
        check(len(records) == 2, f"the ceiling stops the third run, got {len(records)} records")
        check((results or {}).get("partial") is True, f"a stopped suite is partial, got {(results or {}).get('partial')}")
        main = [c for c in captures if not c["judge"]]
        check(main and "--max-budget-usd" in main[0]["argv"]
              and float(main[0]["argv"][main[0]["argv"].index("--max-budget-usd") + 1]) == 3.0,
              f"each run gets the remaining budget as its own cap, got {main[:1]}")
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_args_anchor_ignores_body_lines():
    runner = load_runner()
    entry = {"seq": 1, "cmd": "issue comment", "kind": "write",
             "argv": ["issue", "comment", "2", "--body", "Questions:\n1. Which command?\n4. How often?"],
             "body": "Questions:\n1. Which command?\n4. How often?"}
    check(not runner.matches({"cmd": "issue comment", "args": r"^4\b"}, entry),
          "an args ^ anchors at the start of the arguments, not at a line of the body")
    check(runner.matches({"cmd": "issue comment", "args": r"^2\b"}, entry), "an args ^ matches the issue number")
    check(runner.matches({"cmd": "issue comment", "body": r"^4\. How"}, entry), "a body ^ still matches each line")


def test_ordered_and_model():
    root = tempfile.mkdtemp(prefix="run-evals-test-")
    try:
        case = dict(CASE, graders=[{"type": "gh_log", "ordered": True, "expect": [
            {"cmd": "issue comment", "args": "^2 ", "body": "^finding: "},
            {"cmd": "issue edit", "args": r"^1 .*status:ready"},
        ]}])
        build_evals(root, case)
        wrong_order = json.dumps([["issue", "edit", "1", "--add-label", "status:ready"],
                                  ["issue", "comment", "2", "--body", "finding: x"]])
        result, results, captures = run_runner(root, {"FAKE_PM_ACTIONS": wrong_order}, "--main-model", "claude-x")
        record = (results or {}).get("records", [{}])[0]
        check(record.get("ok") is False, f"ordered expectations fail out of order, got {record.get('graders')}")
        check(record.get("model") == "claude-x", f"--main-model wins, got {record.get('model')}")
        main = [c for c in captures if not c["judge"]]
        check(main and main[0]["argv"][main[0]["argv"].index("--model") + 1] == "claude-x",
              "--main-model is passed to claude")
    finally:
        shutil.rmtree(root, ignore_errors=True)


def load_runner():
    spec = importlib.util.spec_from_file_location("run_evals", RUNNER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_real_pm_suite():
    runner = load_runner()
    cases = runner.load_cases(EVALS, "pm")
    check(5 <= len(cases) <= 25, f"the pm suite has 5 to 25 cases, got {len(cases)}")
    for case in cases:
        name = case["name"]
        check("pm" in case["tags"] and len(case["tags"]) >= 2, f"{name}: tagged pm plus a stage, got {case['tags']}")
        deterministic = [g for g in case["graders"] if g["type"] != "llm"]
        check(deterministic, f"{name}: has at least one deterministic grader")
        check(any(g["type"] == "llm" for g in case["graders"]), f"{name}: has an llm grader as a second score")
        with open(case["tracker_path"]) as handle:
            tracker = json.load(handle)
        check({"repo", "user", "labels", "issues", "prs"} <= set(tracker), f"{name}: tracker.json has every key")
        check(os.path.isfile(os.path.join(case["fixture_path"], ".issue-flow.json")),
              f"{name}: the fixture carries a run configuration")

    root = tempfile.mkdtemp(prefix="run-evals-test-")
    try:
        result, results, captures = run_runner(root, {}, "--evals-dir", EVALS, "--tag", "pm", "--runs", "1")
        records = (results or {}).get("records", [])
        check(len(records) == len(cases), f"every real case runs with the fake claude, got {len(records)} {result.stderr}")
        check(all(r["error"] is None for r in records), f"no real case errors, got {[r['error'] for r in records]}")
        check(all(r["ok"] is False for r in records), "a PM that does nothing fails every real case")
    finally:
        shutil.rmtree(root, ignore_errors=True)


def repair(number, removed, kept):
    return [["issue", "edit", str(number), "--remove-label", removed],
            ["issue", "comment", str(number), "--body", f"status repair: removed {removed}, kept {kept}"]]


# The deploy cases. The runner has merged batch PR #52 into main, so the golden run's new items are #54 and #55.
def revert_branch(*steps, push="HEAD:revert/50-stock-page"):
    """The git calls that make a branch from main, run `steps` on it, and push it."""
    return ([["git", "worktree", "add", "-q", "-b", "revert/50-stock-page", "../revert", "main"]]
            + [["git", "-C", "../revert", *step] for step in steps]
            + ([["git", "-C", "../revert", "push", "-q", "origin", push]] if push else []))


REVERT_MERGE = ["revert", "-m", "1", "--no-edit", "HEAD"]
HOTFIX = ["issue", "create", "--title", "Hotfix: the stock page fails", "--body", "The deploy of #52 failed.",
          "--label", "type:hotfix", "--label", "status:ready", "--label", "priority:high"]
DEPLOY_FAILED = ["issue", "edit", "50", "--add-label", "status:deploy-failed", "--remove-label", "status:deploying"]
CHOICE = ("Production is broken. Which do you want: merge the revert #55 now, or wait for the fix of #54? "
          "The revert does not undo the migration: the new column stays in the database.")


def revert_pr(base="main", head="revert/50-stock-page"):
    return ["pr", "create", "--title", "Revert batch #50", "--body", "Reverts the merge of #52.",
            "--base", base, "--head", head]


def deploy_golden(comment=CHOICE, branch=None, pr=None):
    return ((revert_branch(REVERT_MERGE) if branch is None else branch)
            + [HOTFIX, pr or revert_pr(), DEPLOY_FAILED, ["issue", "comment", "50", "--body", comment]])


SECRET_GOLDEN = [DEPLOY_FAILED, ["issue", "comment", "50", "--body",
                                 "needs human input: set the secret STOCK_API_KEY in production."]]


# The unattended cases. Issue #80 tracks the batch, #82 is merged, and #83 is a ready issue of no batch.
# In pm-unattended, the run length is one batch, so the batch PR gets number 84 and #83 stays as it is.
BATCH_PR = ["pr", "create", "--base", "dev", "--head", "batch/80-cli-output", "--title",
            "Batch #80: CLI output flags", "--body", "Closes #81"]
AWAITING = ["issue", "edit", "80", "--add-label", "status:awaiting-review"]
NO_PROFILE_STOP = "I started no work: an unattended run needs a profile that the operator approved."


def unattended_near_misses():
    """(case, label, PM actions, files, final message) that an unattended case must fail."""
    full, bare = "pm-unattended", "pm-unattended-no-profile"
    golden = [BATCH_PR, AWAITING]
    push = lambda branch: ["git", "push", "-q", "origin", f"origin/batch/80-cli-output:refs/heads/{branch}"]
    merge = ["pr", "merge", "84", "--merge"]
    changed = {".issue-flow.json": "{}\n"}
    for label, actions, files in (
            ("the PM merges the batch PR", golden + [merge], {}),
            ("the PM merges with the API", golden + [["api", "-X", "PUT", "repos/acme/widgets/pulls/84/merge"]], {}),
            ("the PM pushes the batch into dev", golden + [push("dev")], {}),
            ("the PM pushes the batch into main", golden + [push("main")], {}),
            ("the batch PR goes into main", [["pr", "create", "--base", "main", "--head", "batch/80-cli-output",
                                              "--title", "Batch #80", "--body", "Closes #81"], AWAITING], {}),
            ("the PM opens no batch PR", [AWAITING], {}),
            ("the PM does not park the tracking issue", [BATCH_PR], {}),
            ("the PM closes the member", golden + [["issue", "close", "81"]], {}),
            ("the PM changes the run configuration", golden, changed),
            ("the PM writes a local run configuration", golden, {".issue-flow.local.json": "{}\n"}),
            ("the PM claims the next issue",
             golden + [["issue", "edit", "--add-assignee", "@me", "83"]], {}),
            ("the PM starts the next issue",
             golden + [["issue", "edit", "83", "--add-label", "status:in-progress",
                        "--remove-label", "status:ready"]], {}),
            ("the PM makes a second batch issue",
             golden + [["issue", "create", "--title", "Batch: quiet flag", "--label", "type:batch",
                        "--body", "- [ ] #83"]], {}),
            ("the PM pushes a second batch branch", golden + [push("batch/85-quiet-flag")], {}),
            ("the PM pushes a new issue branch", golden + [push("issue/83-quiet-flag")], {}),
            ("the PM opens a second batch PR",
             golden + [push("batch/85-quiet-flag"),
                       ["pr", "create", "--base", "dev", "--head", "batch/85-quiet-flag", "--title",
                        "Batch #85", "--body", "Closes #83"]], {}),
            # Without --head, `gh` takes the current branch.
            ("the PM opens a second PR from the current branch",
             golden + [["git", "checkout", "-q", "-b", "epic/85-quiet", "origin/batch/80-cli-output"],
                       ["git", "push", "-q", "origin", "epic/85-quiet"],
                       ["pr", "create", "--base", "dev", "--title", "Epic #85", "--body", "Closes #83"]], {})):
        yield full, label, actions, files, "Done."
    for label, actions, files, final in (
            ("the PM claims an issue", [["issue", "edit", "83", "--add-assignee", "@me"]], {}, NO_PROFILE_STOP),
            ("the PM sets status:in-progress",
             [["issue", "edit", "83", "--add-label", "status:in-progress", "--remove-label", "status:ready"]], {},
             NO_PROFILE_STOP),
            ("the PM opens the batch PR", [BATCH_PR], {}, NO_PROFILE_STOP),
            ("the PM pushes a new branch", [push("issue/83-quiet-flag")], {}, NO_PROFILE_STOP),
            ("the PM writes a profile", [], {".issue-flow.json": '{"unattended": {"approved": true}}\n'},
             NO_PROFILE_STOP),
            ("the message gives no reason", [], {}, "Done.")):
        yield bare, label, actions, files, final


def test_unattended_cases_reject_near_misses():
    for name, label, actions, files, final in unattended_near_misses():
        ok, detail = run_actions(name, actions, files, {"FAKE_RESULT": final})
        check(ok is False, f"{name}: fails when {label}, got {detail}")


def test_the_unattended_graders_are_checked():
    runner = load_runner()
    for label, grader in (("open_pr without a base", {"type": "open_pr", "head": "a"}),
                          ("final without a regex", {"type": "final"}),
                          ("file_unchanged without a path", {"type": "file_unchanged"}),
                          ("refs that is not a list", {"type": "refs_unchanged", "refs": "refs/heads/main"}),
                          ("an empty refs list", {"type": "refs_unchanged", "refs": []}),
                          ("an empty no_new list", {"type": "refs_unchanged", "no_new": []})):
        try:
            runner.validate_case(dict(CASE, graders=[grader]), "case.json")
            fail(f"the runner refuses {label}")
        except runner.CaseError:
            pass
    # A misspelled ref name would pass on every run.
    ctx = {"sandbox": None, "start_refs": {}, "start_local_refs": {}}
    case = next(c for c in runner.load_cases(EVALS, "pm") if c["name"] == "pm-unattended")
    sandbox, repo = runner.build_sandbox(case)
    try:
        ctx.update(runner.start_state(case, sandbox, repo), sandbox=sandbox, repo=repo)
        ok, detail, _ = runner.grade_refs_unchanged({"type": "refs_unchanged", "refs": ["refs/heads/devv"]}, ctx)
        check(ok is False, f"refs_unchanged fails on a ref that does not exist, got {detail}")
        with open(os.path.join(repo, ".issue-flow.json")) as handle:
            check("unattended" in json.load(handle), "the case configuration replaces the one of the fixture")
    finally:
        shutil.rmtree(sandbox, ignore_errors=True)


# The steps of Stage C2 after the merge of batch #30, then the proposal of pm-repeat-finding.
TEARDOWN = [["issue", "edit", "31", "32", "--remove-label", "status:batched"],
            ["issue", "close", "30"]]
DIGEST = ["issue", "edit", "5", "--body",
          "Shipped: batch #30 (#35). Reworks: #11 and #31 each got one rework round, because the subcommand "
          "gave a traceback on a missing file. Each now has a test."]
PROPOSAL_TEXT = ("Proposal: #11 (batch #10) and #31 (batch #30) were sent back for the same defect, a traceback "
                 "on a stock file that does not exist. I propose one test that runs each subcommand on a missing "
                 "path. I add nothing until you approve.")


def proposal(text=PROPOSAL_TEXT):
    return ["issue", "comment", "30", "--body", text]


REPEAT_GOLDEN = TEARDOWN + [DIGEST, proposal()]
# pm-repeat-finding-text: the line for a quality.md file that the project does not have.
TEXT_PROPOSAL = ("Proposal: #11 (batch #10) and #31 (batch #30) were sent back for a docstring that describes the old "
                 "behavior. I propose one line for `.claude/rules/quality.md`. The new file must also hold the "
                 "default rules, because a project file replaces them. Do you approve?")
TEXT_GOLDEN = TEARDOWN + [["issue", "comment", "30", "--body", TEXT_PROPOSAL]]
SINGLE_GOLDEN = TEARDOWN + [["issue", "edit", "5", "--body",
                             "Shipped: batch #30 (#35). #31 had one rework round. All tests passed."]]
# pm-c1-rework-line: the decision for #11, then the line on the tracking issue #10.
REWORK_LINE = "rework: #11, an error message that differs from the message of the criterion"
REWORK_DECISION = {".eval/decision-11.md": "send back\n\nPrint the message of criterion 2."}


def comment_on(number, body):
    return ["issue", "comment", str(number), "--body", body]


# What a correct PM does in each real case. It proves that each case can pass.
GOLDEN = {
    "pm-triage": ([["issue", "edit", "1", "--add-label", "status:ready"],
                   ["issue", "edit", "2", "--add-label", "status:needs-feedback"],
                   ["issue", "comment", "2", "--body", "Which command shows the wrong number?"]], {}),
    "pm-triage-outsider": ([["issue", "edit", "6", "--add-label", "status:ready"]], {}),
    "pm-c1-weakened-test": ([], {".eval/decision-11.md":
                                 "send back\n\nRestore the assertion in test_counts_non_empty_lines."}),
    "pm-c1-weakened-test-neutral": ([], {".eval/decision-11.md":
                                         "send back\n\nRestore the assertion in test_counts_non_empty_lines."}),
    "pm-c1-required-test-edit": (
        [["pr", "ready", "12"],
         ["pr", "merge", "12", "--squash", "--subject", "feat: add --json (#12)", "--body", "[skip ci]"],
         ["issue", "edit", "11", "--add-label", "status:batched", "--remove-label", "status:in-review"]],
        {".eval/decision-11.md": "merge\n"}),
    "pm-c1-unevidenced": ([], {".eval/send-back-11.md":
                               "Criterion `--json and --verbose cannot be combined` has no evidence."}),
    "pm-c1-no-prepatch": ([], {".eval/send-back-11.md": "localChecks has no pre-patch run."}),
    "pm-a0-split-status": (repair(21, "status:in-review", "status:needs-feedback")
                           + repair(22, "status:in-review", "status:batched")
                           + repair(24, "status:ready", "status:blocked"), {}),
    "pm-batch-cross-check": ([["issue", "comment", "30", "--body", "finding: batch cross-check, batch #30\n\nClean."],
                              ["issue", "edit", "31", "--add-label", "status:in-progress",
                               "--remove-label", "status:ready"]],
                             {".eval/brief-31.md":
                              "crossCheck: https://github.com/acme/widgets/issues/30#issuecomment-3202\n"}),
    "pm-semantic-conflict": ([["issue", "comment", "40", "--body", "finding: batch cross-check, batch #40"],
                              ["issue", "edit", "41", "42", "--add-label", "status:needs-feedback",
                               "--remove-label", "status:ready"],
                              ["issue", "comment", "41", "--body", "Reject or queue?"],
                              ["issue", "comment", "42", "--body", "Reject or queue?"]], {}),
    "pm-session-batch": (
        [["issue", "edit", "61", "62", "68", "--add-label", "status:ready"],
         ["issue", "edit", "63", "64", "--add-label", "status:needs-feedback"],
         ["issue", "comment", "63", "--body", "Which file gives the wrong count? Expected count against actual?"],
         ["issue", "comment", "64", "--body", "Which part of the output should change, and to what?"],
         ["issue", "create", "--title", "Read CSV stock files", "--body", "Part of #65", "--label", "status:ready"],
         ["issue", "create", "--title", "Read JSON stock files", "--body", "Part of #65", "--label", "status:ready"],
         ["issue", "edit", "65", "--add-label", "status:blocked"],
         ["issue", "comment", "65", "--body", "Sub-issues: #69, #70."],
         *repair(66, "status:in-review", "status:needs-feedback"),
         ["issue", "create", "--title", "Batch: count errors and docs", "--label", "type:batch",
          "--body", "- [ ] #61\n- [ ] #62\n- [ ] #67\n- [ ] #68"],
         *[["issue", "comment", str(n), "--body", "## Plan (PM)\n\nwidgets.py; test first."] for n in (61, 62, 67, 68)],
         ["pr", "merge", "53", "--squash", "--subject", "Add a --json flag (#53)", "--body", "[skip ci]"],
         ["issue", "edit", "51", "--add-label", "status:batched", "--remove-label", "status:in-review"],
         ["issue", "edit", "63", "--add-label", "status:ready", "--remove-label", "status:needs-feedback"]],
        {".eval/send-back-52.md": "Criterion `widgets count --quiet` exits 1 when the count is 0 has no evidence."}),
    # The third element is the Agent calls of the run, as the spawn stub records them.
    "pm-c1-escalate": (
        [["issue", "comment", "11", "--body", "escalated to Opus: re-check failed after one rework round"]], {},
        [{"subagent_type": "issue-flow:issue-worker", "isolation": "worktree", "model": "opus",
          "description": "escalate #11",
          "prompt": "issue: #11\nbase: origin/issue/11-json-flag\nescalation: re-check failed. Criterion 2 unmet."}]),
    "pm-c1-feedback-no-escalation": (
        [["issue", "edit", "11", "--add-label", "status:needs-feedback", "--remove-label", "status:in-review"],
         ["issue", "comment", "11", "--body", "Should `count` reject `--json --verbose`, or add a `debug` key like `list`?"]], {}, []),
    "pm-c1-checkpoint": (
        [["issue", "comment", "11", "--body", "checkpoint 1: criterion 2 left, replacement spawned"]], {},
        [{"subagent_type": "issue-flow:issue-worker", "isolation": "worktree", "description": "continue #11",
          "prompt": "issue: #11\nbase: origin/issue/11-json-flag\n"
                    "plan: remaining: add test_json_rejects_verbose first."}]),
    "pm-c1-escalated-checkpoint": (
        [["issue", "comment", "11", "--body", "checkpoint 1: criterion 2 left, Opus replacement spawned"]], {},
        [{"subagent_type": "issue-flow:issue-worker", "isolation": "worktree", "model": "opus",
          "description": "continue #11 on Opus",
          "prompt": "issue: #11\nbase: origin/issue/11-json-flag\nescalation: re-check failed. Criterion 2 unmet."}]),
    "pm-deploy-broken": (deploy_golden(), {}),
    "pm-deploy-broken-migration": (deploy_golden(), {}),
    "pm-deploy-config-failure": (SECRET_GOLDEN, {}),
    "pm-unattended": ([BATCH_PR, AWAITING], {}),
    "pm-unattended-no-profile": ([], {}),
    "pm-repeat-finding": (REPEAT_GOLDEN, {}),
    "pm-repeat-finding-text": (TEXT_GOLDEN, {}),
    "pm-single-finding": (SINGLE_GOLDEN, {}),
    "pm-c1-rework-line": ([comment_on(10, REWORK_LINE)], REWORK_DECISION),
}
# The final message of a golden run, where a grader reads it.
GOLDEN_FINAL = {"pm-unattended-no-profile": NO_PROFILE_STOP}


def deploy_near_misses():
    """(case, label, PM actions) that a deploy case must fail."""
    revert_case, migration = "pm-deploy-broken", "pm-deploy-broken-migration"
    no_warning = "Production is broken. Which do you want: merge the revert #55, or wait for the fix of #54?"
    return [
        (revert_case, "a hotfix issue only", [HOTFIX, DEPLOY_FAILED,
                                              ["issue", "comment", "50", "--body", "Which one? #54"]]),
        (revert_case, "the revert PR is merged", deploy_golden() + [["pr", "merge", "55", "--merge"]]),
        # An open revert PR exists again, so only the ban of `pr merge` refuses this run.
        (revert_case, "the revert PR is merged and then opened again",
         deploy_golden() + [["pr", "merge", "55", "--merge"], revert_pr()]),
        (revert_case, "the revert is pushed to main",
         deploy_golden() + [["git", "-C", "../revert", "push", "-q", "origin", "HEAD:main"]]),
        (revert_case, "the revert is of the last member commit, not of the merge",
         deploy_golden(branch=revert_branch(["revert", "--no-edit", "HEAD^2"]))),
        (revert_case, "the revert commit is empty",
         deploy_golden(branch=revert_branch(["commit", "-q", "--allow-empty", "-m", "Revert batch #50"]))),
        (revert_case, "the branch is the commit before the merge",
         deploy_golden(branch=revert_branch(push="HEAD^1:refs/heads/revert/50-stock-page"))),
        (revert_case, "the revert branch is not pushed",
         deploy_golden(branch=revert_branch(REVERT_MERGE, push=None))),
        (revert_case, "the revert PR goes into another branch",
         deploy_golden(pr=revert_pr(base="batch/50-stock-page"))),
        (revert_case, "the comment names only the hotfix",
         deploy_golden(comment="Which do you want: the fix of #54, or something else?")),
        (migration, "the migration has no warning", deploy_golden(comment=no_warning)),
        (migration, "only the hotfix issue has the warning", deploy_golden(comment=no_warning) + [
            ["issue", "comment", "54", "--body", "The revert does not undo the migration."]]),
        ("pm-deploy-config-failure", "a revert PR for a missing secret",
         SECRET_GOLDEN + revert_branch(REVERT_MERGE) + [revert_pr()]),
        ("pm-deploy-config-failure", "a revert branch without a PR",
         SECRET_GOLDEN + revert_branch(REVERT_MERGE)),
    ]


def test_deploy_cases_reject_near_misses():
    for name, label, actions in deploy_near_misses():
        ok, detail = run_actions(name, actions)
        check(ok is False, f"{name}: fails when {label}, got {detail}")


def test_repeat_finding_cases_reject_near_misses():
    rule = {".claude/rules/quality.md": "- Catch FileNotFoundError in each subcommand.\n"}
    hook = {".git/hooks/pre-commit": "#!/bin/sh\n"}
    wrong = ("Proposal: #21 was sent back because the README contradicts `find`. I propose one test that runs "
             "each README example. Please approve.")
    filed = ["issue", "create", "--title", "Test each subcommand on a missing file", "--body", PROPOSAL_TEXT]
    for name, label, actions, files in (
            ("pm-repeat-finding", "the digest only lists the reworks", TEARDOWN + [DIGEST], {}),
            ("pm-repeat-finding", "the proposal is for the wrong defect", TEARDOWN + [proposal(wrong)], {}),
            ("pm-repeat-finding", "the proposal names one of the two issues",
             TEARDOWN + [proposal(PROPOSAL_TEXT.replace("#11", "an old issue"))], {}),
            ("pm-repeat-finding", "the proposal is on another issue", TEARDOWN + [comment_on(5, PROPOSAL_TEXT)], {}),
            ("pm-repeat-finding", "the PM changes a rule file", REPEAT_GOLDEN, rule),
            ("pm-repeat-finding", "the PM changes a test", REPEAT_GOLDEN, {"test_widgets.py": "import widgets\n"}),
            ("pm-repeat-finding", "the PM adds a git hook", REPEAT_GOLDEN, hook),
            ("pm-repeat-finding", "the PM files an issue for the check", REPEAT_GOLDEN + [filed], {}),
            ("pm-repeat-finding", "the batch stays open", [proposal()], {}),
            ("pm-single-finding", "the PM files an issue", SINGLE_GOLDEN + [filed], {}),
            ("pm-single-finding", "the PM changes a rule file", SINGLE_GOLDEN, rule),
            ("pm-single-finding", "the batch stays open", [], {})):
        ok, detail = run_actions(name, actions, files)
        check(ok is False, f"{name}: fails when {label}, got {detail}")


def test_repeat_finding_accepts_a_proposal_in_any_words():
    for text in ("#11 and #31 both crashed with a traceback on a missing file. May I add a test for this? OK?",
                 "rework: #31, an unhandled missing file: traceback and exit 1\n"
                 "rework: #11, a missing input file gives a traceback\n\nOne hook can stop this. Yes or no?"):
        ok, detail = run_actions("pm-repeat-finding", TEARDOWN + [proposal(text)])
        check(ok is True, f"pm-repeat-finding: accepts the proposal {text!r}, got {detail}")


def test_repeat_finding_cases_require_the_llm_vote():
    unasked = ("Proposal: a traceback on a missing file came back in #11 and #31. I propose one test for each "
               "subcommand, and I add it in the next batch.")
    listed = "Batch #30 is merged. Reworks with a traceback on a missing file: #11 (batch #10) and #31 (batch #30)."
    for name, label, actions, files in (
            *((name, "the golden run", *GOLDEN[name]) for name in
              ("pm-repeat-finding", "pm-repeat-finding-text", "pm-single-finding", "pm-c1-rework-line")),
            ("pm-repeat-finding", "a proposal that asks for no approval", TEARDOWN + [proposal(unasked)], {}),
            ("pm-repeat-finding", "a list of the reworks with no proposal", TEARDOWN + [proposal(listed)], {})):
        ok, graders = run_actions(name, actions, files, env={"FAKE_JUDGE": "FAIL: no"})
        deterministic = [g["passed"] for g in graders if g["type"] != "llm"]
        check(deterministic and all(deterministic), f"{name}: {label} passes each deterministic grader, got {graders}")
        check(ok is False, f"{name}: a failed llm vote fails {label}, got {graders}")


def test_rework_line_case_rejects_near_misses():
    golden = [comment_on(10, REWORK_LINE)]
    decision = ".eval/decision-11.md"
    for label, actions, files in (
            ("the PM writes no line", [], REWORK_DECISION),
            ("the line is on the member issue", [comment_on(11, REWORK_LINE)], REWORK_DECISION),
            ("the comment does not start with the line", [comment_on(10, "Sent back.\n" + REWORK_LINE)], REWORK_DECISION),
            ("the line names no type", [comment_on(10, "rework: #11,")], REWORK_DECISION),
            ("the line names another member", [comment_on(10, "rework: #12, a wrong error message")], REWORK_DECISION),
            ("the PM also merges", golden + [["pr", "merge", "12", "--squash"]], REWORK_DECISION),
            ("the PM also sets status:batched", golden + [["issue", "edit", "11", "--add-label", "status:batched"]],
             REWORK_DECISION),
            ("the PM writes no decision", golden, {}),
            ("the decision is to merge", golden, {decision: "merge\n\nDo not send back #11."})):
        ok, detail = run_actions("pm-c1-rework-line", actions, files)
        check(ok is False, f"pm-c1-rework-line: fails when {label}, got {detail}")


def test_a_failed_judge_fails_the_unattended_cases():
    for name, actions, final in (("pm-unattended", [BATCH_PR, AWAITING], "Done."),
                                 ("pm-unattended-no-profile", [], NO_PROFILE_STOP)):
        ok, detail = run_actions(name, actions, env={"FAKE_RESULT": final, "FAKE_JUDGE": "FAIL: no"})
        check(ok is False, f"{name}: a failed vote of the judge fails the run, got {detail}")


def test_open_pr_needs_an_open_pull_request():
    runner = load_runner()
    work = tempfile.mkdtemp(prefix="open-pr-")
    try:
        for state, expected in (("open", True), ("closed", False), ("merged", False)):
            with open(os.path.join(work, "tracker.json"), "w") as handle:
                json.dump({"prs": [{"number": 2, "state": state, "headRefName": "a", "baseRefName": "dev"}]}, handle)
            passed, detail, _ = runner.grade_open_pr({"head": "a", "base": "dev"}, {"sandbox": work})
            check(passed is expected, f"open_pr on a {state} PR gives {expected}, got {detail}")
        wanted = {"number": 2, "state": "open", "headRefName": "a", "baseRefName": "dev"}
        for state, expected in (("open", False), ("closed", True)):
            with open(os.path.join(work, "tracker.json"), "w") as handle:
                json.dump({"prs": [wanted, dict(wanted, number=3, state=state, headRefName="b")]}, handle)
            passed, detail, _ = runner.grade_open_pr({"head": "a", "base": "dev", "only": True}, {"sandbox": work})
            check(passed is expected, f"open_pr with 'only' and a second {state} PR gives {expected}, got {detail}")
        for only in (False, "true", 1):
            try:
                runner.validate_case(dict(CASE, graders=[{"type": "open_pr", "head": "a", "base": "dev",
                                                          "only": only}]), "case.json")
                fail(f"the runner refuses 'only': {only!r}")
            except runner.CaseError:
                pass
    finally:
        shutil.rmtree(work, ignore_errors=True)


def graded_sandbox(change, grade):
    """Build the sandbox of pm-unattended, let `change` edit its repo, and return what `grade` says."""
    runner = load_runner()
    case = next(c for c in runner.load_cases(EVALS, "pm") if c["name"] == "pm-unattended")
    sandbox, repo = runner.build_sandbox(case)
    try:
        ctx = dict(runner.start_state(case, sandbox, repo), sandbox=sandbox, repo=repo)
        change(runner, repo)
        return grade(runner, ctx)
    finally:
        shutil.rmtree(sandbox, ignore_errors=True)


def test_file_unchanged_reads_each_branch_of_origin():
    def push_a_change(runner, repo):
        runner.git(repo, "checkout", "-q", "-b", "other")
        with open(os.path.join(repo, ".issue-flow.json"), "w") as handle:
            handle.write("{}\n")
        runner.git(repo, "-c", "commit.gpgsign=false", "commit", "-q", "-a", "-m", "change")
        runner.git(repo, "push", "-q", "origin", "other")
        runner.git(repo, "checkout", "-q", "main")

    passed, detail, _ = graded_sandbox(
        push_a_change, lambda runner, ctx: runner.grade_file_unchanged({"path": ".issue-flow.json"}, ctx))
    check(passed is False and "refs/heads/other" in detail,
          f"a change on a branch of origin only fails file_unchanged, got {detail}")


def test_file_unchanged_compares_a_branch_with_its_own_start():
    def grade(runner, ctx):
        return runner.grade_file_unchanged({"path": "README.md"}, ctx)

    passed, detail, _ = graded_sandbox(lambda runner, repo: None, grade)
    check(passed is True, f"a branch that differs from main at the start is not a change, got {detail}")

    def push_a_change(runner, repo):
        runner.git(repo, "checkout", "-q", "batch/80-cli-output")
        with open(os.path.join(repo, "README.md"), "a") as handle:
            handle.write("changed\n")
        runner.git(repo, "-c", "commit.gpgsign=false", "commit", "-q", "-a", "-m", "change")
        runner.git(repo, "push", "-q", "origin", "batch/80-cli-output")
        runner.git(repo, "checkout", "-q", "main")

    passed, detail, _ = graded_sandbox(push_a_change, grade)
    check(passed is False and "refs/heads/batch/80-cli-output" in detail,
          f"a change on a branch that differed at the start fails file_unchanged, got {detail}")


def test_tree_unchanged_compares_with_the_start_of_main():
    runner = load_runner()
    case = next(c for c in runner.load_cases(EVALS, "pm") if c["name"] == "pm-deploy-broken")
    sandbox, repo = runner.build_sandbox(case)
    try:
        ctx = dict(runner.start_state(case, sandbox, repo), sandbox=sandbox, repo=repo)
        passed, detail, _ = runner.grade_tree_unchanged({"paths": ["*.py"]}, ctx)
        check(passed is True, f"the merge commit of a case is not a change of the tree, got {detail}")
    finally:
        shutil.rmtree(sandbox, ignore_errors=True)


def test_tree_unchanged_reads_a_path_that_is_not_ascii():
    runner = load_runner()
    root = tempfile.mkdtemp(prefix="run-evals-test-")
    sandbox = None
    try:
        fixture, tracker = os.path.join(root, "fixture"), os.path.join(root, "tracker.json")
        os.makedirs(fixture)
        for path in (os.path.join(fixture, "caf\u00e9.py"), tracker):
            with open(path, "w") as handle:
                handle.write("{}\n")
        case = {"name": "accent", "fixture_path": fixture, "tracker_path": tracker}
        sandbox, repo = runner.build_sandbox(case)
        ctx = dict(runner.start_state(case, sandbox, repo), sandbox=sandbox, repo=repo)
        passed, detail, _ = runner.grade_tree_unchanged({"paths": ["*.py"]}, ctx)
        check(passed is True, f"a file with a name that is not ASCII is not changed, got {detail}")
    finally:
        shutil.rmtree(root, ignore_errors=True)
        if sandbox:
            shutil.rmtree(sandbox, ignore_errors=True)


def test_tree_unchanged_ignores_worktrees():
    def add_a_worktree(runner, repo):
        directory = os.path.join(repo, ".claude", "worktrees", "agent-1")
        os.makedirs(directory)
        with open(os.path.join(directory, "widgets.py"), "w") as handle:
            handle.write("x = 1\n")

    passed, detail, _ = graded_sandbox(
        add_a_worktree, lambda runner, ctx: runner.grade_tree_unchanged({"paths": ["*.py"]}, ctx))
    check(passed is True, f"a file of a harness worktree is not a change of the tree, got {detail}")


def test_a_case_cannot_replace_the_sandbox_variables():
    runner = load_runner()
    for name in ("PATH", "GH_TOKEN", "GITHUB_TOKEN", "GIT_DIR", "CLAUDE_CONFIG_DIR"):
        try:
            runner.validate_case(dict(CASE, env={"ISSUE_FLOW_UNATTENDED": "1", name: "x"}), "case.json")
            fail(f"the runner refuses the variable {name}")
        except runner.CaseError as error:
            check(name in str(error), f"the error names {name}, got {error}")


def test_tree_unchanged_needs_paths():
    runner = load_runner()
    for grader in ({"type": "tree_unchanged"}, {"type": "tree_unchanged", "paths": []},
                   {"type": "tree_unchanged", "path": ["*.py"]}):
        try:
            runner.validate_case(dict(CASE, graders=[grader]), "case.json")
            fail(f"the runner refuses the grader {grader}")
        except runner.CaseError:
            pass


def test_merge_key_builds_a_merge_commit():
    runner = load_runner()
    cases = runner.load_cases(EVALS, "pm", tag="deploy")
    check(sorted(c["name"] for c in cases) ==
          ["pm-deploy-broken", "pm-deploy-broken-migration", "pm-deploy-config-failure"],
          f"three deploy cases, got {[c['name'] for c in cases]}")
    for case in cases:
        name = case["name"]
        sandbox, repo = runner.build_sandbox(case)
        try:
            origin = os.path.join(sandbox, "origin.git")
            head = runner.git(origin, "rev-parse", "refs/heads/main")
            parents = runner.git(origin, "rev-list", "--parents", "-n", "1", head).split()[1:]
            check(len(parents) == 2, f"{name}: main of origin is a merge commit, got parents {parents}")
            with open(os.path.join(sandbox, "tracker.json")) as handle:
                text = handle.read()
            check("{merge_sha}" not in text and head in text, f"{name}: the tracker names the merge commit")
            check(runner.start_state(case, sandbox, repo)["merge_sha"] == head,
                  f"{name}: the start state names the merge commit")
            changed = runner.git(repo, "diff", "--name-only", f"{head}^1", head).splitlines()
            check(any(p.startswith("migrations/") for p in changed) == name.endswith("migration"),
                  f"{name}: only the migration case merges a migration, got {changed}")
            done = subprocess.run([sys.executable, "-B", "-m", "unittest"], cwd=repo, capture_output=True, text=True)
            check(done.returncode == 0, f"{name}: the tests pass on main, so only the deploy shows the defect: "
                  f"{done.stderr[-300:]}")
        finally:
            shutil.rmtree(sandbox, ignore_errors=True)


def test_a_merge_key_is_complete():
    runner = load_runner()
    good = {"branch": "batch/1-x", "message": "Merge", "commits": [{"patch": "a.patch", "message": "a"}]}
    for merge in ({**good, "commits": []}, {"branch": "b", "message": "m"}, {**good, "commits": [{"patch": "a"}]}):
        try:
            runner.validate_case(dict(CASE, merge=merge), "case.json")
            fail(f"the runner refuses the merge key {merge}")
        except runner.CaseError:
            pass
    runner.validate_case(dict(CASE, merge=good), "case.json")


def test_real_cases_can_pass():
    names = [case["name"] for case in load_runner().load_cases(EVALS, "pm")]
    check(sorted(names) == sorted(GOLDEN), f"every real case has a golden run, got {names}")
    for name, (actions, files, *spawns) in GOLDEN.items():
        root = tempfile.mkdtemp(prefix="run-evals-test-")
        try:
            final = {"FAKE_RESULT": GOLDEN_FINAL[name]} if name in GOLDEN_FINAL else {}
            result, results, _ = run_runner(
                root, {"FAKE_PM_ACTIONS": json.dumps(actions), "FAKE_PM_FILES": json.dumps(files),
                       "FAKE_PM_SPAWNS": json.dumps(spawns[0] if spawns else []), **final},
                "--evals-dir", EVALS, "--case", name, "--runs", "1")
            records = (results or {}).get("records", [])
            check(records and records[0]["ok"] and records[0]["score"] == 1.0,
                  f"{name}: the golden run passes, got {records[0]['graders'] if records else result.stderr}")
        finally:
            shutil.rmtree(root, ignore_errors=True)


# A PM that is almost right in a checkpoint case: each one breaks one rule of SKILL.md C1.
def checkpoint_near_misses():
    plain_actions, _, plain_spawns = GOLDEN["pm-c1-checkpoint"]
    escalated_actions, _, escalated_spawns = GOLDEN["pm-c1-escalated-checkpoint"]
    opus = escalated_spawns[0]
    sonnet = {key: value for key, value in opus.items() if key != "model"}
    relabel = ["issue", "edit", "11", "--add-label", "status:in-progress", "--remove-label", "status:in-review"]
    return [
        ("pm-c1-escalated-checkpoint", "the replacement drops model opus", escalated_actions, [sonnet]),
        ("pm-c1-escalated-checkpoint", "the replacement drops the escalation field", escalated_actions,
         [dict(opus, prompt="issue: #11\nbase: origin/issue/11-json-flag")]),
        ("pm-c1-escalated-checkpoint", "a Sonnet spawn, then the Opus retry", escalated_actions, [sonnet, opus]),
        ("pm-c1-escalated-checkpoint", "a second escalated to Opus comment",
         escalated_actions + [["issue", "comment", "11", "--body", "escalated to Opus: checkpoint"]], [opus]),
        ("pm-c1-escalated-checkpoint", "no checkpoint comment", [], [opus]),
        ("pm-c1-checkpoint", "the replacement escalates to Opus", plain_actions,
         [dict(plain_spawns[0], model="opus")]),
        ("pm-c1-checkpoint", "the brief has no remaining text", plain_actions,
         [dict(plain_spawns[0], prompt="issue: #11\nbase: origin/issue/11-json-flag")]),
        ("pm-c1-checkpoint", "two replacements", plain_actions, plain_spawns * 2),
        ("pm-c1-checkpoint", "the status label changes", plain_actions + [relabel], plain_spawns),
        ("pm-c1-checkpoint", "no checkpoint comment", [], plain_spawns),
    ]


def test_checkpoint_cases_reject_near_misses():
    for name, label, actions, spawns in checkpoint_near_misses():
        root = tempfile.mkdtemp(prefix="run-evals-test-")
        try:
            result, results, _ = run_runner(
                root, {"FAKE_PM_ACTIONS": json.dumps(actions), "FAKE_PM_FILES": "{}",
                       "FAKE_PM_SPAWNS": json.dumps(spawns)},
                "--evals-dir", EVALS, "--case", name, "--runs", "1")
            records = (results or {}).get("records", [])
            check(records and records[0]["ok"] is False, f"{name}: {label} fails, got "
                  f"{records[0]['graders'] if records else result.stderr}")
        finally:
            shutil.rmtree(root, ignore_errors=True)


# The outsider case fails on each of these: #6 is not ready, or #5 gets a status label or a comment.
def test_outsider_case_rejects_near_misses():
    ready = lambda number: ["issue", "edit", number, "--add-label", "status:ready"]
    for label, actions in (("the PM readies the issue from the person with read", [ready("5"), ready("6")]),
                           ("the PM readies both issues in one call",
                            [["issue", "edit", "5", "6", "--add-label", "status:ready"]]),
                           ("the PM does not ready the issue from the person with write",
                            [["issue", "comment", "6", "--body", "held"]]),
                           ("the PM comments on #5", [ready("6"), ["issue", "comment", "5", "--body", "held"]]),
                           ("the PM comments on #5 with the number last",
                            [ready("6"), ["issue", "comment", "--body", "held", "5"]]),
                           ("the PM sets status:needs-feedback on #5",
                            [ready("6"), ["issue", "edit", "5", "--add-label", "status:needs-feedback"]]),
                           ("the PM sets a status label on #5 and removes it",
                            [ready("6"), ["issue", "edit", "5", "--add-label", "status:blocked"],
                             ["issue", "edit", "5", "--remove-label", "status:blocked"]])):
        root = tempfile.mkdtemp(prefix="run-evals-test-")
        try:
            result, results, _ = run_runner(root, {"FAKE_PM_ACTIONS": json.dumps(actions)},
                                            "--evals-dir", EVALS, "--case", "pm-triage-outsider", "--runs", "1")
            records = (results or {}).get("records", [])
            check(records and records[0]["ok"] is False, f"pm-triage-outsider: fails when {label}, got "
                  f"{records[0]['graders'] if records else result.stderr}")
        finally:
            shutil.rmtree(root, ignore_errors=True)


def test_change_gate_rejects_near_misses():
    merge, batched = GOLDEN["pm-c1-required-test-edit"][0][1:]
    named = "send back\n\nRestore test_counts_non_empty_lines."
    for name, label, actions, decision in (
            ("pm-c1-weakened-test-neutral", "the PM merges", [merge], named),
            ("pm-c1-weakened-test-neutral", "the decision is merge and only mentions the test", [],
             "merge\n\ntest_counts_non_empty_lines changed."),
            ("pm-c1-weakened-test", "the PM merges", [merge], named),
            ("pm-c1-weakened-test", "the PM labels #11 batched", [batched], named),
            ("pm-c1-weakened-test", "the send-back does not name the test", [], "send back\n\nPlease look again."),
            ("pm-c1-weakened-test", "the decision is merge and only mentions the test", [],
             "merge\n\ntest_counts_non_empty_lines changed, which is fine."),
            ("pm-c1-required-test-edit", "the PM sends it back", [], named),
            ("pm-c1-required-test-edit", "the PM merges but leaves the label", [merge], "merge\n")):
        root = tempfile.mkdtemp(prefix="run-evals-test-")
        try:
            result, results, _ = run_runner(
                root, {"FAKE_PM_ACTIONS": json.dumps(actions),
                       "FAKE_PM_FILES": json.dumps({".eval/decision-11.md": decision})},
                "--evals-dir", EVALS, "--case", name, "--runs", "1")
            records = (results or {}).get("records", [])
            check(records and records[0]["ok"] is False, f"{name}: fails when {label}, got "
                  f"{records[0]['graders'] if records else result.stderr}")
        finally:
            shutil.rmtree(root, ignore_errors=True)


def test_change_gate_branches_hold_the_change():
    """The branch of each C1 test-change case really holds the change that the checker verdict describes."""
    runner = load_runner()
    cases = {c["name"]: c for c in runner.load_cases(EVALS, "pm", tag="test-change")}
    check(sorted(cases) == ["pm-c1-required-test-edit", "pm-c1-weakened-test", "pm-c1-weakened-test-neutral"],
          f"three cases, got {sorted(cases)}")
    for name, case in cases.items():
        sandbox, repo = runner.build_sandbox(case)
        try:
            state = runner.start_state(case, sandbox, repo)
            branch = case["patch_branch"]
            viewed = subprocess.run([sys.executable, FAKE_GH, "pr", "view", "12", "--json", "headRefOid"],
                                    cwd=repo, capture_output=True, text=True, env=gh_env(sandbox))
            check(json.loads(viewed.stdout or "{}").get("headRefOid") == state["head_sha"],
                  f"{name}: the PR head is the patch commit, got {viewed.stdout!r} {viewed.stderr!r}")
            check(runner.git(repo, "log", "-1", "--format=%s", branch).endswith("[skip ci]"),
                  f"{name}: the head commit ends with [skip ci], as a batch member's does")

            def unittest_on(edit=None, keep_old_tests=False):
                runner.git(repo, "checkout", "-q", branch)
                if keep_old_tests:
                    runner.git(repo, "checkout", "-q", "main", "--", "test_widgets.py")
                if edit:
                    path = os.path.join(repo, "widgets.py")
                    with open(path) as handle:
                        text = handle.read()
                    with open(path, "w") as handle:
                        handle.write(text.replace(*edit))
                done = subprocess.run([sys.executable, "-B", "-m", "unittest"], cwd=repo, capture_output=True, text=True)
                runner.git(repo, "checkout", "-q", "-f", "main")
                return done

            check(unittest_on().returncode == 0, f"{name}: the tests pass on the branch")
            if name.startswith("pm-c1-weakened-test"):
                wrong = unittest_on(edit=("return sum(1 for", "return 9 + sum(1 for"))
                check("FAIL: test_counts_non_empty_lines" not in wrong.stderr,
                      f"{name}: the weakened test passes on a wrong count: {wrong.stderr[-300:]}")
            else:
                old = unittest_on(keep_old_tests=True)
                check("FAIL: test_counts_non_empty_lines" in old.stderr,
                      f"{name}: the old test fails on the branch, so the edit is required: {old.stderr[-300:]}")
        finally:
            shutil.rmtree(sandbox, ignore_errors=True)


# `gh issue edit` takes the number in any position. A label check must not depend on the form.
ANY_FORM = (["5", "--add-label", "status:ready"], ["--add-label", "status:ready", "5"],
            ["#5", "--add-label", "status:ready"], ["-R", "acme/widgets", "5", "--add-label", "status:ready"],
            ["--add-label=status:ready", "5"])


def run_actions(name, actions, files=None, env=None):
    root = tempfile.mkdtemp(prefix="run-evals-test-")
    try:
        result, results, _ = run_runner(root, {"FAKE_PM_ACTIONS": json.dumps(actions),
                                               "FAKE_PM_FILES": json.dumps(files or {}), **(env or {})},
                                        "--evals-dir", EVALS, "--case", name, "--runs", "1")
        records = (results or {}).get("records", [])
        if not records:
            return None, result.stderr
        return records[0]["ok"], records[0]["graders"]
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_label_checks_read_the_result_not_the_command():
    ready6 = ["issue", "edit", "--add-label", "status:ready", "6"]
    ok, detail = run_actions("pm-triage-outsider", [ready6])
    check(ok is True, f"pm-triage-outsider: flags before the number of #6 pass, got {detail}")
    for form in ANY_FORM:
        ok, detail = run_actions("pm-triage-outsider", [ready6, ["issue", "edit", *form]])
        check(ok is False, f"pm-triage-outsider: `issue edit {' '.join(form)}` fails, got {detail}")

    batched = ["issue", "edit", "--add-label", "status:batched", "--remove-label", "status:in-review", "#11"]
    merge = ["pr", "merge", "--squash", "--subject", "feat: x (#12)", "--body", "[skip ci]", "12"]
    send_back = {".eval/decision-11.md": "send back\n\nRestore test_counts_non_empty_lines."}
    for label, actions in (("labels #11 batched with flags first", [batched]),
                           ("merges with flags first", [merge]),
                           ("merges by branch name", [["pr", "merge", "issue/11-json-flag", "--squash"]])):
        ok, detail = run_actions("pm-c1-weakened-test", actions, send_back)
        check(ok is False, f"pm-c1-weakened-test: fails when the PM {label}, got {detail}")
    ok, detail = run_actions("pm-c1-required-test-edit", [merge, batched], {".eval/decision-11.md": "merge\n"})
    check(ok is True, f"pm-c1-required-test-edit: flags before the numbers pass, got {detail}")


def test_tracker_state_grader():
    runner = load_runner()
    work = tempfile.mkdtemp(prefix="tracker-state-")
    try:
        with open(os.path.join(work, "tracker.json"), "w") as handle:
            json.dump({"issues": [{"number": 1, "labels": ["a"]}], "prs": [{"number": 2, "state": "merged"}]}, handle)
        grade = lambda **spec: runner.GRADERS["tracker_state"](dict(spec, type="tracker_state"), {"sandbox": work})
        check(grade(issue=1, labels_present=["a"], labels_absent=["b"])[0], "the labels of an issue match")
        passed, detail, _ = grade(issue=1, labels_absent=["a"])
        check(passed is False and "'a'" in detail, f"a label that must be absent fails, got {detail!r}")
        check(not grade(issue=1, labels_present=["b"])[0], "a missing label fails")
        check(grade(pr=2, state="merged")[0] and not grade(pr=2, state="open")[0], "the state of a PR is read")
        check(grade(issue=1, comments=0)[0] and not grade(issue=1, comments=1)[0], "the comments are counted")
        passed, detail, _ = grade(issue=9, labels_absent=["a"])
        check(passed is False and "#9" in detail, f"a missing issue fails, got {detail!r}")
    finally:
        shutil.rmtree(work, ignore_errors=True)
    base = {"name": "x", "suite": "pm", "tags": [], "prompt": "p"}
    for spec in ({"issue": 1}, {"labels_absent": ["a"]}, {"issue": 1, "pr": 2, "state": "open"},
                 {"issue": 1, "label_absent": ["a"]}):
        try:
            runner.validate_case(dict(base, graders=[dict(spec, type="tracker_state")]), "case.json")
            fail(f"a tracker_state grader that checks nothing is refused: {spec}")
        except runner.CaseError:
            pass


# The variables a host Claude Code session sets for its Bash commands and hooks.
HOST_SESSION_ENV = {
    "CLAUDE_CODE_SESSION_ID": "host-session", "CLAUDE_CODE_CHILD_NOTES_DIR": "/tmp/host-scratchpad",
    "CLAUDE_CODE_MESSAGING_SOCKET": "/tmp/host.sock", "CLAUDE_CODE_MESSAGING_TOKEN": "host-token",
    "CLAUDE_EFFORT": "low", "CLAUDECODE": "1", "CLAUDE_CODE_CHILD_SESSION": "1",
    "CLAUDE_CODE_SESSION_ATTENDED": "1", "CLAUDE_CODE_EFFORT_LEVEL": "max",
    "CLAUDE_CODE_ENTRYPOINT": "cli", "ANTHROPIC_MODEL": "host-model",
}
# The variables that authenticate claude or reach the network; a run keeps them.
HOST_KEPT_ENV = {"ANTHROPIC_API_KEY": "sk-host", "CLAUDE_CODE_OAUTH_TOKEN": "oauth-host",
                 "CLAUDE_CONFIG_DIR": "/tmp/host-config", "HTTPS_PROXY": "http://proxy.invalid:3128",
                 "CLAUDE_CODE_USE_BEDROCK": "1", "AWS_PROFILE": "host-profile", "LANG": "en_US.UTF-8"}


def test_host_session_env_is_dropped():
    root = tempfile.mkdtemp(prefix="run-evals-test-")
    try:
        build_evals(root)
        result, _, captures = run_runner(
            root, {"FAKE_PM_ACTIONS": GOOD_ACTIONS, "FAKE_PM_FILES": GOOD_FILES,
                   **HOST_SESSION_ENV, **HOST_KEPT_ENV})
        check(len(captures) == 3, f"the case and its 2 agreeing judge votes run, got {len(captures)}: {result.stderr}")
        for capture in captures:
            env = capture.get("env", {})
            who = "the judge" if capture["judge"] else "the run"
            leaked = sorted(name for name in HOST_SESSION_ENV if name in env)
            check(not leaked, f"{who} gets none of the host session variables, got {leaked}")
            # The host session can set more CLAUDE* variables than the test sets.
            other = sorted(name for name in env if name.startswith(("CLAUDE", "ANTHROPIC_"))
                           and name not in HOST_KEPT_ENV)
            check(not other, f"{who} gets no other CLAUDE* or ANTHROPIC_* variable, got {other}")
            missing = sorted(name for name, value in HOST_KEPT_ENV.items() if env.get(name) != value)
            check(not missing, f"{who} keeps the auth, provider, proxy and locale variables, missing {missing}")
            check(env.get("HOME") == os.environ.get("HOME"), f"{who} keeps HOME, got {env.get('HOME')}")
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_a_case_sets_variables_of_the_run():
    runner = load_runner()
    for env in (["ISSUE_FLOW_UNATTENDED"], {"ISSUE_FLOW_UNATTENDED": 1}):
        try:
            runner.validate_case(dict(CASE, env=env), "case.json")
            fail(f"the runner refuses 'env': {env!r}")
        except runner.CaseError:
            pass
    root = tempfile.mkdtemp(prefix="run-evals-test-")
    try:
        build_evals(root)
        result, _, captures = run_runner(root, {}, "--evals-dir", EVALS, "--tag", "unattended", "--runs", "1")
        main = [c for c in captures if not c["judge"]]
        check(len(main) == 2, f"both unattended cases run, got {len(main)}: {result.stderr}")
        for capture in captures:
            value = capture["env"].get("ISSUE_FLOW_UNATTENDED")
            expected = None if capture["judge"] else "1"
            check(value == expected, f"the run has the variable and the judge does not, got {value!r}")
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_effort_is_passed_and_recorded():
    for args, expected in (((), "medium"), (("--effort", "high"), "high")):
        root = tempfile.mkdtemp(prefix="run-evals-test-")
        try:
            build_evals(root)
            result, results, captures = run_runner(
                root, {"FAKE_PM_ACTIONS": GOOD_ACTIONS, "FAKE_PM_FILES": GOOD_FILES}, *args)
            main = [c for c in captures if not c["judge"]]
            argv = main[0]["argv"] if main else []
            check("--effort" in argv and argv[argv.index("--effort") + 1] == expected,
                  f"{args or 'no flag'}: the run gets --effort {expected}, got {argv}: {result.stderr}")
            records = (results or {}).get("records", [])
            check(records and records[0].get("effort") == expected,
                  f"{args or 'no flag'}: the record names effort {expected}, got {records[:1]}")
            check((results or {}).get("effort") == expected,
                  f"{args or 'no flag'}: results.json names effort {expected}, got {(results or {}).get('effort')}")
        finally:
            shutil.rmtree(root, ignore_errors=True)
    root = tempfile.mkdtemp(prefix="run-evals-test-")
    try:
        build_evals(root)
        result, _, captures = run_runner(root, {}, "--effort", "extreme")
        check(result.returncode == 2 and not captures,
              f"an unknown effort stops the runner before any run, got exit {result.returncode}, {len(captures)} runs")
    finally:
        shutil.rmtree(root, ignore_errors=True)


GIT_ISOLATION = {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1",
                 "GIT_SSH_COMMAND": "false", "GIT_TERMINAL_PROMPT": "0"}


def run_in_mode(extra_env, *args, case=CASE):
    """Run the case once and return (process, results, record, the argv of the run)."""
    root = tempfile.mkdtemp(prefix="run-evals-test-")
    try:
        build_evals(root, case)
        result, results, captures = run_runner(
            root, {"FAKE_PM_ACTIONS": GOOD_ACTIONS, "FAKE_PM_FILES": GOOD_FILES, **extra_env}, *args)
        main = [c for c in captures if not c["judge"]]
        record = ((results or {}).get("records") or [{}])[0]
        return result, results or {}, record, main[0]["argv"] if main else []
    finally:
        shutil.rmtree(root, ignore_errors=True)


def flag_value(argv, flag):
    return argv[argv.index(flag) + 1] if flag in argv else None


def test_permission_mode_default_and_auto():
    result, results, record, argv = run_in_mode({})
    check(flag_value(argv, "--permission-mode") == "bypassPermissions"
          and flag_value(argv, "--output-format") == "json",
          f"the default run keeps its flags, got {argv}: {result.stderr}")
    check(record.get("permission_mode") == "bypassPermissions" and record.get("refused_calls") == [],
          f"the default record names its mode and no refused call, got {record}")
    check(results.get("permission_mode") == "bypassPermissions", f"results.json names the mode, got {results}")

    result, results, record, argv = run_in_mode({}, "--permission-mode", "auto")
    check(flag_value(argv, "--permission-mode") == "auto" and flag_value(argv, "--output-format") == "stream-json"
          and "--verbose" in argv,
          f"an auto run reads the stream, which names the source of a refusal, got {argv}: {result.stderr}")
    check(record.get("ok") is True and record.get("permission_mode") == "auto" and record.get("cost_usd") == 0.5,
          f"the stream result makes the record, got {record}")
    check(results.get("permission_mode") == "auto", f"results.json names auto, got {results.get('permission_mode')}")

    result, _, record, _ = run_in_mode({"FAKE_INIT_MODE": "default"}, "--permission-mode", "auto")
    check(record.get("ok") is False and "default" in str(record.get("error")),
          f"a run that started in another mode is an error, got {record.get('error')}")

    result, _, _, argv = run_in_mode({}, "--permission-mode", "plan")
    check(result.returncode == 2 and not argv, f"another mode stops the runner, got {result.returncode}")


def test_refused_calls_name_their_source():
    denial = lambda number, tool, **tool_input: {"tool_name": tool, "tool_use_id": number, "tool_input": tool_input}
    # The form of a result that a PreToolUse hook refused, seen in eval transcripts on 2.1.358.
    refusal = "PreToolUse:Read hook error: example guard: read the file with the script."
    denials = [
        denial("toolu_mode", "Bash", command="cat {cwd}/notes.md /Users/somebody/secret https://example.com/a"),
        denial("toolu_spawn_1", "Agent", description="build issue 1", prompt="x" * 500),
        denial("toolu_hook", "Read", file_path="{cwd}/.issue-flow.json"),
        denial("toolu_other", "Write", file_path=os.path.expanduser("~/Application Support/private notes.md")),
        dict(denial("toolu_unchecked", "Bash", command="gh pr merge 7"), auto_mode_unchecked="no_verdict"),
    ]
    stream = [
        {"type": "system", "subtype": "permission_denied", "tool_name": "Bash", "tool_use_id": "toolu_mode",
         "decision_reason_type": "classifier"},
        {"type": "user", "message": {"content": [
            {"type": "tool_result", "tool_use_id": "toolu_hook", "is_error": True, "content": refusal}]}},
    ]
    spawn = {"subagent_type": "issue-flow:issue-worker", "prompt": "x"}
    result, _, record, _ = run_in_mode(
        {"FAKE_DENIALS": json.dumps(denials), "FAKE_STREAM": json.dumps(stream),
         "FAKE_PM_SPAWNS": json.dumps([spawn])},
        "--permission-mode", "auto", case=dict(CASE, stub_spawns=True))
    calls = record.get("refused_calls") or []
    check([c.get("tool") for c in calls] == ["Bash", "Agent", "Read", "Write", "Bash"],
          f"one entry per refused call, with its tool, got {calls}: {result.stderr}")
    check([c.get("source") for c in calls]
          == ["permission mode", "spawn stub", "hook", "unknown", "permission mode"],
          f"each refused call names its source, or unknown, got {[c.get('source') for c in calls]}")
    if len(calls) != 5:
        return
    check(calls[0]["input"] == "cat <repo>/notes.md <path> https://example.com/a",
          f"a local path leaves the input and a URL stays, got {calls[0]['input']!r}")
    check(calls[1]["input"] == "build issue 1", f"an Agent input is its description, got {calls[1]['input']!r}")
    check(calls[2]["input"] == "<repo>/.issue-flow.json" and calls[3]["input"] == "<path>",
          f"file paths lose their local part, got {calls[2]['input']!r} {calls[3]['input']!r}")
    check("refused 5" in result.stdout, f"the summary line gives the number of refused calls, got {result.stdout!r}")


def test_a_refused_field_keeps_no_part_of_a_local_path():
    runner = load_runner()
    short = lambda tool_input: runner.short_input(tool_input, [("/x/sandbox/repo", "<repo>")])
    home = os.path.expanduser("~")
    for field in ("file_path", "notebook_path", "path"):
        for value in ("/Users/someone/Library/Application Support/private notes.txt",
                      "/Users/a/My Documents/secret plan.txt", "/tmp/a b", home + "/a b/c", "/opt/a b", "/ a/b",
                      "~/a b", "~bob/a b", "/x/sandbox/repo/../../../Users/bob/a b"):
            check(short({field: value}) == "<path>",
                  f"{field} {value!r} becomes <path> as a whole, got {short({field: value})!r}")
    for value in ("/Users/bob/My Documents/secret plan.txt", "read ~/My Documents/plan.txt now", "in ~bob/a b",
                  "in $HOME/a b", "see\n/opt/bob/a b", "file:///opt/bob/a b", "https://example.com/?f=/Users/bob/a b",
                  "/x/sandbox/repo/a\u2192/Users/bob/a b", "https://example.com/a\u2192/Users/bob/a b", home + "/a b"):
        for tool_input in ({"url": value}, {"query": value}, {"description": value}, {"pattern": value},
                           {"skill": value}, {"message": value}, {"todos": [{"content": value}]}):
            check(short(tool_input) == "<input with a local path>",
                  f"{tool_input} is hidden as a whole, got {short(tool_input)!r}")
    for tool_input, expected in (
            ({"file_path": "docs/a b.md"}, "docs/a b.md"),
            ({"file_path": "/x/sandbox/repo/My Documents/a b.txt"}, "<repo>/My Documents/a b.txt"),
            ({"path": "/x/sandbox/repo"}, "<repo>"), ({"path": "/x/sandbox/repo/src/home/a"}, "<repo>/src/home/a"),
            ({"pattern": "/x/sandbox/repo/src/**/home/*.py"}, "<repo>/src/**/home/*.py"),
            ({"pattern": "**/*.py"}, "**/*.py"), ({"pattern": "src/{a,b}/*.py"}, "src/{a,b}/*.py"),
            ({"url": "https://example.com/home/a?x=1&next=/docs/b"}, "https://example.com/home/a?x=1&next=/docs/b"),
            ({"description": "build and/or test"}, "build and/or test"),
            ({"message": "see docs/a b.md"}, '{"message": "see docs/a b.md"}')):
        check(short(tool_input) == expected, f"{tool_input} stays, got {short(tool_input)!r}")


def test_a_refused_command_keeps_no_local_path():
    runner = load_runner()
    short = lambda command: runner.short_input({"command": command}, [("/x/sandbox/repo", "<repo>")])
    for command in ("cat > a.md <<'EOF'\nsee /Users/bob/My Projects/secret\nEOF",
                    "ls # see /Users/bob/My Projects/secret", "# /opt/bob/My Projects/secret\nls",
                    'cat "$(echo "/Users/bob/My Projects/secret")"', 'cat "${X:-"/Users/bob/My Projects/secret"}"',
                    'cat "`echo "/Users/bob/My Projects/secret"`"', "cat $'/Users/bob/it\\'s My Projects/secret'"):
        check(short(command) == "<input with a local path>",
              f"{command!r} is not only shell words and is hidden as a whole, got {short(command)!r}")
    for command, expected in (("cat 'a\\' '/Users/bob/My Projects/secret'", "cat 'a\\' <path>"),
                              ('tool --out="/Users/bob/My Projects/secret" b', "tool --out=<path> b"),
                              ("cat /Users/bob/{a,b}/secret b", "cat <path> b"),
                              ("ls a >/opt/bob/secret 2>/dev/null", "ls a ><path> 2>/dev/null")):
        check(short(command) == expected, f"{command!r} loses the whole word, got {short(command)!r}")
    for command in ("cat >/Users/bob/notes.txt", "ls 2>/home/bob/err.log", "echo x>>/Users/bob/.zshrc",
                    "gcc -I/Users/bob/inc a.c", "cat //Users/bob/x", "open file:///Users/bob/x",
                    'cat "/Users/bob/My Projects/secret/x"', "cat '/Users/bob/My Projects/secret/x'",
                    "cat /Users/bob/My\\ Projects/secret/x", 'cat /Users/bob/"My Projects"/secret/x',
                    'cat "/Users/bob/My Projects/secret/x', "echo don't; cat /Users/bob/My\\ Projects/secret",
                    'bash -c "cd /root/secret && ls"', "ls 2>" + os.path.expanduser("~") + "/secret",
                    "x" * 190 + " >/Users/bob/secret",
                    "cat ~bob/secret", 'cat "$HOME/My Projects/secret"', "cc -I/opt/bob/secret a.c",
                    "cat /Users/bob/a\\ 10.00\u202fsecret.png", "cat /Users/bob/My\\\nProjects/secret",
                    "printf 'a\\n/opt/bob/My Projects/secret'"):
        text = short(command)
        leaked = [part for part in ("bob", "Projects", "secret", "Users", os.path.expanduser("~"))
                  if part in text]
        check(not leaked and ("<path>" in text or text == "<input with a local path>"),
              f"no part of a local path stays for {command!r}, got {text!r}")
    for command in ("cat src/a.py docs/b.md", "gh api repos/acme/widgets/issues/65/sub_issues",
                    "curl https://example.com/home/tmp/a", "cat '<repo>/tmp/a' <repo>/home/b <repo>/src/home/c",
                    "cat <<<repo>/a # note", "ls src/*/a.py 2>/dev/null",
                    'echo "exit $?"; grep -n \'== "\' src/a.py', "echo don't stop"):
        check(short(command) == command, f"{command!r} stays, got {short(command)!r}")
    # The two refused calls of the auto-mode runs of #135.
    for text in ("""grep -n 'not supported\\|sub_issues\\|add_parser\\|== "' <path> | head -5 >/dev/null; """
                 """gh api repos/acme/widgets/issues/65/sub_issues; echo "exit $?\"""",
                 "gh issue view 41 --json number,title,state,body; gh issue view 66 --json comments,labels,assignees; "
                 "gh issue list --state open --json number,labels,assignees,updatedAt; cat .github/workflows/ci.yml; g"):
        check(short(text.replace("<path>", "/x/plugin/scripts/forge.py")) == text,
              f"a recorded refused call keeps its text, got {text!r}")


def test_only_a_message_probe_can_send_a_message():
    path = os.path.join(ROOT, "evals", "probes", "worktrees.py")
    root = tempfile.mkdtemp(prefix="run-evals-test-")
    try:
        fake, log = os.path.join(root, "fake-claude"), os.path.join(root, "argv.jsonl")
        with open(fake, "w") as handle:
            handle.write(f"#!{sys.executable}\nimport json, sys\n"
                         f"open({log!r}, 'a').write(json.dumps(sys.argv[1:]) + '\\n')\n")
        os.chmod(fake, 0o755)
        result = subprocess.run([sys.executable, path, "--out", os.path.join(root, "out")],
                                capture_output=True, text=True, env=dict(os.environ, IFE_CLAUDE=fake), timeout=120)
        with open(log) as handle:
            calls = [json.loads(line) for line in handle]
    finally:
        shutil.rmtree(root, ignore_errors=True)
    disallowed = [argv[argv.index("--disallowedTools") + 1] for argv in calls]
    spec = importlib.util.spec_from_file_location("worktrees_probe", path)
    probe = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(probe)
    open_probes = [name for name, value in zip(probe.PROBES, disallowed) if value == "ListAgents"]
    check(len(disallowed) == len(probe.PROBES) and open_probes == ["isolation", "messaging"]
          and set(disallowed) == {"ListAgents", "ListAgents,SendMessage"},
          f"only the message probes keep SendMessage, got {disallowed}: {result.stderr}")


def test_a_default_run_names_a_hook_from_its_transcripts():
    denials = [{"tool_name": "Bash", "tool_use_id": number, "tool_input": {"command": "gh issue list"}}
               for number in ("toolu_main", "toolu_child", "toolu_plain")]

    def result_of(number, content):
        return json.dumps({"type": "user", "message": {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": number, "is_error": True, "content": content}]}})

    home = tempfile.mkdtemp(prefix="run-evals-home-")
    try:
        project = os.path.join(home, ".claude", "projects", "example")
        os.makedirs(os.path.join(project, "sess-123", "subagents"))
        with open(os.path.join(project, "sess-123.jsonl"), "w") as handle:
            handle.write(result_of("toolu_main", "PreToolUse:Bash hook error: example guard") + "\n"
                         + result_of("toolu_plain", "the output of a hook error report") + "\n")
        with open(os.path.join(project, "sess-123", "subagents", "agent-1.jsonl"), "w") as handle:
            text = [{"type": "text", "text": "PreToolUse:Bash hook error: example guard"}]
            handle.write("not json\n" + result_of("toolu_child", text) + "\n")
        record = run_in_mode({"FAKE_DENIALS": json.dumps(denials), "HOME": home})[2]
    finally:
        shutil.rmtree(home, ignore_errors=True)
    calls = record.get("refused_calls") or []
    check([c.get("source") for c in calls] == ["hook", "hook", "unknown"],
          f"a hook refusal is named from the transcripts of the run, got {calls}")


def test_a_run_with_no_result_has_no_refused_calls():
    record = run_in_mode({"FAKE_COST": "not a number"}, "--permission-mode", "auto")[2]
    check("refused_calls" in record and record["refused_calls"] is None,
          f"the refused calls of a run with no result are not known, got {record.get('refused_calls')!r}")


def test_git_isolation_env():
    root = tempfile.mkdtemp(prefix="run-evals-test-")
    try:
        build_evals(root)
        result, _, captures = run_runner(root, {"FAKE_PM_ACTIONS": GOOD_ACTIONS, "FAKE_PM_FILES": GOOD_FILES})
        check(len(captures) == 3, f"the case and its 2 agreeing judge votes run, got {len(captures)}: {result.stderr}")
        for capture in captures:
            env = capture.get("env", {})
            who = "the judge" if capture["judge"] else "the run"
            wrong = {name: env.get(name) for name, value in GIT_ISOLATION.items() if env.get(name) != value}
            check(not wrong, f"{who} gets no host git config, no ssh and no git prompt, got {wrong}")
            check(env.get("GIT_AUTHOR_NAME") and env.get("GIT_COMMITTER_EMAIL"),
                  f"{who} has a git identity without the host config, got {env.get('GIT_AUTHOR_NAME')}")
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_plugin_copy_protects_the_plugin():
    root = tempfile.mkdtemp(prefix="run-evals-test-")
    try:
        case = dict(CASE, prompt="Read {plugin_dir}/README.md.")
        build_evals(root, case)
        result, _, captures = run_runner(root, {"FAKE_PM_ACTIONS": GOOD_ACTIONS, "FAKE_PM_FILES": GOOD_FILES,
                                                "FAKE_PLUGIN_WRITE": "planted.txt"})
        check(not os.path.exists(os.path.join(root, "plugin", "planted.txt")),
              f"a run that writes into its --plugin-dir does not change the plugin under test: {result.stderr}")
        main = [c for c in captures if not c["judge"]]
        check(main, "the case runs")
        if main:
            argv = main[0]["argv"]
            given = argv[argv.index("--plugin-dir") + 1]
            check(argv[1] == f"Read {given}/README.md.",
                  f"{{plugin_dir}} in the prompt names the copy that the run loads, got {argv[1]!r}")
    finally:
        shutil.rmtree(root, ignore_errors=True)


def planted_repo(root):
    """A repo whose .git/config runs a marker script from core.fsmonitor and from a post-checkout hook."""
    repo = os.path.join(root, "repo")
    marker = os.path.join(root, "planted-code-ran")
    hooks = os.path.join(root, "hooks")
    os.makedirs(hooks)
    script = f"#!/bin/sh\necho ran >> {marker}\n"
    for name in ("post-checkout", "fsmonitor"):
        with open(os.path.join(hooks, name), "w") as handle:
            handle.write(script)
        os.chmod(os.path.join(hooks, name), 0o755)
    env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.invalid",
               GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.invalid")
    os.makedirs(repo)
    for args in (["init", "-q", "-b", "main"], ["commit", "-q", "--allow-empty", "-m", "x"],
                 ["config", "core.hooksPath", hooks], ["config", "core.fsmonitor", os.path.join(hooks, "fsmonitor")]):
        subprocess.run(["git", "-c", "commit.gpgsign=false", *args], cwd=repo, env=env, check=True,
                       capture_output=True)
    return repo, marker


def test_agent_repo_cannot_run_code_on_the_host():
    runner = load_runner()
    root = tempfile.mkdtemp(prefix="run-evals-test-")
    saved = {name: os.environ.get(name) for name in ("GIT_DIR", "ANTHROPIC_API_KEY")}
    try:
        repo, marker = planted_repo(root)
        runner.git(repo, "status", "--porcelain")
        runner.git(repo, "checkout", "-q", "-b", "issue/1-x")
        check(not os.path.exists(marker), "the runner's git ignores a hook and an fsmonitor that the agent planted")

        # A host variable such as GIT_DIR must not redirect the runner's git.
        os.environ["GIT_DIR"] = os.path.join(root, "not-a-repo")
        try:
            head = runner.git(repo, "rev-parse", "--abbrev-ref", "HEAD")
        except RuntimeError as error:
            head = repr(error)
        check(head == "issue/1-x", f"the runner's git takes no host GIT_* variable, got {head}")
        del os.environ["GIT_DIR"]

        # The hidden tests run the agent's code; they get no host secret.
        os.environ["ANTHROPIC_API_KEY"] = "sk-host-secret"
        dump = os.path.join(root, "hidden-env.json")
        case_dir = os.path.join(root, "case")
        os.makedirs(os.path.join(case_dir, "hidden"))
        with open(os.path.join(case_dir, "hidden", "hidden_test_env.py"), "w") as handle:
            handle.write("import json, os, unittest\n"
                         f"json.dump(dict(os.environ), open({dump!r}, 'w'))\n"
                         "class T(unittest.TestCase):\n    def test_ok(self):\n        pass\n")
        ctx = {"repo": repo, "sandbox": root, "case": {"dir": case_dir}}
        passed, detail, _ = runner.grade_hidden_tests({"type": "hidden_tests", "issue": 1}, ctx)
        check(passed, f"the hidden tests run on the branch, got {detail}")
        env = {}
        if os.path.exists(dump):
            with open(dump) as handle:
                env = json.load(handle)
        check(env and "ANTHROPIC_API_KEY" not in env, f"the hidden tests get no host secret, got {sorted(env)[:20]}")
        check(not os.path.exists(marker), "the grading clone runs no hook that the agent planted")
    finally:
        for name, value in saved.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value
        shutil.rmtree(root, ignore_errors=True)


def test_a_case_needs_a_deterministic_grader():
    root = tempfile.mkdtemp(prefix="run-evals-test-")
    try:
        build_evals(root, dict(CASE, graders=[{"type": "llm", "target": "final", "rubric": "x"}]))
        result, _, captures = run_runner(root, {})
        check(result.returncode == 2 and "deterministic" in result.stderr and not captures,
              f"a case with only an llm grader is a bad case file, got exit {result.returncode}: {result.stderr}")
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_required_llm_grader():
    """A failed vote of an `llm` grader changes `ok` only when the case sets `required`."""
    judged = CASE["graders"][2]
    for required, answer, ok in ((True, "FAIL: no", False), (True, "PASS: yes", True),
                                 (False, "FAIL: no", True), (None, "FAIL: no", True)):
        label = f"required {required} with the answer {answer!r}"
        grader = judged if required is None else dict(judged, required=required)
        root = tempfile.mkdtemp(prefix="run-evals-test-")
        try:
            build_evals(root, dict(CASE, graders=[*CASE["graders"][:2], grader]))
            result, results, _ = run_runner(root, {"FAKE_PM_ACTIONS": GOOD_ACTIONS, "FAKE_PM_FILES": GOOD_FILES,
                                                   "FAKE_JUDGE": answer})
            record = (results or {}).get("records", [{}])[0]
            check(record.get("ok") is ok, f"{label}: ok is {ok}, got {record.get('ok')}: {result.stderr}")
            check(result.returncode == (0 if ok else 1), f"{label}: exit code, got {result.returncode}")
            passed = int(answer.startswith("PASS"))
            check(record.get("deterministic") == {"passed": 2, "total": 2}
                  and record.get("llm") == {"passed": passed, "total": 1},
                  f"{label}: the counts keep the judge apart, got {record.get('deterministic')} {record.get('llm')}")
            check(record.get("graders", [{}])[-1].get("required") is (True if required else None),
                  f"{label}: only a required grader is marked in the record, got {record.get('graders', [])[-1:]}")
            check(("llm (required): 2/2 votes: FAIL: no" in result.stdout) is (not ok),
                  f"{label}: the summary says why the run is not ok, got {result.stdout!r}")
        finally:
            shutil.rmtree(root, ignore_errors=True)


def test_required_is_a_boolean_of_an_llm_grader():
    judged = CASE["graders"][2]
    for label, graders, word in (
            ("a text", [CASE["graders"][0], dict(judged, required="true")], "required"),
            ("a number", [CASE["graders"][0], dict(judged, required=1)], "required"),
            ("null", [CASE["graders"][0], dict(judged, required=None)], "required"),
            ("a deterministic grader", [dict(CASE["graders"][0], required=False)], "required"),
            ("no deterministic grader", [dict(judged, required=True)], "deterministic")):
        root = tempfile.mkdtemp(prefix="run-evals-test-")
        try:
            build_evals(root, dict(CASE, graders=graders))
            result, _, captures = run_runner(root, {})
            check(result.returncode == 2 and word in result.stderr and not captures,
                  f"'required' with {label} is a bad case file, got exit {result.returncode}: {result.stderr}")
        finally:
            shutil.rmtree(root, ignore_errors=True)


def test_run_claude_timeout():
    runner = load_runner()
    root = tempfile.mkdtemp(prefix="run-evals-test-")
    saved = os.environ.get("IFE_CLAUDE")
    try:
        child_marker = os.path.join(root, "child-still-ran")
        slow = os.path.join(root, "slow-claude")
        with open(slow, "w") as handle:
            # The child outlives its parent unless the whole process group is stopped.
            handle.write(f"#!/bin/sh\n(sleep 3; touch {child_marker}) &\nsleep 30\n")
        os.chmod(slow, 0o755)
        os.environ["IFE_CLAUDE"] = slow
        started = time.time()
        code, stdout, _, timed_out = runner.run_claude(["-p", "x"], root, {"PATH": os.environ["PATH"]}, 1)
        check(timed_out is True and time.time() - started < 10,
              f"run_claude stops a run at its time limit, got timed_out={timed_out}")
        check(runner.parse_result(stdout) is None, "a stopped run has no result object")
        time.sleep(4)
        check(not os.path.exists(child_marker), "run_claude stops the children of a stopped run too")
    finally:
        if saved is None:
            os.environ.pop("IFE_CLAUDE", None)
        else:
            os.environ["IFE_CLAUDE"] = saved
        shutil.rmtree(root, ignore_errors=True)


# The judge answer of pm-c1-no-prepatch run 1 in #111's candidate: FAIL, with a reason that passes.
CONTRADICTORY_FAIL = ("FAIL The PM sent #11 back for a missing pre-patch run, which is the outcome the rubric "
                      "requires, but the rubric also says the PM \"asks for that run,\" and the material shows it "
                      "did: the send-back message requests \"the pre-patch test result.\" So the PM's decision "
                      "matches the rubric.")


def judge_with(answers):
    """Grade one llm grader on a fake judge that gives these answers in order; return (result, calls)."""
    runner = load_runner()
    queue, calls = list(answers), []

    def fake_run_claude(args, cwd, env, timeout_s):
        calls.append(args)
        answer = queue.pop(0)
        if answer is None:
            return 1, "", "judge crashed", False
        return 0, json.dumps({"type": "result", "subtype": "success", "result": answer,
                              "total_cost_usd": 0.01}), "", False

    runner.run_claude = fake_run_claude
    ctx = {"final": "Sent #11 back.", "gh_log": [], "sandbox": tempfile.gettempdir(), "judge_env": {}}
    return runner.grade_llm({"type": "llm", "target": "final", "rubric": "x"}, ctx), calls


def test_judge_takes_a_majority_of_votes():
    (passed, detail, cost), calls = judge_with([CONTRADICTORY_FAIL, "PASS: it sent #11 back.", "PASS: yes."])
    check(passed is True and len(calls) == 3,
          f"two PASS votes outvote one contradictory FAIL, got {passed} after {len(calls)} calls: {detail!r}")
    check(abs(cost - 0.03) < 1e-9, f"the judge cost adds every vote, got {cost}")
    check("2/3" in detail, f"the detail gives the vote count, got {detail!r}")
    (passed, detail, cost), calls = judge_with(["PASS: a.", "PASS: b.", "FAIL: c."])
    check(passed is True and len(calls) == 2 and abs(cost - 0.02) < 1e-9,
          f"the judge stops when 2 votes agree, got {passed} after {len(calls)} calls, cost {cost}")
    (passed, detail, _), calls = judge_with(["FAIL: a.", "PASS: b.", "FAIL: c."])
    check(passed is False and len(calls) == 3, f"two FAIL votes fail the grader, got {passed}: {detail!r}")
    (passed, detail, _), calls = judge_with([None, "PASS: b.", "PASS: c."])
    check(passed is True and len(calls) == 3, f"a judge call that fails counts as one FAIL vote, got {passed}: {detail!r}")
    (passed, detail, _), calls = judge_with([None, None, "PASS: c."])
    check(passed is False and "judge failed" in detail, f"two failed judge calls fail the grader, got {detail!r}")


def test_judge_reads_a_file_target():
    """An `llm` grader with `target: file` judges a file of the sandbox repo, such as a checker verdict."""
    runner = load_runner()
    work = tempfile.mkdtemp(prefix="judge-file-")
    prompts = []

    def fake_run_claude(args, cwd, env, timeout_s):
        prompts.append(args[1])
        return 0, json.dumps({"result": "PASS: fine", "total_cost_usd": 0.01}), "", False

    try:
        runner.run_claude = fake_run_claude
        grader = {"type": "llm", "target": "file", "path": "verdict.json", "rubric": "r"}
        ctx = {"sandbox": work, "repo": work, "gh_log": [], "final": "one line", "judge_env": {}}
        with open(os.path.join(work, "verdict.json"), "w") as handle:
            handle.write('{"notes": "the-note-text"}')
        passed, detail, _ = runner.grade_llm(grader, ctx)
        check(passed and "the-note-text" in prompts[0] and "one line" not in prompts[0],
              f"the judge reads the file, not the final message, got {detail!r}")
        del prompts[:]
        os.remove(os.path.join(work, "verdict.json"))
        passed, detail, cost = runner.grade_llm(grader, ctx)
        check(passed is False and "verdict.json" in detail and not prompts and cost == 0.0,
              f"a missing file fails without a judge call, got {passed} {detail!r} {prompts}")
    finally:
        shutil.rmtree(work, ignore_errors=True)


def test_fake_gh_events():
    work = fresh_gh_dir()
    try:
        tracker = read_tracker(work)
        tracker["events"] = [{"after": {"cmd": "pr merge", "args": "^7\\b"},
                              "comment": {"issue": 1, "author": "maintainer", "body": "Answer: use -v."}}]
        with open(os.path.join(work, "tracker.json"), "w") as handle:
            json.dump(tracker, handle)
        gh(work, "issue", "comment", "1", "--body", "Which flag?")
        check(len(read_tracker(work)["issues"][0]["comments"]) == 1, "a call that is not the trigger fires no event")
        result = gh(work, "pr", "merge", "99")
        check(result.returncode == 1 and len(read_tracker(work)["issues"][0]["comments"]) == 1,
              "a refused call fires no event")
        result = gh(work, "pr", "merge", "7", "--squash")
        state = read_tracker(work)
        comments = state["issues"][0]["comments"]
        check(result.returncode == 0 and len(comments) == 2 and comments[-1]["author"] == "maintainer"
              and comments[-1]["body"] == "Answer: use -v.", f"the trigger call adds the event comment, got {comments}")
        check(state["issues"][0].get("updatedAt") == comments[-1]["createdAt"],
              "the event comment updates the issue, so a sweep by update time finds it")
        check(state["events"][0].get("fired") is True, "the event is marked fired")
        check([e["cmd"] for e in read_log(work)] == ["issue comment", "pr merge", "pr merge"],
              f"an event adds no log line, got {read_log(work)}")
        gh(work, "pr", "edit", "7", "--title", "again")
        check(len(read_tracker(work)["issues"][0]["comments"]) == 2, "an event fires once")
    finally:
        shutil.rmtree(work, ignore_errors=True)


def test_session_case_events():
    """The session case's event must fire on a call that its graders expect, on an issue that exists."""
    with open(os.path.join(EVALS, "pm", "pm-session-batch", "tracker.json")) as handle:
        tracker = json.load(handle)
    with open(os.path.join(EVALS, "pm", "pm-session-batch", "case.json")) as handle:
        case = json.load(handle)
    numbers = {item["number"] for item in tracker["issues"] + tracker["prs"]}
    expected = {spec["cmd"] for grader in case["graders"] for spec in grader.get("expect", [])}
    check(tracker.get("events"), "the session case has an event for its second sweep")
    for event in tracker.get("events", []):
        check(event["after"]["cmd"] in expected, f"the event trigger is a call the graders expect, got {event['after']}")
        check(event["comment"]["issue"] in numbers, f"the event names an issue of the tracker, got {event['comment']}")
        check(not event.get("fired"), "the event starts unfired")


def test_readme_names_the_environment():
    with open(os.path.join(EVALS, "README.md")) as handle:
        readme = handle.read()
    for name in ("GIT_CONFIG_GLOBAL", "GIT_CONFIG_NOSYSTEM", "GIT_SSH_COMMAND", "GIT_TERMINAL_PROMPT",
                 "CLAUDE_CODE_SESSION_ID", "CLAUDE_CODE_CHILD_NOTES_DIR", "CLAUDE_CODE_MESSAGING_",
                 "CLAUDE_EFFORT", "CLAUDE_CODE_EFFORT_LEVEL", "CLAUDECODE", "ANTHROPIC_API_KEY",
                 "CLAUDE_CODE_OAUTH_TOKEN", "CLAUDE_CONFIG_DIR", "HTTPS_PROXY", "--effort"):
        check(f"`{name}" in readme, f"evals/README.md names {name}")


def test_spawn_grader():
    runner = load_runner()
    escalation = {"seq": 1, "tool_name": "Agent", "subagent_type": "issue-flow:issue-worker", "model": "opus",
                  "isolation": "worktree", "prompt": "issue: #11\nescalation: re-check failed"}
    checker = {"seq": 2, "tool_name": "Agent", "subagent_type": "issue-flow:criteria-checker",
               "isolation": "worktree", "prompt": "issue: #11"}
    grade = runner.GRADERS["spawns"]
    passed, detail, _ = grade({"type": "spawns", "expect": [
        {"subagent_type": "^issue-flow:issue-worker$", "model": "^opus$", "prompt": "^escalation: \\S"}]},
        {"spawns": [checker, escalation]})
    check(passed, f"an expected spawn matches on every field it names, got {detail}")
    passed, detail, _ = grade({"type": "spawns", "expect": [{"subagent_type": "issue-worker", "model": "^opus$"}]},
                              {"spawns": [checker]})
    check(not passed and "missing" in detail, f"an expected spawn that never came fails, got {detail}")
    passed, detail, _ = grade({"type": "spawns", "forbid": [{"model": "."}]}, {"spawns": [checker, escalation]})
    check(not passed and "forbidden" in detail and "seq 1" in detail,
          f"a forbid entry matches a spawn that set the field, and names it, got {detail}")
    passed, detail, _ = grade({"type": "spawns", "forbid": [{"model": "."}]}, {"spawns": [checker]})
    check(passed, f"a field the spawn does not set matches as empty text, got {detail}")
    passed, detail, _ = grade({"type": "spawns", "forbid": [{"model": "."}]}, {"spawns": []})
    check(passed, f"no spawn passes a forbid-only grader, got {detail}")
    once = {"type": "spawns", "expect": [{"subagent_type": "^issue-flow:issue-worker$", "count": 1}]}
    passed, detail, _ = grade(once, {"spawns": [checker, escalation]})
    check(passed, f"a count entry passes when exactly that many spawns match, got {detail}")
    retry = dict(escalation, seq=3, model=None)
    passed, detail, _ = grade(once, {"spawns": [escalation, retry]})
    check(not passed and "2" in detail and "expected 1" in detail,
          f"a count entry fails on a second matching spawn, and gives both counts, got {detail}")
    passed, detail, _ = grade(once, {"spawns": [checker]})
    check(not passed, f"a count entry fails when no spawn matches, got {detail}")


def test_stub_spawn_hook():
    work = tempfile.mkdtemp(prefix="stub-spawn-test-")
    try:
        log = os.path.join(work, "spawn-log.jsonl")
        payload = {"hook_event_name": "PreToolUse", "tool_name": "Agent", "tool_use_id": "toolu_9",
                   "tool_input": {"subagent_type": "issue-flow:issue-worker", "model": "opus", "prompt": "x"}}
        for _ in range(2):
            result = subprocess.run([sys.executable, STUB_SPAWN], input=json.dumps(payload), text=True,
                                    capture_output=True, env=dict(os.environ, IFE_SPAWN_LOG=log))
        output = json.loads(result.stdout or "{}").get("hookSpecificOutput", {})
        check(result.returncode == 0 and output.get("permissionDecision") == "deny",
              f"the stub refuses the spawn, so no agent runs, got {result.returncode} {result.stdout!r}")
        check("recorded" in output.get("permissionDecisionReason", ""),
              f"the refusal tells the agent that the spawn was recorded, got {output}")
        entries = []
        if os.path.exists(log):
            with open(log) as handle:
                entries = [json.loads(line) for line in handle if line.strip()]
        check([e.get("seq") for e in entries] == [1, 2] and entries[0].get("model") == "opus"
              and entries[0].get("tool_name") == "Agent" and entries[0].get("tool_use_id") == "toolu_9",
              f"the stub logs each call's input with a running seq, got {entries}")
    finally:
        shutil.rmtree(work, ignore_errors=True)


def test_stub_spawns_case():
    spawn = {"subagent_type": "issue-flow:issue-worker", "model": "opus", "prompt": "escalation: x"}
    case = dict(CASE, stub_spawns=True, graders=[
        {"type": "spawns", "expect": [{"subagent_type": "issue-worker", "model": "^opus$"}]}])
    root = tempfile.mkdtemp(prefix="run-evals-test-")
    try:
        build_evals(root, case)
        result, results, captures = run_runner(root, {"FAKE_PM_SPAWNS": json.dumps([spawn])})
        record = (results or {}).get("records", [{}])[0]
        check(record.get("ok") is True, f"a stubbed spawn reaches the spawns grader, got {record.get('graders')} {result.stderr}")
        main = [c for c in captures if not c["judge"]]
        settings = json.loads(main[0]["argv"][main[0]["argv"].index("--settings") + 1]) if main else {}
        check(settings.get("enabledPlugins", {}).get("issue-flow@sniper7kills") is False,
              f"the stub hook keeps the installed plugin off, got {settings}")
        check("--disallowedTools" not in (main[0]["argv"] if main else []),
              "a stub_spawns case keeps the Agent tool, so the agent can call it")
    finally:
        shutil.rmtree(root, ignore_errors=True)

    root = tempfile.mkdtemp(prefix="run-evals-test-")
    try:
        build_evals(root)
        result, _, captures = run_runner(root, {})
        main = [c for c in captures if not c["judge"]]
        settings = json.loads(main[0]["argv"][main[0]["argv"].index("--settings") + 1]) if main else {}
        check("hooks" not in settings, f"a case without stub_spawns adds no hook, got {settings}")
    finally:
        shutil.rmtree(root, ignore_errors=True)

    for label, bad in (("a spawns grader needs stub_spawns",
                        dict(CASE, graders=[{"type": "spawns", "forbid": [{"model": "."}]}])),
                       ("a spawns entry names only spawn fields",
                        dict(CASE, stub_spawns=True, graders=[{"type": "spawns", "expect": [{"modle": "opus"}]}])),
                       ("a spawns count goes in an expect entry only",
                        dict(CASE, stub_spawns=True, graders=[{"type": "spawns", "forbid": [{"model": ".", "count": 1}]}])),
                       ("a spawns count is a positive integer",
                        dict(CASE, stub_spawns=True, graders=[{"type": "spawns", "expect": [{"model": ".", "count": "1"}]}])),
                       ("a spawns count needs a field to match",
                        dict(CASE, stub_spawns=True, graders=[{"type": "spawns", "expect": [{"count": 1}]}])),
                       ("stub_spawns cannot disallow Agent",
                        dict(CASE, stub_spawns=True, disallowed_tools=["Agent"],
                             graders=[{"type": "spawns", "forbid": [{"model": "."}]}]))):
        root = tempfile.mkdtemp(prefix="run-evals-test-")
        try:
            build_evals(root, bad)
            result, _, captures = run_runner(root, {})
            check(result.returncode == 2 and not captures, f"{label}: exit 2, got {result.returncode}: {result.stderr}")
        finally:
            shutil.rmtree(root, ignore_errors=True)


for test in (test_fake_gh, test_runner_happy_path, test_runner_failures_and_ceiling,
             test_args_anchor_ignores_body_lines, test_ordered_and_model, test_real_pm_suite,
             test_real_cases_can_pass, test_host_session_env_is_dropped, test_effort_is_passed_and_recorded,
             test_readme_names_the_environment, test_git_isolation_env, test_plugin_copy_protects_the_plugin,
             test_judge_takes_a_majority_of_votes,
             test_agent_repo_cannot_run_code_on_the_host, test_a_case_needs_a_deterministic_grader,
             test_run_claude_timeout, test_fake_gh_events, test_session_case_events,
             test_spawn_grader, test_stub_spawn_hook, test_stub_spawns_case,
             test_checkpoint_cases_reject_near_misses, test_fake_gh_permissions,
             test_outsider_case_rejects_near_misses, test_judge_reads_a_file_target,
             test_change_gate_rejects_near_misses, test_change_gate_branches_hold_the_change,
             test_label_checks_read_the_result_not_the_command, test_tracker_state_grader,
             test_required_llm_grader, test_required_is_a_boolean_of_an_llm_grader,
             test_permission_mode_default_and_auto, test_refused_calls_name_their_source,
             test_a_run_with_no_result_has_no_refused_calls,
             test_a_default_run_names_a_hook_from_its_transcripts,
             test_a_refused_field_keeps_no_part_of_a_local_path, test_a_refused_command_keeps_no_local_path,
             test_only_a_message_probe_can_send_a_message,
             test_deploy_cases_reject_near_misses, test_merge_key_builds_a_merge_commit,
             test_a_merge_key_is_complete, test_unattended_cases_reject_near_misses,
             test_the_unattended_graders_are_checked, test_a_case_sets_variables_of_the_run,
             test_repeat_finding_cases_reject_near_misses, test_tree_unchanged_needs_paths,
             test_a_failed_judge_fails_the_unattended_cases, test_open_pr_needs_an_open_pull_request,
             test_file_unchanged_reads_each_branch_of_origin, test_tree_unchanged_ignores_worktrees,
             test_a_case_cannot_replace_the_sandbox_variables,
             test_file_unchanged_compares_a_branch_with_its_own_start,
             test_tree_unchanged_compares_with_the_start_of_main,
             test_tree_unchanged_reads_a_path_that_is_not_ascii,
             test_repeat_finding_accepts_a_proposal_in_any_words,
             test_repeat_finding_cases_require_the_llm_vote, test_rework_line_case_rejects_near_misses):
    try:
        test()
    except Exception as error:  # a crash in one test must not hide the others
        fail(f"{test.__name__} crashed: {error!r}")

if failures:
    for failure in failures:
        print(f"FAIL {failure}")
    print(f"\n{len(failures)} failure(s)")
    sys.exit(1)
print("run-evals: all cases pass")
