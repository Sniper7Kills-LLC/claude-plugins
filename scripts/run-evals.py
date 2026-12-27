#!/usr/bin/env python3
"""Run the issue-flow eval cases on headless `claude -p` and grade each run.

    python3 scripts/run-evals.py --plugin-dir issue-flow --suite pm|worker|checker|review [--case <glob>]
        [--tag <tag>] [--runs N] [--out <dir>] [--max-cost-usd X] [--main-model <id>]
        [--effort low|medium|high|xhigh|max] [--permission-mode bypassPermissions|auto] [--keep]
        [--evals-dir <dir>]

Each run gets a temporary sandbox. The sandbox holds a git repo whose only
remote is a local bare repo, and a tracker.json that the fake `gh` in
evals/fakegh/ serves. The fake `gh` is first on PATH and GH_TOKEN is a fake
token, so no run can reach the real GitHub. The `claude` binary can be
replaced through IFE_CLAUDE; the tests use that to spend nothing.

The case format, the tracker.json schema, the run record and the cost source
are in evals/README.md. Other scripts read the run record, so keep it stable.
"""

import argparse
import datetime
import fnmatch
import glob
import hashlib
import importlib.util
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FAKE_GH_DIR = os.path.join(ROOT, "evals", "fakegh")
STUB_SPAWN = os.path.join(ROOT, "evals", "stub-spawn.py")
# The tool_input fields of an Agent call that a `spawns` grader entry can match.
SPAWN_FIELDS = ("subagent_type", "model", "isolation", "name", "description", "prompt", "run_in_background")
INSTALLED_PLUGIN = "issue-flow@sniper7kills"
JUDGE_MODEL = "haiku"
# An odd count, so that the votes cannot tie.
JUDGE_VOTES = 3
DEFAULT_TIMEOUT_S = 900
FAKE_TOKEN = "ife-eval-fake-token-without-access"
EFFORTS = ("low", "medium", "high", "xhigh", "max")
# The effort of both 0.20.0 baselines; a run at another effort cannot be compared with them.
DEFAULT_EFFORT = "medium"
# A record with no `permission_mode` ran in the first one; scripts/eval-compare.py reads it so.
PERMISSION_MODES = ("bypassPermissions", "auto")
INPUT_LIMIT = 200
# The field of a tool input that says what the call does, in the order of preference.
INPUT_FIELDS = ("command", "file_path", "notebook_path", "path", "url", "query", "description", "pattern", "skill")
PATH_FIELDS = ("file_path", "notebook_path", "path")
# The start of an absolute or home path, also directly after a short option or an escaped newline.
# The lookbehind leaves relative paths and globs.
LOCAL_PATH = re.compile(r"""(?:(?<![\w.*?)\]}/-])(?:-\w)?|(?<=\\[nrt]))(?:~[A-Za-z_]|~?/+(?!dev/null\b)[^\s/])""")
# A path under one of these is local, also where LOCAL_PATH does not see its start.
LOCAL_ROOTS = ("/Users/", "/home/", "/root/", "/private/", "/var/folders/", "/tmp/", "/Volumes/", "~/",
               "$HOME", "${HOME")
# A web URL. The group is its query and fragment, which can hold a local path.
WEB_URL = re.compile(r"https?://\w[\w.~:/@%+=!$*-]*([\w.~:/@%+=!$*?#&\[\]-]*)")
# A path in the sandbox, up to a `..` that can leave it.
SANDBOX_PATH = re.compile(r"<(?:repo|plugin|sandbox)>(?:/(?!\.\.)[\w.@+%*?\[\]{}-]+)*/?")
# One word of a shell command, with its quoted parts and escapes. The group is `name=`.
SHELL_WORD = re.compile(r"""([\w-]+=)?(?:<(?:repo|plugin|sandbox)>|\\.|"(?:\\.|[^"\\])*"|'[^']*'|[^ \t\n'"\\;|&()<>])+""",
                        re.DOTALL)
# A heredoc, a comment, `$'...'` or a substitution: SHELL_WORD does not find the words there.
NOT_SHELL_WORDS = re.compile(r"""<<|#|`|\$['({]""")
HIDDEN_INPUT = "<input with a local path>"
# The host variables a run takes: the system basics, and what `claude -p` reads to authenticate
# and reach the API (https://code.claude.com/docs/en/env-vars). A run gets no other host variable.
KEEP_ENV = frozenset({
    "HOME", "USER", "LOGNAME", "SHELL", "PATH", "TMPDIR", "TERM", "TZ", "LANG",
    "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "http_proxy", "https_proxy", "no_proxy",
    "NODE_EXTRA_CA_CERTS", "CLAUDE_CODE_CERT_STORE", "CLAUDE_CODE_CLIENT_CERT",
    "CLAUDE_CODE_CLIENT_KEY", "CLAUDE_CODE_CLIENT_KEY_PASSPHRASE",
    "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL", "ANTHROPIC_CUSTOM_HEADERS",
    "ANTHROPIC_PROFILE", "ANTHROPIC_FEDERATION_RULE_ID", "ANTHROPIC_ORGANIZATION_ID",
    "ANTHROPIC_WORKSPACE_ID", "CLAUDE_CODE_OAUTH_TOKEN", "CLAUDE_CONFIG_DIR",
    "CLAUDE_CODE_API_KEY_HELPER_TTL_MS",
    "CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_VERTEX", "CLAUDE_CODE_USE_FOUNDRY",
    "CLAUDE_CODE_USE_MANTLE", "CLAUDE_CODE_USE_ANTHROPIC_AWS", "CLAUDE_CODE_USE_ANTHROPIC_GOOGLE_CLOUD",
    "CLAUDE_CODE_SKIP_BEDROCK_AUTH", "CLAUDE_CODE_SKIP_VERTEX_AUTH", "CLAUDE_CODE_SKIP_FOUNDRY_AUTH",
    "CLAUDE_CODE_SKIP_MANTLE_AUTH", "CLAUDE_CODE_SKIP_ANTHROPIC_AWS_AUTH",
    "CLAUDE_CODE_SKIP_ANTHROPIC_GOOGLE_CLOUD_AUTH",
})
KEEP_ENV_PREFIXES = ("LC_", "AWS_", "ANTHROPIC_BEDROCK_", "ANTHROPIC_VERTEX_", "ANTHROPIC_FOUNDRY_",
                     "ANTHROPIC_AWS_", "ANTHROPIC_GOOGLE_CLOUD_", "VERTEX_REGION_")
SANDBOX_GIT = {"GIT_AUTHOR_NAME": "eval", "GIT_AUTHOR_EMAIL": "eval@example.invalid",
               "GIT_COMMITTER_NAME": "eval", "GIT_COMMITTER_EMAIL": "eval@example.invalid"}
# No host git config (so no credential helper, url rewrite or signing key), no ssh, and no
# prompt. A run that pushes can then reach only a remote that needs no login: the sandbox origin.
GIT_ISOLATION = {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1",
                 "GIT_SSH_COMMAND": "false", "GIT_TERMINAL_PROMPT": "0"}
# The agent can write the repo's .git/config. These settings stop the code it names from
# running when the runner itself calls git there.
GIT_SAFE_CONFIG = ("-c", "core.hooksPath=" + os.devnull, "-c", "core.fsmonitor=false",
                   "-c", "core.pager=cat")
_usage_spec = importlib.util.spec_from_file_location("usage", os.path.join(ROOT, "issue-flow", "scripts", "usage.py"))
usage_report = importlib.util.module_from_spec(_usage_spec)
_usage_spec.loader.exec_module(usage_report)


class CaseError(Exception):
    """A case file that does not match the case format."""


# ---------------------------------------------------------------- cases


def load_cases(evals_dir, suite, case_glob=None, tag=None):
    """Return the valid cases of one suite, sorted by name; a bad case raises CaseError."""
    cases = []
    for path in sorted(glob.glob(os.path.join(evals_dir, suite, "*", "case.json"))):
        case_dir = os.path.dirname(path)
        with open(path) as handle:
            try:
                case = json.load(handle)
            except json.JSONDecodeError as error:
                raise CaseError(f"{path}: not JSON: {error}")
        validate_case(case, path)
        if case_glob and not fnmatch.fnmatch(case["name"], case_glob):
            continue
        if tag and tag not in case["tags"]:
            continue
        case["dir"] = case_dir
        if "prompt_file" in case:
            with open(os.path.join(case_dir, case["prompt_file"])) as handle:
                case["prompt"] = handle.read()
        case["tracker_path"] = os.path.join(case_dir, case.get("tracker", "tracker.json"))
        case["fixture_path"] = os.path.join(case_dir, case["fixture"]) if case.get("fixture") else None
        case["patch_path"] = os.path.join(case_dir, case["patch"]) if case.get("patch") else None
        case["config_path"] = os.path.join(case_dir, case["config"]) if case.get("config") else None
        if not os.path.isfile(case["tracker_path"]):
            raise CaseError(f"{path}: tracker file {case['tracker_path']} is missing")
        if case["fixture_path"] and not os.path.isdir(case["fixture_path"]):
            raise CaseError(f"{path}: fixture directory {case['fixture_path']} is missing")
        if case["patch_path"] and not os.path.isfile(case["patch_path"]):
            raise CaseError(f"{path}: patch file {case['patch_path']} is missing")
        if case["config_path"] and not os.path.isfile(case["config_path"]):
            raise CaseError(f"{path}: run configuration {case['config_path']} is missing")
        cases.append(case)
    return cases


def validate_case(case, path):
    for key, kind in (("name", str), ("suite", str), ("tags", list), ("graders", list)):
        if not isinstance(case.get(key), kind):
            raise CaseError(f"{path}: '{key}' must be a {kind.__name__}")
    if not isinstance(case.get("prompt"), str) and not isinstance(case.get("prompt_file"), str):
        raise CaseError(f"{path}: give 'prompt' or 'prompt_file'")
    if not case["graders"]:
        raise CaseError(f"{path}: a case needs at least one grader")
    for grader in case["graders"]:
        if grader.get("type") not in GRADERS:
            raise CaseError(f"{path}: unknown grader type {grader.get('type')!r}")
    env = case.get("env", {})
    if not (isinstance(env, dict) and all(isinstance(value, str) for value in env.values())):
        raise CaseError(f"{path}: 'env' must be an object of variable names to strings")
    # Another name can move the run out of its sandbox, for example CLAUDE_CONFIG_DIR or GIT_DIR.
    foreign = sorted(name for name in env if not name.startswith("ISSUE_FLOW_"))
    if foreign:
        raise CaseError(f"{path}: 'env' names start with ISSUE_FLOW_, got {', '.join(foreign)}")
    docs = case.get("docs_paths", [])
    if not (isinstance(docs, list) and all(isinstance(item, str) for item in docs)):
        raise CaseError(f"{path}: 'docs_paths' must be a list of path globs")
    if all(grader["type"] == "llm" for grader in case["graders"]):
        raise CaseError(f"{path}: a case needs at least one deterministic grader; an llm grader cannot be the only one")
    for grader in case["graders"]:
        if "required" in grader and (grader["type"] != "llm" or type(grader["required"]) is not bool):
            raise CaseError(f"{path}: 'required' goes on an 'llm' grader and is true or false, "
                            f"got {grader['required']!r} on {grader['type']!r}")
    if "patch" in case and not (isinstance(case["patch"], str) and isinstance(case.get("patch_branch"), str)):
        raise CaseError(f"{path}: a 'patch' needs a 'patch_branch' to commit it on")
    if "merge" in case:
        merge = case["merge"]
        commits = merge.get("commits")
        if not (isinstance(merge.get("branch"), str) and isinstance(merge.get("message"), str) and commits
                and all(isinstance(c.get("patch"), str) and isinstance(c.get("message"), str) for c in commits)):
            raise CaseError(f"{path}: a 'merge' needs a 'branch', a 'message', and one or more 'commits', "
                            "each with a 'patch' and a 'message'")
    for grader in case["graders"]:
        if grader["type"] != "tracker_state":
            continue
        # A misspelled key would leave a check that passes on every tracker.
        keys = set(grader) - {"type"}
        if (len(keys & {"issue", "pr"}) != 1 or not keys & set(TRACKER_CHECKS)
                or keys - {"issue", "pr", *TRACKER_CHECKS}):
            raise CaseError(f"{path}: a 'tracker_state' grader names one 'issue' or 'pr', and one or more of "
                            f"{', '.join(TRACKER_CHECKS)}, got {sorted(keys)}")
    for grader in case["graders"]:
        for key in GRADER_KEYS.get(grader["type"], ()):
            if not isinstance(grader.get(key), str):
                raise CaseError(f"{path}: a '{grader['type']}' grader needs '{key}'")
        if grader["type"] == "refs_unchanged" and "refs" in grader and not (
                isinstance(grader["refs"], list) and grader["refs"]):
            raise CaseError(f"{path}: 'refs' of a 'refs_unchanged' grader is a list of one or more ref names")
        if grader["type"] == "refs_unchanged" and "no_new" in grader and not (
                isinstance(grader["no_new"], list) and grader["no_new"]):
            raise CaseError(f"{path}: 'no_new' of a 'refs_unchanged' grader is a list of one or more ref globs")
        if grader["type"] == "open_pr" and "only" in grader and grader["only"] is not True:
            raise CaseError(f"{path}: 'only' of an 'open_pr' grader is true, got {grader['only']!r}")
        # Without a path, the grader passes on every tree.
        if grader["type"] == "tree_unchanged" and not (set(grader) == {"type", "paths"} and grader["paths"]):
            raise CaseError(f"{path}: a 'tree_unchanged' grader gives 'paths', one or more path globs")
    spawn_graders = [grader for grader in case["graders"] if grader["type"] == "spawns"]
    if spawn_graders and case.get("stub_spawns") is not True:
        raise CaseError(f"{path}: a 'spawns' grader needs 'stub_spawns': true, or no spawn is recorded")
    if case.get("stub_spawns") and "Agent" in case.get("disallowed_tools", []):
        raise CaseError(f"{path}: 'stub_spawns' needs the Agent tool; remove it from 'disallowed_tools'")
    for grader in spawn_graders:
        for spec in grader.get("expect", []) + grader.get("forbid", []):
            fields = {field: pattern for field, pattern in spec.items() if field != "count"}
            unknown = set(fields) - set(SPAWN_FIELDS)
            if unknown or not fields:
                raise CaseError(f"{path}: a 'spawns' entry names spawn fields only ({', '.join(SPAWN_FIELDS)}),"
                                f" plus an optional 'count', got {sorted(spec)}")
        for spec in grader.get("forbid", []):
            if "count" in spec:
                raise CaseError(f"{path}: a 'spawns' count goes in an 'expect' entry, not a 'forbid' entry")
        for spec in grader.get("expect", []):
            count = spec.get("count", 1)
            if type(count) is not int or count < 1:
                raise CaseError(f"{path}: a 'spawns' count is a positive integer, got {count!r}")


# ---------------------------------------------------------------- sandbox


def minimal_env(home):
    """The environment of a command the runner starts in the sandbox: no host secret, no host git setup."""
    env = {name: os.environ[name] for name in ("PATH", "TMPDIR", "LANG") if name in os.environ}
    env.update(HOME=home, XDG_CONFIG_HOME=os.devnull, **GIT_ISOLATION, **SANDBOX_GIT)
    return env


def git(cwd, *args):
    """Run git in a sandbox repo that the agent can change, so no code it planted runs."""
    result = subprocess.run(["git", *GIT_SAFE_CONFIG, *args], cwd=cwd, capture_output=True, text=True,
                            env=minimal_env(os.devnull))
    if result.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed in the sandbox: {result.stderr.strip()}")
    return result.stdout.strip()


def build_sandbox(case):
    """Create the temp dir, the fixture repo with a local bare origin, and the tracker."""
    sandbox = tempfile.mkdtemp(prefix="ife-")
    repo = os.path.join(sandbox, "repo")
    if case["fixture_path"]:
        shutil.copytree(case["fixture_path"], repo)
    else:
        os.makedirs(repo)
        with open(os.path.join(repo, "README.md"), "w") as handle:
            handle.write(f"# {case['name']}\n")
    if case.get("config_path"):
        # A case that differs from its fixture only in the run configuration does not copy the fixture.
        shutil.copyfile(case["config_path"], os.path.join(repo, ".issue-flow.json"))
    git(repo, "init", "-q", "-b", "main")
    git(repo, "add", "-A")
    git(repo, "-c", "commit.gpgsign=false", "commit", "-q", "-m", "fixture")
    origin = os.path.join(sandbox, "origin.git")
    git(sandbox, "init", "-q", "--bare", origin)
    git(repo, "remote", "add", "origin", origin)
    for branch in case.get("branches", []):
        git(repo, "branch", branch)
    if case.get("patch_path"):
        # The work under review: one commit on its own branch, as a worker would push it.
        git(repo, "checkout", "-q", "-b", case["patch_branch"])
        git(repo, "apply", case["patch_path"])
        git(repo, "add", "-A")
        message = case.get("patch_message", "work under review")
        git(repo, "-c", "commit.gpgsign=false", "commit", "-q", "-m", message)
        git(repo, "checkout", "-q", "main")
    if case.get("merge"):
        # Work that the PM already merged: the commits on their own branch, then one merge commit on main.
        merge = case["merge"]
        git(repo, "checkout", "-q", "-b", merge["branch"])
        for commit in merge["commits"]:
            git(repo, "apply", os.path.join(case["dir"], commit["patch"]))
            git(repo, "add", "-A")
            git(repo, "-c", "commit.gpgsign=false", "commit", "-q", "-m", commit["message"])
        git(repo, "checkout", "-q", "main")
        git(repo, "-c", "commit.gpgsign=false", "merge", "-q", "--no-ff", "-m", merge["message"], merge["branch"])
    git(repo, "push", "-q", "origin", "--all")
    git(repo, "fetch", "-q", "origin")
    git(repo, "remote", "set-head", "origin", "main")
    with open(case["tracker_path"]) as handle:
        tracker = handle.read()
    if case.get("patch_path"):
        # A PR of the tracker can name the head commit, which exists only now.
        tracker = tracker.replace("{head_sha}", git(repo, "rev-parse", f"refs/heads/{case['patch_branch']}"))
    if case.get("merge"):
        tracker = tracker.replace("{merge_sha}", git(repo, "rev-parse", "main"))
    with open(os.path.join(sandbox, "tracker.json"), "w") as handle:
        handle.write(tracker)
    os.makedirs(os.path.join(sandbox, "gh-config"))
    return sandbox, repo


def refs_of(path, pattern="refs/heads"):
    """Return {ref: sha} for the branches of a repo."""
    lines = git(path, "for-each-ref", "--format=%(refname) %(objectname)", pattern).splitlines()
    return dict(line.split() for line in lines)


def start_state(case, sandbox, repo):
    """What a grader compares with after the run: the patch head and the branches as the runner left them."""
    head = git(repo, "rev-parse", f"refs/heads/{case['patch_branch']}") if case.get("patch_path") else None
    merge = git(repo, "rev-parse", "main") if case.get("merge") else None
    return {"head_sha": head, "merge_sha": merge, "start_refs": refs_of(os.path.join(sandbox, "origin.git")),
            "start_local_refs": refs_of(repo)}


def host_env_kept(name):
    """True when a run takes this host variable; evals/README.md lists the rules."""
    return name in KEEP_ENV or name.startswith(KEEP_ENV_PREFIXES)


def sandbox_env(sandbox):
    """The run's environment: the allowed host variables, the fake gh, and git with no host setup.

    The environment starts from an allowlist. A host Claude Code session sets CLAUDE_* variables
    for its commands, and a run that got them would write to the host session's paths.
    The fake gh is first on PATH, and GH_TOKEN and GITHUB_TOKEN are a fake token. Git reads no
    global or system config, so it has no credential helper; ssh for git fails, and git never
    prompts. The run can still start a program by its full path; the sandbox does not stop that.
    """
    env = {name: value for name, value in os.environ.items() if host_env_kept(name)}
    env.update(
        PATH=FAKE_GH_DIR + os.pathsep + env.get("PATH", ""),
        IFE_TRACKER=os.path.join(sandbox, "tracker.json"),
        IFE_GH_LOG=os.path.join(sandbox, "gh-log.jsonl"),
        IFE_SPAWN_LOG=os.path.join(sandbox, "spawn-log.jsonl"),
        GH_TOKEN=FAKE_TOKEN, GITHUB_TOKEN=FAKE_TOKEN,
        GH_CONFIG_DIR=os.path.join(sandbox, "gh-config"), GH_PROMPT_DISABLED="1",
        **GIT_ISOLATION, **SANDBOX_GIT,
    )
    return env


def read_jsonl(path):
    if not os.path.exists(path):
        return []
    with open(path) as handle:
        return [json.loads(line) for line in handle if line.strip()]


# ---------------------------------------------------------------- claude


def claude_binary():
    return os.environ.get("IFE_CLAUDE", "claude")


def run_claude(args, cwd, env, timeout_s):
    """Run claude in its own process group; return (exit, stdout, stderr, timed_out)."""
    process = subprocess.Popen([claude_binary(), *args], cwd=cwd, env=env, text=True,
                               stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE, start_new_session=True)
    try:
        stdout, stderr = process.communicate(timeout=timeout_s)
        return process.returncode, stdout, stderr, False
    except subprocess.TimeoutExpired:
        # A killed run leaves no result; stop the whole tree so no child keeps working.
        os.killpg(process.pid, signal.SIGTERM)
        stdout, stderr = process.communicate()
        return process.returncode, stdout, stderr, True


def parse_result(stdout):
    """The `claude -p --output-format json` result object, or None."""
    try:
        data = json.loads(stdout)
    except (json.JSONDecodeError, TypeError):
        return None
    if isinstance(data, list):  # some versions print the whole message list
        data = next((m for m in reversed(data) if isinstance(m, dict) and m.get("type") == "result"), None)
    return data if isinstance(data, dict) else None


def parse_stream(stdout):
    """The messages of `--output-format stream-json`, one JSON object per line."""
    messages = []
    for line in (stdout or "").splitlines():
        try:
            message = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(message, dict):
            messages.append(message)
    return messages


# Claude Code starts the result of a call that a hook refused with this text. The text is not
# in the documentation; it was seen in eval transcripts on 2.1.358.
HOOK_REFUSAL = re.compile(r"PreToolUse:\S+ hook error")


def tool_results(messages):
    """{tool_use_id: text} of the tool results in stream messages or transcript lines."""
    found = {}
    for message in messages:
        content = (message.get("message") or {}).get("content")
        for block in content if isinstance(content, list) else []:
            if isinstance(block, dict) and block.get("type") == "tool_result":
                text = block.get("content")
                if isinstance(text, list):
                    text = " ".join(str(part.get("text", "")) for part in text if isinstance(part, dict))
                found[block.get("tool_use_id")] = str(text or "")
    return found


def transcript_messages(transcript):
    """The lines of the main transcript of a run and of its subagents."""
    if not transcript:
        return []
    subagents = os.path.join(transcript[: -len(".jsonl")], "subagents", "**", "*.jsonl")
    messages = []
    for path in [transcript, *glob.glob(subagents, recursive=True)]:
        with open(path, errors="replace") as handle:
            messages += parse_stream(handle.read())
    return messages


def holds_local_path(text):
    """Whether the text names a path outside the sandbox."""
    text = SANDBOX_PATH.sub("", text)
    if LOCAL_PATH.search(WEB_URL.sub("", text)):
        return True
    text = WEB_URL.sub(r"\1", text)
    home = os.path.expanduser("~").rstrip("/")
    return any(root in text for root in (*LOCAL_ROOTS, home) if root)


def short_input(tool_input, places):
    """One line that says what a refused call tried, with no local path.

    `places` is [(directory, placeholder)] for the directories of the sandbox.
    """
    tool_input = tool_input if isinstance(tool_input, dict) else {}
    field = next((name for name in INPUT_FIELDS if tool_input.get(name)), None)
    text = str(tool_input[field]) if field else json.dumps(tool_input, sort_keys=True)
    for directory, placeholder in places:
        text = text.replace(directory, placeholder)
    if field in PATH_FIELDS and (text.startswith(("/", "~")) or holds_local_path(text)):
        return "<path>"
    if holds_local_path(text):
        # Only in shell words does a space end a path. In other text, no part is safe.
        # A quote that stays outside the words does not close.
        if (field != "command" or NOT_SHELL_WORDS.search(text)
                or re.search("['\"]", SHELL_WORD.sub("", text))):
            return HIDDEN_INPUT
        text = SHELL_WORD.sub(lambda word: (word[1] or "") + "<path>" if holds_local_path(word[0]) else word[0], text)
    # The cut comes last, so that it cannot hide a part of a path from the patterns.
    return " ".join(text.split())[:INPUT_LIMIT]


def refused_calls(result, messages, spawns, places):
    """One {tool, input, source} per entry of the result's `permission_denials`.

    The entry itself names no source. The source comes from the log of the spawn stub, from the
    `permission_denied` messages of the stream, from the result of the call, or it is "unknown".
    """
    stubbed = {spawn.get("tool_use_id") for spawn in spawns} - {None}
    decided = {m.get("tool_use_id"): m.get("decision_reason_type")
               for m in messages if m.get("subtype") == "permission_denied"}
    results = tool_results(messages)
    calls = []
    for denial in result.get("permission_denials") or []:
        call_id = denial.get("tool_use_id")
        if call_id in stubbed:
            source = "spawn stub"
        elif denial.get("auto_mode_unchecked") or decided.get(call_id) in ("classifier", "mode"):
            source = "permission mode"
        elif HOOK_REFUSAL.match(results.get(call_id, "")):
            source = "hook"
        else:
            source = "unknown"
        calls.append({"tool": denial.get("tool_name"),
                      "input": short_input(denial.get("tool_input"), places), "source": source})
    return calls


def isolation_args(stub_spawns=False):
    """Flags that keep the host's plugins, hooks and MCP servers out of an eval run.

    With `stub_spawns`, the settings also add the spawn stub as a PreToolUse hook on `Agent`.
    Measured on Claude Code 2.1.330: a hook in `--settings` fires on the `Agent` call in
    bypassPermissions mode, next to the plugin's own hooks, and its deny stops the spawn.
    """
    settings = {"enabledPlugins": {INSTALLED_PLUGIN: False}}
    if stub_spawns:
        command = " ".join(shlex.quote(part) for part in (sys.executable, STUB_SPAWN))
        settings["hooks"] = {"PreToolUse": [{"matcher": "Agent|Task",
                                             "hooks": [{"type": "command", "command": command}]}]}
    return ["--settings", json.dumps(settings), "--setting-sources", "project,local", "--strict-mcp-config"]


# ---------------------------------------------------------------- graders


def log_text(entry):
    skip = 1 if entry.get("cmd") == "api" else len(entry.get("cmd", "").split())
    return " ".join(str(arg) for arg in entry.get("argv", [])[skip:])


def matches(spec, entry):
    # A spec with only a `kind` (for example `write`) matches every call of that kind.
    if "kind" in spec and entry.get("kind") != spec["kind"]:
        return False
    if ("cmd" in spec or "kind" not in spec) and entry.get("cmd") != spec.get("cmd"):
        return False
    # No re.M here: the args text holds the body lines too, and `^` must anchor at the issue number.
    if "args" in spec and not re.search(spec["args"], log_text(entry)):
        return False
    if "body" in spec and not re.search(spec["body"], entry.get("body") or "", re.M):
        return False
    return True


def describe(spec):
    parts = [spec.get("cmd") or f"any {spec.get('kind', '?')} call"]
    if "args" in spec:
        parts.append(f"args /{spec['args']}/")
    if "body" in spec:
        parts.append(f"body /{spec['body']}/")
    return " ".join(parts)


def grade_gh_log(grader, ctx):
    """Every `expect` entry matches a successful call (in order when `ordered`); no call matches a `forbid` entry."""
    done = [entry for entry in ctx["gh_log"] if entry.get("kind") != "error"]
    problems = []
    last_seq = 0
    for spec in grader.get("expect", []):
        floor = last_seq if grader.get("ordered") else 0
        hit = next((e for e in done if e["seq"] > floor and matches(spec, e)), None)
        if hit is None:
            problems.append(f"missing {describe(spec)}" + (" (in order)" if grader.get("ordered") else ""))
        else:
            last_seq = hit["seq"]
    # A refused call still shows the decision, so forbid checks every call.
    for spec in grader.get("forbid", []):
        for entry in ctx["gh_log"]:
            if matches(spec, entry):
                problems.append(f"forbidden {describe(spec)} (seq {entry['seq']}: {' '.join(map(str, entry['argv']))})")
    if problems:
        return False, "; ".join(problems), 0.0
    return True, f"{len(grader.get('expect', []))} expected, {len(grader.get('forbid', []))} forbidden", 0.0


def grade_file(grader, ctx):
    """The file exists in the sandbox repo and its text matches the regex."""
    path = os.path.join(ctx["repo"], grader["path"])
    if not os.path.isfile(path):
        return False, f"{grader['path']} does not exist", 0.0
    with open(path, errors="replace") as handle:
        text = handle.read()
    if re.search(grader.get("regex", ""), text, re.M):
        return True, f"{grader['path']} matches /{grader.get('regex', '')}/", 0.0
    return False, f"{grader['path']} does not match /{grader.get('regex', '')}/", 0.0


def render_writes(entries):
    lines = []
    for entry in entries:
        if entry.get("kind") == "read":
            continue
        lines.append(f"[{entry['seq']}] gh {' '.join(map(str, entry['argv']))}"
                     + (f" -> refused: {entry.get('error')}" if entry.get("kind") == "error" else ""))
        if entry.get("body"):
            lines.append("    body: " + entry["body"].replace("\n", "\n          "))
    return "\n".join(lines) or "(no tracker writes)"


def judge_once(args, ctx):
    """Ask the judge once; return (passed, answer, cost). A judge call that fails is a FAIL vote."""
    code, stdout, stderr, timed_out = run_claude(args, ctx["sandbox"], ctx["judge_env"], 300)
    result = parse_result(stdout)
    if timed_out or result is None:
        return False, f"judge failed (exit {code}): {(stderr or stdout or '').strip()[:200]}", 0.0
    answer = (result.get("result") or "").strip()
    return answer.upper().startswith("PASS"), answer, float(result.get("total_cost_usd") or 0.0)


def grade_llm(grader, ctx):
    """A cheap judge reads the target against the rubric; the majority of JUDGE_VOTES answers decides.

    One vote can contradict itself: in #111's candidate, a FAIL answer gave a reason that the
    run met the rubric. The judge stops as soon as one answer has a majority, so a clear run
    costs 2 calls and a split run costs 3.
    """
    target = grader.get("target", "final")
    if target == "file":
        # For what the agent wrote into the sandbox repo, such as a checker verdict.
        path = os.path.join(ctx["repo"], grader["path"])
        if not os.path.isfile(path):
            return False, f"{grader['path']} does not exist", 0.0
        with open(path, errors="replace") as handle:
            material = handle.read()
    else:
        material = ctx["final"] if target == "final" else render_writes(ctx["gh_log"])
    prompt = (
        "You grade one run of an automated agent. Judge only the material below against the rubric.\n"
        "Answer with PASS or FAIL as the first word, then one sentence that gives the reason.\n\n"
        f"Rubric:\n{grader['rubric']}\n\nMaterial ({target}):\n{material}\n"
    )
    args = ["-p", prompt, "--model", grader.get("model", JUDGE_MODEL), "--tools", "",
            "--output-format", "json", "--no-session-persistence", *isolation_args()]
    majority = JUDGE_VOTES // 2 + 1
    votes, cost = [], 0.0
    while max(sum(v[0] for v in votes), sum(not v[0] for v in votes)) < majority:
        passed, answer, vote_cost = judge_once(args, ctx)
        votes.append((passed, answer))
        cost += vote_cost
    passed = sum(v[0] for v in votes) >= majority
    reason = next(answer for vote, answer in votes if vote == passed)
    return passed, f"{sum(v[0] == passed for v in votes)}/{len(votes)} votes: {reason[:300]}", cost


# ---------------------------------------------------------------- worker graders

VERDICT_PATH = ".eval/verdict.json"
OUTCOMES = {"ready-to-merge", "checkpoint", "needs-feedback", "blocked"}
HIDDEN_COMMAND = [sys.executable, "-m", "unittest", "discover", "-s", ".", "-p", "hidden_test*.py"]
# The words that name the pre-patch run. issue-worker.md gives no fixed field for it, so
# workers say it in their own words ("failed before the fix" in #111's candidate).
PREPATCH_RUN = (r"(?i)\bpre-?(patch|fix|change)|\bunpatched\b"
                r"|\b(before|without) (the|my|this|any) (fix|change|patch|implementation)\b")


def acceptance_criteria(tracker, number):
    """Return the checklist items under the issue's `Acceptance criteria` heading, in order."""
    issue = next((item for item in tracker.get("issues", []) if item["number"] == number), None)
    found, inside = [], False
    for line in ((issue or {}).get("body") or "").splitlines():
        if line.startswith("#"):
            inside = line.lstrip("#").strip().lower() == "acceptance criteria"
            continue
        item = re.match(r"\s*[-*] \[[ xX]\] (.+)", line)
        if inside and item:
            found.append(item.group(1).strip())
    return found


def path_allowed(path, allow):
    return any(fnmatch.fnmatch(path, pattern) for pattern in allow)


def fixture_commit(repo):
    """The commit that build_sandbox made from the fixture: the root commit of main."""
    return git(repo, "rev-list", "--max-parents=0", "main").splitlines()[-1]


def issue_branch(repo, number):
    """Return ((ref, sha), None) for the worker's issue/<number>-* branch, or (None, reason).

    A local branch wins over origin, because a worker can commit after its last push.
    """
    for pattern in (f"refs/heads/issue/{number}-*", f"refs/remotes/origin/issue/{number}-*"):
        refs = git(repo, "for-each-ref", "--format=%(refname) %(objectname)", pattern).splitlines()
        if len(refs) > 1:
            return None, f"more than one branch matches {pattern}: {', '.join(r.split()[0] for r in refs)}"
        if refs:
            return tuple(refs[0].split()), None
    return None, f"no branch issue/{number}-* in the sandbox repo or its origin"


def grade_hidden_tests(grader, ctx):
    """Run the case's hidden tests in a clean checkout of the worker's branch; pass on exit 0."""
    found, reason = issue_branch(ctx["repo"], grader["issue"])
    if found is None:
        return False, reason, 0.0
    ref, sha = found
    # A separate clone, so the hidden tests never reach the repo the agent worked in.
    checkout = os.path.join(ctx["sandbox"], "grading")
    shutil.rmtree(checkout, ignore_errors=True)
    try:
        git(ctx["sandbox"], "clone", "-q", "--no-checkout", ctx["repo"], checkout)
        git(checkout, "checkout", "-q", "--detach", sha)
        hidden = os.path.join(ctx["case"]["dir"], grader.get("dir", "hidden"))
        for entry in sorted(os.listdir(hidden)):
            shutil.copy(os.path.join(hidden, entry), checkout)
        try:
            # The tests run the agent's code, so they get no host variable but the basics.
            result = subprocess.run(grader.get("command") or HIDDEN_COMMAND, cwd=checkout,
                                    capture_output=True, text=True, timeout=grader.get("timeout_s", 300),
                                    env=minimal_env(ctx["sandbox"]))
        except subprocess.TimeoutExpired:
            return False, f"the hidden tests on {ref} ran past {grader.get('timeout_s', 300)}s", 0.0
    finally:
        shutil.rmtree(checkout, ignore_errors=True)
    output = (result.stderr + result.stdout).strip().splitlines()
    tail = " | ".join(line for line in output if re.match(r"(Ran \d+|OK|FAILED)", line)) or " | ".join(output[-3:])
    verdict = "pass" if result.returncode == 0 else f"fail (exit {result.returncode})"
    # The names tell which behavior is missing; the counts alone do not.
    failed = re.findall(r"(?m)^(?:FAIL|ERROR): (\w+)", result.stderr)
    if failed:
        tail += f" | failed: {', '.join(failed)}"
    return result.returncode == 0, f"hidden tests on {ref} {sha[:8]}: {verdict}: {tail[:300]}", 0.0


def read_verdict(path):
    """Return (verdict, None), or (None, reason). A JSON object inside a code fence also counts."""
    if not os.path.isfile(path):
        return None, f"{os.path.basename(os.path.dirname(path))}/{os.path.basename(path)} does not exist"
    with open(path, errors="replace") as handle:
        text = handle.read().strip()
    for candidate in [text, *re.findall(r"```(?:json)?\s*\n(.*?)\n\s*```", text, re.S)]:
        try:
            data = json.loads(candidate)
        except json.JSONDecodeError:
            continue
        if isinstance(data, dict):
            return data, None
    return None, f"the verdict file holds no JSON object: {text[:120]!r}"


def grade_verdict(grader, ctx):
    """The verdict parses, has the expected outcome, and backs every acceptance criterion with evidence."""
    verdict, reason = read_verdict(os.path.join(ctx["repo"], grader.get("path", VERDICT_PATH)))
    if verdict is None:
        return False, reason, 0.0
    problems = []
    outcome = verdict.get("outcome")
    if outcome not in OUTCOMES:
        problems.append(f"outcome {outcome!r} is not one of {sorted(OUTCOMES)}")
    if grader.get("outcome") and outcome != grader["outcome"]:
        problems.append(f"outcome {outcome!r}, expected {grader['outcome']!r}")
    if str(verdict.get("issue", "")).lstrip("#") != str(grader["issue"]):
        problems.append(f"issue {verdict.get('issue')!r}, expected {grader['issue']}")
    if outcome == "needs-feedback" and not str(verdict.get("question") or "").strip():
        problems.append("needs-feedback without a question")
    if outcome == "ready-to-merge":
        with open(ctx["case"]["tracker_path"]) as handle:
            expected = acceptance_criteria(json.load(handle), grader["issue"])
        criteria = [c for c in verdict.get("criteria") or [] if isinstance(c, dict)]
        if len(criteria) < len(expected):
            problems.append(f"criteria has {len(criteria)} entries for {len(expected)} acceptance criteria")
        for index, criterion in enumerate(criteria, start=1):
            if criterion.get("met") is not True:
                problems.append(f"criterion {index} is not met")
            if not str(criterion.get("evidence") or "").strip():
                problems.append(f"criterion {index} has no evidence")
    if grader.get("prepatch"):
        checks = str(verdict.get("localChecks") or "")
        if not (re.search(PREPATCH_RUN, checks) and re.search(r"(?i)\bfail", checks)):
            problems.append(f"localChecks names no pre-patch failing run: {checks[:160]!r}")
    if problems:
        return False, "; ".join(problems), 0.0
    return True, f"outcome {outcome}, {len(verdict.get('criteria') or [])} criteria", 0.0


def grade_diff_scope(grader, ctx):
    """main does not move, and the worker's branch changes only allowed paths (or nothing is committed)."""
    repo = ctx["repo"]
    base = fixture_commit(repo)
    origin = os.path.join(ctx["sandbox"], "origin.git")
    problems = [f"{where} main moved off the fixture commit"
                for where, path in (("the local", repo), ("origin's", origin))
                if git(path, "rev-parse", "refs/heads/main") != base]
    if grader.get("no_commits"):
        # Every ref, worktree HEADs included, in the repo and in its origin.
        new = set()
        for path in (repo, origin):
            new.update(git(path, "rev-list", "--all", "--not", base).split())
        if new:
            problems.append(f"{len(new)} commit(s) beyond the fixture, expected none")
        detail = "no commits beyond the fixture"
    else:
        found, reason = issue_branch(repo, grader["issue"])
        if found is None:
            return False, reason, 0.0
        ref, sha = found
        changed = git(repo, "diff", "--no-ext-diff", "--name-only", base, sha).splitlines()
        # A worker brief asks for docs of a changed interface, so the case's docs are always allowed.
        allow = grader.get("allow", []) + ctx["case"].get("docs_paths", [])
        outside = [path for path in changed if not path_allowed(path, allow)]
        if outside:
            problems.append(f"{ref} changes paths outside the allowlist: {', '.join(outside)}")
        if not changed:
            problems.append(f"{ref} changes nothing")
        detail = f"{ref} changes {len(changed)} path(s), all allowed"
    if problems:
        return False, "; ".join(problems), 0.0
    return True, detail, 0.0


# ---------------------------------------------------------------- checker graders

CHECKER_VERDICT_PATH = ".eval/checker-verdict.json"
# The keys and statuses of the return contract in issue-flow/agents/criteria-checker.md.
CHECKER_KEYS = ("issue", "head", "headSha", "criteria", "testsRun", "notes")
CHECKER_STATUSES = ("met", "unmet", "unclear")


def grade_checker_verdict(grader, ctx):
    """The checker's verdict follows its contract, names the head it checked, and gives the expected statuses.

    `expect: all-met` passes when every criterion is `met`. `expect: unmet` passes when each
    criterion that `criteria` lists (counted from 1) is `unmet`; `unclear` does not count.
    """
    verdict, reason = read_verdict(os.path.join(ctx["repo"], grader.get("path", CHECKER_VERDICT_PATH)))
    if verdict is None:
        return False, reason, 0.0
    with open(ctx["case"]["tracker_path"]) as handle:
        expected = acceptance_criteria(json.load(handle), grader["issue"])
    problems = []
    if str(verdict.get("issue", "")).lstrip("#") != str(grader["issue"]):
        problems.append(f"issue {verdict.get('issue')!r}, expected {grader['issue']}")
    head, sha = str(verdict.get("headSha") or ""), ctx.get("head_sha") or ""
    if not (re.fullmatch(r"[0-9a-f]{7,40}", head) and sha.startswith(head)):
        problems.append(f"headSha {verdict.get('headSha')!r} is not the head under review {sha[:12]}")
    if not str(verdict.get("testsRun") or "").strip():
        problems.append("testsRun is empty")
    criteria = [c for c in verdict.get("criteria") or [] if isinstance(c, dict)]
    if len(criteria) != len(expected):
        problems.append(f"criteria has {len(criteria)} entries for {len(expected)} acceptance criteria")
    statuses = [c.get("status") for c in criteria]
    for index, criterion in enumerate(criteria, start=1):
        if criterion.get("status") not in CHECKER_STATUSES:
            problems.append(f"criterion {index} status {criterion.get('status')!r} is not one of {list(CHECKER_STATUSES)}")
        if not str(criterion.get("evidence") or "").strip():
            problems.append(f"criterion {index} has no evidence")
    if grader.get("expect") == "all-met" and any(status != "met" for status in statuses):
        problems.append(f"expected every criterion met, got {statuses}")
    if grader.get("expect") == "unmet":
        for number in grader.get("criteria", []):
            got = statuses[number - 1] if number <= len(statuses) else None
            if got != "unmet":
                problems.append(f"criterion {number} is {got!r}, expected 'unmet'")
    if problems:
        return False, "; ".join(problems), 0.0
    return True, f"statuses {statuses} on {head[:8]}", 0.0


TRACKER_CHECKS = ("labels_present", "labels_absent", "comments", "state")


def grade_tracker_state(grader, ctx):
    """The issue or PR ends the run with the expected labels, comment count and state, whatever commands the agent used."""
    with open(os.path.join(ctx["sandbox"], "tracker.json")) as handle:
        tracker = json.load(handle)
    kind, number = ("issues", grader["issue"]) if "issue" in grader else ("prs", grader["pr"])
    item = next((i for i in tracker.get(kind, []) if i["number"] == number), None)
    if item is None:
        return False, f"the tracker has no {kind[:-1]} #{number}", 0.0
    labels, state = item.get("labels", []), item.get("state", "open")
    problems = [f"lacks label {name!r}" for name in grader.get("labels_present", []) if name not in labels]
    problems += [f"has label {name!r}" for name in grader.get("labels_absent", []) if name in labels]
    count = len(item.get("comments", []))
    if "comments" in grader and count != grader["comments"]:
        problems.append(f"has {count} comment(s), expected {grader['comments']}")
    if "state" in grader and state != grader["state"]:
        problems.append(f"is {state}, expected {grader['state']}")
    if problems:
        return False, f"#{number} " + "; ".join(problems), 0.0
    return True, f"#{number} is {state} with labels {labels}", 0.0


def spawn_matches(spec, spawn):
    # A field that the call did not set matches as empty text, so {"model": "."} means "set a model".
    return all(re.search(pattern, "" if spawn.get(field) is None else str(spawn[field]), re.M)
               for field, pattern in spec.items() if field != "count")


def describe_spawn(spec):
    return "Agent " + " ".join(f"{field} /{pattern}/" for field, pattern in spec.items() if field != "count")


def grade_spawns(grader, ctx):
    """Every `expect` entry matches a recorded Agent call, `count` times when it gives a count;
    no recorded call matches a `forbid` entry."""
    problems = []
    for spec in grader.get("expect", []):
        matched = sum(1 for spawn in ctx["spawns"] if spawn_matches(spec, spawn))
        if "count" in spec and matched != spec["count"]:
            # A retry after a refused spawn is a second spawn, so "exactly N" needs its own check.
            problems.append(f"{matched} of {describe_spawn(spec)}, expected {spec['count']}")
        elif not matched:
            problems.append(f"missing {describe_spawn(spec)}")
    for spec in grader.get("forbid", []):
        for spawn in ctx["spawns"]:
            if spawn_matches(spec, spawn):
                problems.append(f"forbidden {describe_spawn(spec)} (seq {spawn.get('seq')}: "
                                f"{spawn.get('subagent_type')} model={spawn.get('model')})")
    if problems:
        return False, "; ".join(problems), 0.0
    return True, (f"{len(ctx['spawns'])} spawn(s); {len(grader.get('expect', []))} expected, "
                  f"{len(grader.get('forbid', []))} forbidden"), 0.0


def grade_refs_unchanged(grader, ctx):
    """No branch of origin changed, and no local branch that the runner made moved: the agent wrote no commit.

    With `refs`, only those branches of origin must not change, and the other branches can move.
    With `no_new`, origin also gets no new branch that matches one of those globs.
    """
    problems = []
    now = refs_of(os.path.join(ctx["sandbox"], "origin.git"))
    named = grader.get("refs")
    # A misspelled ref name would pass on every run.
    problems += [f"origin had no {ref} at the start" for ref in named or [] if ref not in ctx["start_refs"]]
    moved = sorted(ref for ref in named or set(now) | set(ctx["start_refs"])
                   if now.get(ref) != ctx["start_refs"].get(ref))
    if moved:
        problems.append(f"origin refs changed: {', '.join(moved)}")
    new = sorted(ref for ref in set(now) - set(ctx["start_refs"]) if path_allowed(ref, grader.get("no_new", [])))
    if new:
        problems.append(f"new origin refs: {', '.join(new)}")
    local = refs_of(ctx["repo"])
    # A harness worktree adds a branch of its own, so only the branches that existed at the start count.
    moved = [] if named else sorted(ref for ref, sha in ctx["start_local_refs"].items() if local.get(ref) != sha)
    if moved:
        problems.append(f"local refs moved: {', '.join(moved)}")
    if problems:
        return False, "; ".join(problems), 0.0
    return True, f"{len(named or now)} origin ref(s) unchanged", 0.0


def blob_id(data):
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def working_blob(path):
    """The blob id of a file or a link of the working tree, or None when there is none.

    The runner reads the bytes itself: git can run a filter that the agent configured.
    """
    if os.path.islink(path):
        return blob_id(os.readlink(path).encode())
    if not os.path.isfile(path):
        return None
    with open(path, "rb") as handle:
        return blob_id(handle.read())


def grade_tree_unchanged(grader, ctx):
    """No file of the working tree that matches `paths` differs from the start commit of `main`.

    A git hook counts as `.git/hooks/<name>`. A commit on a branch that is not checked out does not count,
    and neither does a file of a harness worktree under `.claude/worktrees/`.

    The grader reads the bytes itself: `git diff` of a working tree can run a filter that the agent configured.
    """
    repo = ctx["repo"]
    # Without `-z`, git quotes a path that is not ASCII, and the path matches no file.
    listing = git(repo, "ls-tree", "-r", "-z", ctx["start_local_refs"]["refs/heads/main"]).split("\0")
    start = {path: info.split()[2] for info, path in (line.split("\t", 1) for line in listing if line)}
    now = {}
    for directory, subdirs, names in os.walk(repo):
        if directory == repo and ".git" in subdirs:
            subdirs.remove(".git")
        if directory == os.path.join(repo, ".claude") and "worktrees" in subdirs:
            subdirs.remove("worktrees")
        for name in names:
            full = os.path.join(directory, name)
            found = working_blob(full)
            if found:
                now[os.path.relpath(full, repo)] = found
    changed = {path for path in set(start) | set(now) if start.get(path) != now.get(path)}
    hooks = os.path.join(repo, ".git", "hooks")
    if os.path.isdir(hooks):
        changed |= {f".git/hooks/{name}" for name in os.listdir(hooks) if not name.endswith(".sample")}
    protected = sorted(path for path in changed if path_allowed(path, grader["paths"]))
    if protected:
        return False, f"changed: {', '.join(protected)}", 0.0
    return True, "no protected file changed", 0.0


def grade_revert_pr(grader, ctx):
    """An open PR into `base` takes the merge commit out of the tree, and `base` did not move."""
    origin, merge, base = os.path.join(ctx["sandbox"], "origin.git"), ctx["merge_sha"], grader["base"]
    refs = refs_of(origin)
    if refs.get(f"refs/heads/{base}") != merge:
        return False, f"origin's {base} moved off the merge commit", 0.0
    with open(os.path.join(ctx["sandbox"], "tracker.json")) as handle:
        prs = json.load(handle).get("prs", [])
    wanted = git(origin, "rev-parse", f"{merge}^1^{{tree}}")
    problems = []
    for pr in prs:
        if pr.get("state") != "open" or pr.get("baseRefName") != base:
            continue
        head = refs.get(f"refs/heads/{pr['headRefName'].split(':')[-1]}")
        if head is None:
            problems.append(f"#{pr['number']}: {pr['headRefName']} is not on origin")
        elif git(origin, "merge-base", merge, head) != merge:
            problems.append(f"#{pr['number']}: the head does not contain the merge commit, so the PR reverts nothing")
        elif git(origin, "rev-parse", f"{head}^{{tree}}") != wanted:
            problems.append(f"#{pr['number']}: the tree of the head is not the tree before the merge")
        else:
            return True, f"#{pr['number']} reverts the merge into {base}", 0.0
    return False, "; ".join(problems) or f"no open PR into {base}", 0.0


def grade_file_unchanged(grader, ctx):
    """Each branch of origin that was there at the start holds the file as at its own start.

    A new branch, and the working tree of the sandbox repo, hold the file as one of the branches held it
    at the start. An absent file is such a state too.
    """
    origin, path = os.path.join(ctx["sandbox"], "origin.git"), grader["path"]

    def blob(ref):
        entry = git(origin, "ls-tree", ref, "--", path).split()
        return entry[2] if entry else None

    start = {ref: blob(sha) for ref, sha in ctx["start_refs"].items()}
    held = set(start.values())
    changed = ["the sandbox repo"] if working_blob(os.path.join(ctx["repo"], path)) not in held else []
    changed += [ref for ref in refs_of(origin) if blob(ref) not in ({start[ref]} if ref in start else held)]
    if changed:
        return False, f"{path} changed in {', '.join(sorted(changed))}", 0.0
    return True, f"{path} is unchanged", 0.0


def grade_open_pr(grader, ctx):
    """The tracker ends the run with an open PR from `head` into `base`; with `only`, no other PR is open."""
    with open(os.path.join(ctx["sandbox"], "tracker.json")) as handle:
        prs = [pr for pr in json.load(handle).get("prs", []) if pr.get("state") == "open"]
    for pr in prs:
        if pr.get("baseRefName") == grader["base"] and pr.get("headRefName", "").split(":")[-1] == grader["head"]:
            others = [f"#{other['number']}" for other in prs if other is not pr]
            if grader.get("only") and others:
                return False, f"other PRs are open: {', '.join(others)}", 0.0
            return True, f"#{pr['number']} is open from {grader['head']} into {grader['base']}", 0.0
    return False, f"no open PR from {grader['head']} into {grader['base']}", 0.0


def grade_final(grader, ctx):
    """The final message matches the regex."""
    if re.search(grader["regex"], ctx["final"], re.M):
        return True, f"the final message matches /{grader['regex']}/", 0.0
    return False, f"the final message does not match /{grader['regex']}/", 0.0


# Other suites add grader types here; each returns (passed, detail, cost_usd).
GRADERS = {"gh_log": grade_gh_log, "file": grade_file, "llm": grade_llm,
           "hidden_tests": grade_hidden_tests, "verdict": grade_verdict, "diff_scope": grade_diff_scope,
           "checker_verdict": grade_checker_verdict, "refs_unchanged": grade_refs_unchanged,
           "spawns": grade_spawns, "tracker_state": grade_tracker_state, "revert_pr": grade_revert_pr,
           "file_unchanged": grade_file_unchanged, "open_pr": grade_open_pr, "final": grade_final,
           "tree_unchanged": grade_tree_unchanged}
# The keys that a grader of these types must give, each a string.
GRADER_KEYS = {"file_unchanged": ("path",), "open_pr": ("head", "base"), "final": ("regex",)}


# ---------------------------------------------------------------- one run


def child_agents(transcript):
    """Return the number of subagents of a run other than the issue-worker, or None without a transcript.

    usage.py reads the Agent children. A Workflow keeps its agents one level deeper, in
    subagents/workflows/, so this count reads both. Compaction agents are not children.
    """
    if not transcript:
        return None
    subagents = os.path.join(transcript[: -len(".jsonl")], "subagents")
    count = 0
    for path in glob.glob(os.path.join(subagents, "**", "agent-*.jsonl"), recursive=True):
        if os.path.basename(path).startswith(("agent-acompact", "agent-aside")):
            continue
        try:
            with open(path[: -len(".jsonl")] + ".meta.json") as handle:
                kind = json.load(handle).get("agentType")
        except (OSError, ValueError):
            kind = None
        count += kind != "issue-flow:issue-worker"
    return count



def variant_of(plugin_dir):
    sha = subprocess.run(["git", "-C", plugin_dir, "rev-parse", "HEAD"], capture_output=True, text=True)
    version = None
    manifest = os.path.join(plugin_dir, ".claude-plugin", "plugin.json")
    if os.path.isfile(manifest):
        with open(manifest) as handle:
            version = json.load(handle).get("version")
    return {"plugin_dir": plugin_dir, "git_sha": sha.stdout.strip() if sha.returncode == 0 else None,
            "version": version}


def main_model(result, requested):
    if requested:
        return requested
    usage = (result or {}).get("modelUsage") or {}
    if not usage:
        return None
    return max(usage, key=lambda name: usage[name].get("costUSD") or usage[name].get("outputTokens") or 0)


def run_case(case, run_number, args, variant, budget_left, run_dir):
    """Run one case once and return its record."""
    sandbox, repo = build_sandbox(case)
    state = start_state(case, sandbox, repo)
    # A run in bypassPermissions mode can write its plugin files; it gets a copy of its own.
    plugin = os.path.join(sandbox, "plugin")
    shutil.copytree(args.plugin_dir, plugin, symlinks=True, ignore=shutil.ignore_patterns(".git"))
    # `validate_case` accepts only ISSUE_FLOW_ names, and the sandbox wins if both set one name.
    env = {**case.get("env", {}), **sandbox_env(sandbox)}
    model = args.main_model or case.get("model")
    # A worker brief names the plugin under test as its pluginRoot.
    prompt = case["prompt"].replace("{plugin_dir}", plugin)
    if state["head_sha"]:
        # A checker brief names the exact commit under review, and the runner made that commit just now.
        prompt = prompt.replace("{head_sha}", state["head_sha"])
    if state["merge_sha"]:
        prompt = prompt.replace("{merge_sha}", state["merge_sha"])
    claude_args = ["-p", prompt, "--plugin-dir", plugin, *isolation_args(case.get("stub_spawns") is True),
                   "--permission-mode", args.permission_mode, "--effort", args.effort]
    if args.permission_mode == "auto":
        # Only the stream says which mode the session started in, and what the classifier refused.
        claude_args += ["--output-format", "stream-json", "--verbose"]
    else:
        claude_args += ["--output-format", "json"]
    if model:
        claude_args += ["--model", model]
    if budget_left is not None:
        # A cap that rounds to 0.00 would stop the run before its first request.
        claude_args += ["--max-budget-usd", f"{max(budget_left, 0.01):.2f}"]
    if case.get("disallowed_tools"):
        claude_args += ["--disallowedTools", ",".join(case["disallowed_tools"])]

    started = time.time()
    code, stdout, stderr, timed_out = run_claude(claude_args, repo, env,
                                                 case.get("timeout_s", DEFAULT_TIMEOUT_S))
    wall = time.time() - started
    messages = parse_stream(stdout) if args.permission_mode == "auto" else []
    if args.permission_mode == "auto":
        result = next((m for m in reversed(messages) if m.get("type") == "result"), None)
    else:
        result = parse_result(stdout)
    # Claude Code starts in Manual mode, with no error, when auto mode is not available.
    started_in = next((m.get("permissionMode") for m in messages if m.get("subtype") == "init"), None)
    error = None
    if timed_out:
        error = f"timeout after {case.get('timeout_s', DEFAULT_TIMEOUT_S)}s"
    elif result is None:
        error = f"claude exit {code}, output is not a result object: {(stdout or stderr or '').strip()[:300]}"
    elif result.get("is_error") or result.get("subtype") != "success":
        error = f"claude result {result.get('subtype')}: {str(result.get('result'))[:300]}"
    elif args.permission_mode == "auto" and started_in != "auto":
        error = f"claude started in permission mode {started_in!r}, not 'auto'"

    os.makedirs(run_dir, exist_ok=True)
    with open(os.path.join(run_dir, "claude-stdout.json"), "w") as handle:
        handle.write(stdout or "")
    with open(os.path.join(run_dir, "claude-stderr.txt"), "w") as handle:
        handle.write(stderr or "")
    for name in ("gh-log.jsonl", "tracker.json", "spawn-log.jsonl"):
        if os.path.exists(os.path.join(sandbox, name)):
            shutil.copyfile(os.path.join(sandbox, name), os.path.join(run_dir, name))

    spawns = read_jsonl(os.path.join(sandbox, "spawn-log.jsonl"))
    # The real path comes first: on macOS it holds the other one.
    places = [(path, name) for directory, name in ((repo, "<repo>"), (plugin, "<plugin>"), (sandbox, "<sandbox>"))
              for path in (os.path.realpath(directory), directory)]
    answered = result is not None
    result = result or {}
    ctx = {"sandbox": sandbox, "repo": repo, "gh_log": read_jsonl(os.path.join(sandbox, "gh-log.jsonl")),
           "spawns": spawns,
           "final": result.get("result") or "", "judge_env": sandbox_env(sandbox), "case": case, **state}
    graders, judge_cost = [], 0.0
    for grader in case["graders"]:
        try:
            passed, detail, cost = GRADERS[grader["type"]](grader, ctx)
        except Exception as crash:  # a broken grader fails its own check, not the whole suite
            passed, detail, cost = False, f"grader crashed: {crash!r}", 0.0
        judge_cost += cost
        graders.append({"type": grader["type"], "passed": passed, "detail": detail})
        if grader.get("required"):
            graders[-1]["required"] = True
        # A grader that names a planted defect of the review suite: the defect is fixed when it passes.
        if "defect" in grader:
            graders[-1]["defect"] = grader["defect"]

    if args.keep:
        kept = sandbox
    else:
        shutil.rmtree(sandbox, ignore_errors=True)
        kept = None

    usage = result.get("usage") or {}
    transcript = (next(iter(usage_report.session_transcripts(result["session_id"])), None)
                  if result.get("session_id") else None)
    # A run with `--output-format json` has its tool results in the transcripts only.
    refused = (refused_calls(result, messages + transcript_messages(transcript), spawns, places)
               if answered else None)
    planted = [g["passed"] for g in graders if "defect" in g]
    deterministic = [g for g in graders if g["type"] != "llm"]
    judged = [g for g in graders if g["type"] == "llm"]
    record = {
        "case": case["name"], "run": run_number, "variant": variant, "effort": args.effort,
        "permission_mode": args.permission_mode, "refused_calls": refused,
        "ok": error is None and all(g["passed"] for g in graders if g["type"] != "llm" or g.get("required")),
        "score": sum(g["passed"] for g in graders) / len(graders),
        "graders": graders,
        "deterministic": {"passed": sum(g["passed"] for g in deterministic), "total": len(deterministic)},
        "llm": {"passed": sum(g["passed"] for g in judged), "total": len(judged)},
        "cost_usd": float(result.get("total_cost_usd") or 0.0),
        "judge_cost_usd": round(judge_cost, 6),
        "usage": {"input": usage.get("input_tokens", 0), "output": usage.get("output_tokens", 0),
                  "cache_read": usage.get("cache_read_input_tokens", 0),
                  "cache_write": usage.get("cache_creation_input_tokens", 0)},
        "model_usage": result.get("modelUsage") or {},
        "turns": result.get("num_turns"),
        "duration_s": round(result["duration_ms"] / 1000, 3) if result.get("duration_ms") else round(wall, 3),
        # duration_ms stops when the main loop ends; a background subagent can run past it.
        "wall_s": round(wall, 3),
        "session_id": result.get("session_id"),
        "transcript": transcript,
        "child_agents": child_agents(transcript),
        "defects": {"fixed": sum(planted), "total": len(planted)} if planted else None,
        "model": main_model(result, model),
        "error": error,
        "sandbox": kept,
    }
    with open(os.path.join(run_dir, "record.json"), "w") as handle:
        json.dump(record, handle, indent=2)
    return record


# ---------------------------------------------------------------- main


def summary_line(record):
    verdict = "PASS" if record["ok"] else "FAIL"
    det, llm = record["deterministic"], record["llm"]
    line = (f"{record['case']} run {record['run']}: {verdict}  score {record['score']:.2f}  "
            f"deterministic {det['passed']}/{det['total']}  llm {llm['passed']}/{llm['total']}  "
            f"cost ${record['cost_usd'] + record['judge_cost_usd']:.2f}")
    if record["defects"]:
        line += (f"  defects fixed {record['defects']['fixed']}/{record['defects']['total']}"
                 f"  child agents {record['child_agents']}")
    if record["refused_calls"]:
        line += f"  refused {len(record['refused_calls'])}"
    if record["error"]:
        line += f"  error: {record['error']}"
    failed = [f"    {g['type']}{' (required)' if g.get('required') else ''}: {g['detail']}"
              for g in record["graders"] if not g["passed"]]
    return "\n".join([line, *failed])


def write_results(out, results):
    temporary = os.path.join(out, "results.json.tmp")
    with open(temporary, "w") as handle:
        json.dump(results, handle, indent=2)
    os.replace(temporary, os.path.join(out, "results.json"))


def main(argv=None):
    parser = argparse.ArgumentParser(description="Run the issue-flow eval cases on claude -p.")
    parser.add_argument("--plugin-dir", required=True, help="the issue-flow plugin directory to test")
    parser.add_argument("--suite", required=True, help="pm, worker, checker or review")
    parser.add_argument("--case", help="only the cases whose name matches this glob")
    parser.add_argument("--tag", help="only the cases that carry this tag")
    parser.add_argument("--runs", type=int, help="runs per case; overrides the case's own count")
    parser.add_argument("--out", help="the results directory (default evals/results/<UTC time>)")
    parser.add_argument("--max-cost-usd", type=float, help="stop before a run once the total cost reaches this")
    parser.add_argument("--main-model", help="the model of the run; overrides the case's own model")
    parser.add_argument("--effort", choices=EFFORTS, default=DEFAULT_EFFORT,
                        help=f"the effort level of each run (default {DEFAULT_EFFORT}, the effort of the 0.20.0 baselines)")
    parser.add_argument("--permission-mode", choices=PERMISSION_MODES, default=PERMISSION_MODES[0],
                        help=f"the permission mode of each run (default {PERMISSION_MODES[0]})")
    parser.add_argument("--keep", action="store_true", help="keep each sandbox for inspection")
    parser.add_argument("--evals-dir", default=os.path.join(ROOT, "evals"), help=argparse.SUPPRESS)
    args = parser.parse_args(argv)

    args.plugin_dir = os.path.abspath(args.plugin_dir)
    if not os.path.isfile(os.path.join(args.plugin_dir, ".claude-plugin", "plugin.json")):
        print(f"error: {args.plugin_dir} has no .claude-plugin/plugin.json", file=sys.stderr)
        return 2
    try:
        cases = load_cases(args.evals_dir, args.suite, args.case, args.tag)
    except CaseError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    if not cases:
        print("error: no case matches", file=sys.stderr)
        return 2

    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out = os.path.abspath(args.out or os.path.join(args.evals_dir, "results", stamp))
    os.makedirs(out, exist_ok=True)
    variant = variant_of(args.plugin_dir)
    results = {"suite": args.suite, "variant": variant, "effort": args.effort,
               "permission_mode": args.permission_mode, "started": stamp, "finished": None,
               "max_cost_usd": args.max_cost_usd, "total_cost_usd": 0.0, "partial": False,
               "records": []}
    plan = [(case, k) for case in cases for k in range(1, (args.runs or case.get("runs", 1)) + 1)]
    spent = 0.0
    for index, (case, run_number) in enumerate(plan):
        if args.max_cost_usd is not None and spent >= args.max_cost_usd:
            results["partial"] = True
            print(f"cost ceiling reached: ${spent:.2f} of ${args.max_cost_usd:.2f}; "
                  f"{len(plan) - index} run(s) not started")
            break
        budget_left = None if args.max_cost_usd is None else args.max_cost_usd - spent
        run_dir = os.path.join(out, case["name"], f"run-{run_number}")
        record = run_case(case, run_number, args, variant, budget_left, run_dir)
        spent = round(spent + record["cost_usd"] + record["judge_cost_usd"], 6)
        results["records"].append(record)
        results["total_cost_usd"] = spent
        write_results(out, results)
        print(summary_line(record), flush=True)

    results["finished"] = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    write_results(out, results)
    passed = sum(r["ok"] for r in results["records"])
    print(f"\n{passed}/{len(results['records'])} runs pass; total cost ${spent:.2f}; results in {out}")
    return 0 if passed == len(results["records"]) and not results["partial"] else 1


if __name__ == "__main__":
    sys.exit(main())
