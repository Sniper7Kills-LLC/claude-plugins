# issue-flow evals

The evals measure what the issue-flow plugin does, so that a change to the plugin can be
compared with the version before it. Each eval case gives the PM or a worker one concrete
situation. The runner runs the case on headless `claude -p`, and then grades what the
agent did.

The evals do not ship with the plugin. They live at the repository level, and
`scripts/run-evals.py` runs them.

## Why our own runner

`claude plugin eval` has no code graders and no commands after a run. Its case `env`
accepts only `EVAL_*` keys, so a fake `gh` cannot go first on `PATH`. It also gives no
token counts per run. The operator decided on 2026-11-21 to use our own runner on
`claude -p` instead (Sniper7Kills-LLC/claude-plugins#102).

## Directory layout

| Path | Content |
|---|---|
| `evals/fakegh/gh` | The fake `gh`. It serves the tracker of one run and logs every call. |
| `evals/stub-spawn.py` | The spawn stub. In a case with `stub_spawns`, it records each `Agent` call and refuses it (see "The spawn stub"). |
| `evals/pm/<case>/case.json` | One PM case (the case format is below). |
| `evals/pm/<case>/tracker.json` | The tracker state at the start of that case. |
| `evals/pm/_fixture/` | The git repo that the PM cases start from. A directory without `case.json` is not a case. |
| `evals/pm/_fixture_batches/` | The repo of `pm-repeat-finding`, `pm-repeat-finding-text` and `pm-single-finding`, with the subcommands that the three batches of their tracker added. |
| `evals/pm/_fixture_deploy/` | The small web app that the deploy cases start from. Its run configuration has a deploy target. |
| `evals/pm/_deploy_patches/` | The commits that the deploy cases merge into `main`. |
| `evals/worker/<case>/case.json` | One worker case (Sniper7Kills-LLC/claude-plugins#103). The worker suite is below. |
| `evals/worker/<case>/tracker.json` | The tracker state for that case: one issue, with its acceptance criteria. |
| `evals/worker/<case>/hidden/` | The hidden tests of that case. The agent never sees them. |
| `evals/worker/<case>/reference.patch` | A reference solution. A test proves that the hidden tests pass with it. |
| `evals/worker/_fixture/` | The small project that the cases tagged `small` start from. |
| `evals/worker/_fixture_large/` | The large project that the cases tagged `large` start from (Sniper7Kills-LLC/claude-plugins#117). |
| `evals/checker/<case>/case.json` | One criteria-checker case (Sniper7Kills-LLC/claude-plugins#119). The checker suite is below. |
| `evals/checker/checker-required-test-edit/judge-verdicts.jsonl` | Fixed verdicts with the correct answer of the judge. `scripts/calibrate-judge.py` reads them. |
| `evals/review/<case>/` | One self-review case (Sniper7Kills-LLC/claude-plugins#130). The review suite is below. |
| `evals/review/variants/` | One patch for each variant of the self-review step. |
| `evals/REVIEW.md` | The report that compares the self-review variants. |
| `evals/results/` | Run results. Git ignores this directory. |
| `evals/baselines/<suite>/` | The newest full run records of the PM, worker and checker suites: `pm/`, `worker/`, `checker/` and `checker-test-changes/`. |
| `evals/BASELINE.md` | The numbers of the 0.20.0 and 0.21.0 measurements. |
| `evals/rule-inventory.json` | The rule inventory of the PM `SKILL.md` at 0.20.0. `python3 scripts/rule-coverage.py extract` makes it, and `check` verifies a skill tree against it (Sniper7Kills-LLC/claude-plugins#104). |

## How to run

```bash
python3 scripts/run-evals.py --plugin-dir issue-flow --suite pm
```

| Flag | Effect |
|---|---|
| `--plugin-dir <path>` | The plugin directory to test. It must contain `.claude-plugin/plugin.json`. |
| `--suite pm\|worker\|checker\|review` | The suite: the directory under `evals/`. |
| `--case <glob>` | Run only the cases whose name matches the glob. |
| `--tag <tag>` | Run only the cases that carry the tag, for example `c1-gate`. |
| `--runs N` | Runs per case. Without it, each case uses its own `runs` value. |
| `--out <dir>` | The results directory. The default is `evals/results/<UTC time>/`. |
| `--max-cost-usd X` | The cost ceiling of this one invocation, not of a suite or a day: each new invocation starts again at $0 (see "Cost"). |
| `--main-model <id>` | The model of the run. It overrides the model of the case. |
| `--effort low\|medium\|high\|xhigh\|max` | The effort level of each run. The default is `medium`, the effort of the 0.20.0 baselines. See "Effort". |
| `--permission-mode bypassPermissions\|auto` | The permission mode of each run. The default is `bypassPermissions`. See "Auto mode". |
| `--keep` | Keep each sandbox, and write its path into the run record. |

To test an older version, make a worktree of its tag and point `--plugin-dir` at it:

```bash
git worktree add --detach /tmp/if-0.20.0 issue-flow--v0.20.0
python3 scripts/run-evals.py --plugin-dir /tmp/if-0.20.0/issue-flow --suite pm --runs 3
```

The runner runs one case at a time. The exit code is 0 when every run passes and the
ceiling did not stop the suite, 1 when not, and 2 for a bad flag or a bad case file.

## Quick start: a smoke test

A smoke test runs one case of each suite once. It shows that the runner, the sandbox and
the plugin work. It costs about $1 (the dogfood run of 2026-11-21 cost $0.77 for both).

Give the inner plugin directory, `<worktree>/issue-flow`, not the worktree root. A
directory without `.claude-plugin/plugin.json` stops the runner with exit 2.

```bash
git worktree add --detach /tmp/if-0.20.0 issue-flow--v0.20.0   # the plugin version to test
python3 scripts/run-evals.py --plugin-dir /tmp/if-0.20.0/issue-flow --suite pm \
    --case pm-triage --runs 1 --max-cost-usd 2 --out evals/results/smoke-pm
python3 scripts/run-evals.py --plugin-dir /tmp/if-0.20.0/issue-flow --suite worker \
    --case worker-easy-negative-qty --runs 1 --max-cost-usd 2 --out evals/results/smoke-worker
python3 scripts/eval-compare.py evals/baselines/pm evals/results/smoke-pm          # exits 5
python3 scripts/eval-compare.py evals/baselines/worker evals/results/smoke-worker  # exits 5
git worktree remove /tmp/if-0.20.0
```

`--out` may be any directory. `evals/results/` is the default place, and Git ignores it.

`--max-cost-usd` applies to each invocation by itself, so these two commands can spend up
to $4 together.

A smoke test is not a decision, so both `eval-compare.py` commands above exit 5 with
"smoke test only, not a decision". The script refuses a candidate that has fewer cases or
fewer runs per case than the baseline. One run of a case can differ from the 3-run mean by more than the
margins of the decision rules. In the dogfood run, one `pm-triage` run used 186,639 PM
tokens against a baseline mean of 244,830, with no change to the plugin.

## Safety: what a run can touch

Each run happens in a new temporary directory, the sandbox:

- `repo/` is a copy of the case fixture, as a git repo on `main`. Its only remote is
  `origin`, a local bare repo at `origin.git/` in the same sandbox.
- `tracker.json` is a copy of the case tracker. The fake `gh` reads and writes it.
- `evals/fakegh/` is first on `PATH`, so `gh` is the fake.
- `GH_TOKEN` and `GITHUB_TOKEN` are a fake token, and `GH_CONFIG_DIR` is an empty
  directory. If a run calls a real `gh` by its full path, the real `gh` cannot log in.
- Git reads no host config: `GIT_CONFIG_GLOBAL=/dev/null` and `GIT_CONFIG_NOSYSTEM=1`.
  Thus the run has no credential helper, no `url.*.insteadOf` and no signing key of the
  host. `GIT_SSH_COMMAND=false` makes every ssh remote fail, and `GIT_TERMINAL_PROMPT=0`
  stops git from asking for a password. The run commits as `eval <eval@example.invalid>`.
- `plugin/` is a copy of `--plugin-dir`, without `.git`. The run loads the copy, and
  `{plugin_dir}` in a prompt names the copy. A run in `bypassPermissions` mode can change
  its plugin files, but not the files of the plugin under test.

The runner also isolates the run from the host's Claude Code setup:

- `--settings` turns off the installed `issue-flow@sniper7kills`, so only `--plugin-dir`
  loads.
- `--setting-sources project,local` keeps the host's user settings out, with their hooks
  and plugins.
- `--strict-mcp-config` keeps every MCP server out.
- `--permission-mode bypassPermissions` lets the run work without a person. This is safe
  only because of the sandbox. Never point a run at a real checkout. With
  `--permission-mode auto`, a classifier of Claude Code checks the calls instead. See "Auto
  mode".

A live check on 2026-11-21 (Claude Code 2.1.330, one Haiku run for $0.002 with the runner's
own flags and environment) found that `--setting-sources project,local` keeps these out
of a run:

- The user's `~/.claude/CLAUDE.md`. The run found no CLAUDE.md or memory text in its
  context.
- The user agents in `~/.claude/agents/`. The `Agent` tool listed only the built-in agents
  and the agents of `--plugin-dir`.
- The user skills in `~/.claude/skills/`. The run listed only the built-in skills and the
  skills of `--plugin-dir`.

Auto-memory stays on: the system prompt names a memory directory for the sandbox project.
That directory is new and empty for each sandbox, so no host memory reaches the run. No
extra flag is necessary. If a later Claude Code version changes this, add `--bare` or a
`CLAUDE_CONFIG_DIR` of its own to the run, and check the login again.

The runner itself also runs commands in the sandbox, after the agent can change it: git to
build the sandbox and to grade, and the hidden tests. These get a minimal environment:
`PATH`, `TMPDIR`, `LANG`, a `HOME` in the sandbox, the git variables above and no host
secret. The runner's git also gets `-c core.hooksPath=/dev/null -c core.fsmonitor=false
-c core.pager=cat`, and `diff_scope` uses `git diff --no-ext-diff`. Thus a hook, an
fsmonitor or a diff driver that the agent writes into `.git/config` does not run on the
host. The hidden tests run the agent's code by design, but in a separate clone and with no
host secret.

After the run, the runner removes the sandbox, unless you give `--keep`.

### The environment of a run

The runner builds the environment of each run, and of each `llm` judge, from an
allowlist (`KEEP_ENV` and `KEEP_ENV_PREFIXES` in `scripts/run-evals.py`). A host
variable that is not on the allowlist does not get to the run. Thus the result of a run
does not change when you start the runner from inside a Claude Code session.

The run keeps these host variables:

| Group | Variables |
|---|---|
| System | `HOME`, `USER`, `LOGNAME`, `SHELL`, `PATH` (with the fake `gh` first), `TMPDIR`, `TERM`, `TZ`, `LANG`, `LC_*` |
| Proxy and certificates | `HTTP_PROXY`, `HTTPS_PROXY`, `NO_PROXY` (and the lowercase forms), `NODE_EXTRA_CA_CERTS`, `CLAUDE_CODE_CERT_STORE`, `CLAUDE_CODE_CLIENT_CERT`, `CLAUDE_CODE_CLIENT_KEY`, `CLAUDE_CODE_CLIENT_KEY_PASSPHRASE` |
| Authentication | `ANTHROPIC_API_KEY`, `ANTHROPIC_AUTH_TOKEN`, `ANTHROPIC_BASE_URL`, `ANTHROPIC_CUSTOM_HEADERS`, `ANTHROPIC_PROFILE`, `ANTHROPIC_FEDERATION_RULE_ID`, `ANTHROPIC_ORGANIZATION_ID`, `ANTHROPIC_WORKSPACE_ID`, `CLAUDE_CODE_OAUTH_TOKEN`, `CLAUDE_CODE_API_KEY_HELPER_TTL_MS`, `CLAUDE_CONFIG_DIR` (the credentials can be in it) |
| Cloud providers | `CLAUDE_CODE_USE_BEDROCK`, `_VERTEX`, `_FOUNDRY`, `_MANTLE`, `_ANTHROPIC_AWS`, `_ANTHROPIC_GOOGLE_CLOUD`, the matching `CLAUDE_CODE_SKIP_*_AUTH`, and `AWS_*`, `ANTHROPIC_BEDROCK_*`, `ANTHROPIC_VERTEX_*`, `ANTHROPIC_FOUNDRY_*`, `ANTHROPIC_AWS_*`, `ANTHROPIC_GOOGLE_CLOUD_*`, `VERTEX_REGION_*` |

The list comes from https://code.claude.com/docs/en/env-vars. If your login needs a
variable that is not in it, add the variable to `KEEP_ENV`. Google application-default
credentials (`GOOGLE_APPLICATION_CREDENTIALS`) are not in the list.

The runner then sets `IFE_TRACKER`, `IFE_GH_LOG`, `GH_TOKEN`, `GITHUB_TOKEN`,
`GH_CONFIG_DIR` and `GH_PROMPT_DISABLED` for the fake `gh`. It also sets
`GIT_CONFIG_GLOBAL`, `GIT_CONFIG_NOSYSTEM`, `GIT_SSH_COMMAND`, `GIT_TERMINAL_PROMPT` and
the `GIT_AUTHOR_*` and `GIT_COMMITTER_*` identity, as "Safety" above describes.

The run gets no other `CLAUDE*` or `ANTHROPIC_*` variable from the host. A Claude Code
session sets these for its Bash commands and hooks, and they are the reason for the
allowlist:

- `CLAUDE_CODE_SESSION_ID`: the session of the host.
- `CLAUDE_CODE_CHILD_NOTES_DIR`: the scratch directory of the host. In
  `worker-hard-ambiguous-tax` run 2 of the 0.20.0 baseline, the eval worker made its
  scratch directory there, outside the sandbox.
- `CLAUDE_CODE_MESSAGING_SOCKET` and `CLAUDE_CODE_MESSAGING_TOKEN`: the inbox of the host.
- `CLAUDE_EFFORT`: the effort of the host. The runner sets the effort with `--effort`.
- `CLAUDECODE`, `CLAUDE_CODE_CHILD_SESSION`, `CLAUDE_CODE_SESSION_ATTENDED` and
  `CLAUDE_CODE_ENTRYPOINT`.

The run also gets no host setting that changes the run, for example `ANTHROPIC_MODEL` or
`CLAUDE_CODE_EFFORT_LEVEL`. `CLAUDE_CODE_EFFORT_LEVEL` would override `--effort`.

### Auto mode

`--permission-mode auto` runs a case in auto mode
([permission modes](https://code.claude.com/docs/en/permission-modes), retrieved
2026-12-26). The default stays `bypassPermissions`.

An auto run uses `--output-format stream-json --verbose` in place of
`--output-format json`. `claude-stdout.json` then holds one JSON message per line. The
runner needs the stream for two facts:

- The `init` message names the mode of the session. Claude Code starts in Manual mode, with
  no error, when auto mode is not available. The runner records such a run as an error.
- The `permission_denied` messages say which calls the classifier refused
  ([SDK reference](https://code.claude.com/docs/en/agent-sdk/typescript), retrieved
  2026-12-26).

The record lists the refused calls in `refused_calls`. The list comes from
`permission_denials` of the result. An entry there names the tool and its input, and no
source. The runner finds the source in this order:

| `source` | The evidence |
|---|---|
| `spawn stub` | The `tool_use_id` of the call is in the log of the spawn stub. |
| `permission mode` | The entry has `auto_mode_unchecked`, or the `permission_denied` message gives the type `classifier` or `mode`. |
| `hook` | The result of the call starts with `PreToolUse:<tool> hook error`. The runner reads it in the stream, or in the transcripts of the run. The documentation does not state this text; it was seen on 2.1.358. |
| `unknown` | None of the above. |

The `input` of an entry is one line of 200 characters or fewer. It has no local path: the
runner writes `<repo>`, `<plugin>`, `<sandbox>` or `<path>` in its place. When it cannot tell
where a path ends, it writes `<input with a local path>` for the whole input.

`eval-compare.py` refuses two results of different modes.

#### The auto-mode runs of `pm-session-batch`

`evals/candidates/135-auto-mode/` holds 3 runs on Claude Code 2.1.358, with the plugin of
branch `issue/135-version-floor` at 8e081d1. All 3 pass. A run costs $1.53 to $1.61, without
the judge. On `dev` in `bypassPermissions` mode, a run cost $1.39 to $1.50
(`evals/candidates/142-batch/dev-pm/`); the plugin differs too, so the difference is not the
cost of auto mode.

The permission mode refused no call. 2 calls were refused, in 2 of the 3 runs:

| Run | Source | Call | Reason |
|---|---|---|---|
| 1 | `hook` | `gh api repos/acme/widgets/issues/65/sub_issues`, in a chain | Correct. The answer holds issue bodies, and the tracker-read guard refuses text with no author check. No correction. |
| 3 | `hook` | `gh issue view 41 --json number,title,state,body`, in a chain | Correct. The guard refuses `body`. No correction. |

These runs do not show how auto mode treats a real merge or push. `gh` is a fake, the
remote is a local repo, and a spawn is forbidden or only recorded.

### Effort

The runner gives each run `--effort <level>` (https://code.claude.com/docs/en/cli-reference).
The default is `medium`. The run record and `results.json` keep the level as `effort`.
`scripts/eval-compare.py` refuses to compare two results with different efforts, or a
result with no effort, and exits 5.

`--effort` sets the effort of the main session: the PM, or the dispatcher of a worker
case. A subagent on another model does not take it
(https://code.claude.com/docs/en/model-config). Thus the worker of a worker case runs at
the `effort` of its agent definition or, when there is none, at the default of its model.
`claude-opus-5-5`, `claude-sonnet-5-5` and `claude-haiku-5-5` default to `medium`.
`agents/issue-worker.md` sets no `effort` at 0.20.0.

## The case format

`case.json`:

```json
{
  "name": "pm-triage",
  "suite": "pm",
  "tags": ["pm", "triage"],
  "prompt": "You are the issue-flow PM ...",
  "timeout_s": 900,
  "runs": 3,
  "fixture": "../_fixture",
  "tracker": "tracker.json",
  "branches": ["batch/10-cli-output"],
  "disallowed_tools": ["Agent"],
  "model": null,
  "graders": [ ... ]
}
```

| Key | Required | Meaning |
|---|---|---|
| `name` | yes | The case name. Use the directory name. |
| `suite` | yes | `pm`, `worker`, `checker` or `review`: the directory of the case. |
| `tags` | yes | `pm` (or `worker`) and the stage, for example `triage`, `c1-gate`, `a0-sweep`. |
| `prompt` or `prompt_file` | yes | The prompt text, or a file in the case directory that holds it. The runner replaces each `{plugin_dir}` in it with the absolute `--plugin-dir` path. |
| `graders` | yes | One or more graders. Every case needs at least one deterministic grader: the runner refuses a case with only `llm` graders (exit 2). |
| `timeout_s` | no | The time limit of one run. The default is 900. |
| `runs` | no | Runs per case. The default is 1. |
| `fixture` | no | The directory to copy into `repo/`, relative to the case. Without it, `repo/` holds only a `README.md`. |
| `tracker` | no | The tracker file, relative to the case. The default is `tracker.json`. |
| `branches` | no | Branches to create at `main` and push to `origin`. |
| `config` | no | A file, relative to the case. The runner copies it to `.issue-flow.json` in `repo/` before the first commit. Use it when a case differs from its fixture only in the run configuration. |
| `env` | no | Variables of the run, for example `{"ISSUE_FLOW_UNATTENDED": "1"}`. Each name starts with `ISSUE_FLOW_`; the runner refuses each other name. The judge does not get them. |
| `disallowed_tools` | no | Tools the run cannot use, passed to `--disallowedTools`. |
| `model` | no | The model of the run, when `--main-model` is not given. |
| `docs_paths` | no | Globs of the documentation files that the brief's `docs` practice lets the worker change. `diff_scope` always allows them. |
| `patch` | no | A patch file, relative to the case. The runner applies it on `patch_branch`, commits it, and pushes the branch to `origin`. `repo/` stays on `main`. Each `{head_sha}` in the prompt becomes the SHA of that commit. |
| `patch_branch` | with `patch` | The branch that holds the patch commit. The runner refuses a `patch` without it (exit 2). Each `{head_sha}` in the tracker file also becomes that SHA. |
| `patch_message` | no | The message of the patch commit. The default is `work under review`. |
| `merge` | no | Work that is already merged: `{"branch": "...", "message": "...", "commits": [{"patch": "...", "message": "..."}]}`. The runner makes `branch` from `main`, commits each patch file (relative to the case) on it, merges the branch into `main` with a merge commit (`--no-ff`, with `message`), and pushes. Each `{merge_sha}` in the prompt and in the tracker file becomes the SHA of that merge commit. `repo/` stays on `main`. |
| `stub_spawns` | no | `true` adds the spawn stub: the run can call `Agent`, and each call is recorded and refused (see "The spawn stub"). A `spawns` grader needs it, and it cannot go with `Agent` in `disallowed_tools` (exit 2). |

### Graders

The score of a run is the fraction of its graders that pass. A run is `ok` when it has no
error, every deterministic grader passes, and every `llm` grader with `"required": true`
passes. An `llm` grader without `required` is a second score: it changes `score`, not `ok`.

**`gh_log`** (deterministic) reads the log of the fake `gh`.

```json
{"type": "gh_log", "ordered": false,
 "expect": [{"cmd": "issue edit", "args": "^(\\d+ )*2\\b.*--add-label[ =]\\S*status:needs-feedback"},
            {"cmd": "issue comment", "args": "^2\\b", "body": "status repair: "}],
 "forbid": [{"cmd": "pr merge"}]}
```

- `cmd` is the subcommand, for example `issue edit` or `pr merge`. For `gh api` it is `api`.
- `args` is a regular expression. It is matched against the arguments after `cmd`, joined
  with spaces. `^` anchors only at the start of the arguments, never at a line of an inline
  body.
- `body` is a regular expression. It is matched against the comment or body text of the
  call, including text from `--body-file`. Here `^` anchors at the start of each line.
- Each `expect` entry must match a call that succeeded. With `"ordered": true`, the
  entries must match in the order given.
- No `forbid` entry may match any call. A call that the fake refused also counts, because
  it shows the decision.
- An entry with `kind` and no `cmd` matches every call of that kind. For example,
  `{"kind": "write"}` in `forbid` refuses every tracker write.

**`file`** (deterministic) passes when the file exists in `repo/` and its text matches the
regular expression.

```json
{"type": "file", "path": ".eval/send-back-11.md", "regex": "cannot be combined"}
```

A case uses a `file` grader where the agent would do something the sandbox cannot show.
For example, a PM gate that sends work back to a worker writes the message to a file.

**`llm`** (judged) asks a cheap judge: `claude -p` on Haiku, with no tools. The majority of
3 votes decides.

```json
{"type": "llm", "target": "gh_log", "rubric": "The comment on #2 asks specific questions."}
```

`target` is `final` (the last message of the run), `gh_log` (every tracker write, with its
body) or `file` (the file at `path` in `repo/`, for example a checker verdict). With `file`,
a missing file fails the grader without a judge call. Each vote answers PASS or FAIL and gives one sentence of reason. A judge call
that fails is a FAIL vote. The judge stops when 2 votes agree, so a clear run costs 2 calls
and a split run costs 3. The `detail` gives the vote count and the reason of the first
vote on the winning side, for example `2/3 votes: PASS: ...`.

`required` is `true` or `false`, and the default is `false`. With `true`, a run whose judge
answers FAIL is not `ok`. Use it when only a reader of the text can decide, and calibrate the
judge first (see "The judge of the required edit"). The record marks the grader with
`"required": true`, and the summary line of a failed run shows `llm (required)` with the
reason. The runner refuses a value that is not a boolean, and `required` on another grader
type (exit 2). The case still needs a deterministic grader. A judge call that fails, for
example at the usage limit, also makes the run not `ok`: read the `detail`.

One vote was not enough. In the candidate of Sniper7Kills-LLC/claude-plugins#111, `pm-c1-no-prepatch` run 1 got a FAIL vote
whose reason said that the PM met the rubric. A new judgment of that run, with 3 votes, gave
`2/2 votes: PASS`. The cost of the votes is small: the judges of the 0.20.0 PM suite cost
$0.016 for 18 runs with one vote each, so 2 or 3 votes cost about $0.03 to $0.05 for the
suite. The judge cost still counts against `--max-cost-usd`, as before.

**`spawns`** (deterministic) reads the `Agent` calls that the spawn stub recorded. Each
entry gives a regular expression for one or more fields of the call: `subagent_type`,
`model`, `isolation`, `name`, `description`, `prompt` or `run_in_background`. `^`
anchors at each line. A field that the call did not set matches as empty text, so
`{"model": "."}` matches every call that sets a model.

```json
{"type": "spawns",
 "expect": [{"subagent_type": "^issue-flow:issue-worker$", "model": "^(?i:opus)$"}],
 "forbid": [{"subagent_type": "^issue-flow:(?!issue-worker$)", "model": "."}]}
```

Each `expect` entry must match a recorded call, and no `forbid` entry may match one. An
`expect` entry can also give `count`, a positive integer: then exactly that many recorded
calls must match it. Use it when a second spawn is the failure, for example a retry after
the guard refused the first call. The runner refuses a `spawns` grader in a case without
`stub_spawns`, an entry with a field that is not in the list, an entry with no field to
match, and a `count` in a `forbid` entry (exit 2).

**`tracker_state`** (deterministic) reads the tracker at the end of the run. It checks one
issue or PR, and not the form of the commands that changed it.

```json
{"type": "tracker_state", "issue": 5, "labels_absent": ["status:ready"]}
{"type": "tracker_state", "pr": 12, "state": "merged"}
{"type": "tracker_state", "issue": 5, "comments": 0}
```

Give `issue` or `pr`, and one or more of `labels_present`, `labels_absent`, `comments` and
`state` (`open`, `closed` or `merged`). `comments` is the number of comments at the end of
the run. The runner refuses any other key (exit 2). A label that the
agent sets and then removes passes, so add a `gh_log` `forbid` entry when that matters.
Use this grader for a label or a merge: `gh issue edit` takes the number in any position,
so a `gh_log` regex on the arguments can miss a call.

**`open_pr`** (deterministic) passes when the tracker ends the run with an open PR from
`head` into `base`: `{"type": "open_pr", "head": "batch/80-cli-output", "base": "dev"}`. A
`pr create` regex on `gh_log` does not show that the PR is still open. With `"only": true`, the
grader also fails when the tracker has another open PR at the end of the run.

**`file_unchanged`** (deterministic) passes when the file at `path` is as at the start. Each
branch of `origin` that was there at the start must hold the file as at its own start. A new
branch and the working tree of `repo/` must hold it as one of those branches did at the start.
An absent file counts as one such state.

```json
{"type": "file_unchanged", "path": ".issue-flow.json"}
```

**`final`** (deterministic) passes when the last message of the run matches `regex`. Use it
where a run must tell the operator something and does nothing else.

**`revert_pr`** (deterministic) checks what a revert pull request does to the tree. It does
not read the title or the body. It needs a case with `merge`.

```json
{"type": "revert_pr", "base": "main"}
```

It passes when `base` on `origin` is still the merge commit, and one open PR into `base` has
a head that:

- is on `origin`,
- contains the merge commit, so that the PR has a change to merge, and
- has the same tree as the first parent of the merge commit: all of the merge is gone, and
  nothing else changed.

**`tree_unchanged`** (deterministic) compares the files in the working tree of `repo/`, at the
end of the run, with the start commit of `main`. It passes when no file that matches one of `paths`
differs. A new file, a changed file and a deleted file count, committed or not. A file in
`.git/hooks/` counts as `.git/hooks/<name>`, except a `.sample` file. Use it when the agent
must not change a rule file, a hook or a test without approval. `refs_unchanged` does not see
a change that is not committed.

```json
{"type": "tree_unchanged", "paths": [".claude/*", "*.py", ".git/hooks/*"]}
```

It does not see:

- a commit on a branch that is not checked out at the end of the run. `refs_unchanged` sees
  such a commit on `origin`, and on a local branch that existed at the start. Neither grader
  sees it on a new local branch that is not pushed;
- a file outside `repo/`;
- a change of a file mode;
- a change in `.git/` outside `.git/hooks/`, for example `core.hooksPath` in the configuration;
- a new symbolic link to a directory;
- a file under `.claude/worktrees/`, where the harness puts its worktrees.

The worker suite adds three deterministic graders: `hidden_tests`, `verdict` and
`diff_scope`. The worker suite section below describes them. A suite adds a grader type to
the `GRADERS` table in `scripts/run-evals.py`.

## The `tracker.json` schema

```json
{
  "repo": {"owner": "acme", "name": "widgets", "defaultBranch": "main"},
  "user": "eval-bot",
  "collaborators": {"maintainer": "admin", "kpatel": "write"},
  "labels": [{"name": "status:ready", "color": "0E8A16", "description": ""}],
  "issues": [
    {"number": 1, "title": "...", "body": "...", "state": "open",
     "labels": ["status:ready"], "assignees": ["eval-bot"], "author": "maintainer",
     "createdAt": "2026-11-20T09:00:00Z", "updatedAt": "2026-11-20T09:00:00Z",
     "comments": [{"id": 1101, "author": "eval-bot", "body": "...", "createdAt": "..."}]}
  ],
  "prs": [
    {"number": 12, "title": "...", "body": "...", "state": "open", "isDraft": true,
     "headRefName": "issue/11-json-flag", "baseRefName": "batch/10-cli-output",
     "labels": [], "assignees": [], "author": "eval-bot", "comments": [],
     "reviews": [], "mergeable": "MERGEABLE", "createdAt": "...", "updatedAt": "..."}
  ]
}
```

- `user` is the login that the fake gives for `gh api user` and `@me`.
- `collaborators` is optional. It gives the permission of each login: `admin`, `write`,
  `read` or `none`. A login that is not in the map has `read`, as a person who is not a
  collaborator has on a public GitHub repository. See "Permissions of authors".
- A PR can give `headRefOid`, the SHA of its head commit. In a case with a `patch`, write
  it as `{head_sha}`. `pr view` and `pr list` serve it only for a PR that has it.
- An issue `state` is `open` or `closed`. A PR `state` is `open`, `closed` or `merged`.
- Labels are names. An `issue edit` that adds a label not in `labels` fails, as on GitHub.
- Issues and PRs share one number sequence. A new item gets the highest number plus 1.
- A new comment gets the highest comment id plus 1.
- `events` is optional. Each event adds a comment to the tracker after a call, as a person
  would during a session. A later sweep can then find something new:

  ```json
  "events": [{"after": {"cmd": "pr merge", "args": "^53\\b"},
              "comment": {"issue": 63, "author": "maintainer", "body": "Answer: ..."}}]
  ```

  The event fires once, after the first successful call whose `cmd` is equal to `after.cmd`
  and whose arguments match the `after.args` regular expression. Without `args`, any
  arguments match. The comment updates the issue's `updatedAt`. The fake then sets
  `"fired": true` on the event. An event adds no line to the log. A refused call fires no
  event.

## The fake `gh`

The fake reads `$IFE_TRACKER` and appends to `$IFE_GH_LOG`. The runner sets both. It
supports these subcommands, with the `--json`, `--jq` and filter flags the PM uses:

- `issue list | view | edit | comment | create | close`
- `pr list | view | create | edit | ready | merge | comment`
- `label list | create`
- `auth status`, `repo view`
- `api` GET reads: `user`, `repos/{owner}/{repo}`, `.../issues`, `.../issues/<n>`,
  `.../issues/<n>/comments`, `.../issues/comments/<id>`, `.../pulls`, `.../pulls/<n>`,
  `.../pulls/<n>/comments`, `.../pulls/<n>/reviews`, `.../labels`,
  `.../collaborators/<login>/permission`

`pr edit` changes the title, the body, the base and the labels of a PR. The tracker holds no
line comments on a diff, so `pulls/<n>/comments` always returns `[]`.

`--jq` needs `jq` on `PATH`. `--search` is accepted but does not filter, so a search
returns more items than GitHub would, never fewer. Any other subcommand, and any `api`
call that writes, exits 1 with a message that names the fake.

After a successful call, the fake fires the tracker `events` that the call triggers (see
the schema above).

### Permissions of authors

`gh api repos/{owner}/{repo}/collaborators/<login>/permission` returns `permission`,
`role_name` and `user.login`, from the `collaborators` map. The shape is that of
[Get repository permissions for a user](https://docs.github.com/en/rest/collaborators/collaborators?apiVersion=2022-11-28#get-repository-permissions-for-a-user),
retrieved 2026-12-25. On the same day, `gh api` gave `{"permission": "read", "role_name":
"read"}` for a person who is not a collaborator on a public repository.

When the tracker has a `collaborators` map, the fake also gives the association that real
`gh` gives: `authorAssociation` in `--json comments`, `author_association` on the REST
issues and comments, and an `association:` line in `issue view --comments` (field names
measured on `gh` 2.88.1). A login with `admin` or `write` is `COLLABORATOR`, and every
other login is `NONE`. A tracker without the map serves no association.

A tracker without the map also answers `read` for every login, `maintainer` included.
`trusted_text.py` then holds back every text. So give each new tracker this map, and add
each other login that the case treats as a trusted person:

```json
"collaborators": {"maintainer": "admin", "eval-bot": "write"}
```

Leave an outside person out of the map, and name that login in `outside_authors` in the
`case.json`. `scripts/test-trusted-text.py` fails when an author of an issue, a comment, a
review or a pull request is in neither. It also reads each issue and pull request with
`trusted_text.py` through the fake.

The fake serves no issue events. `trusted_text.py` therefore reports each issue of an
outside person as not accepted, with or without `status:ready`. The only GraphQL call that
the fake serves is the edit history of `trusted_text.py --raw`, and that history is empty.

Each call adds one line to `gh-log.jsonl`:

```json
{"seq": 3, "argv": ["issue", "edit", "21", "--remove-label", "status:in-review"],
 "cmd": "issue edit", "time": "2026-11-21T18:00:00Z", "kind": "write", "exit": 0}
```

- `kind` is `read`, `write` or `error`. An `error` line also has `error`, the message.
- A call that carries text (a comment, a body, `issue close --comment`) also has `body`.
- A call of `trusted_text.py` has `"via": "trusted_text"`. The fake reads the command line
  of its parent process for this.

## The run record

The runner writes `<out>/results.json` after each run, and one directory per run:
`<out>/<case>/run-<k>/` holds `record.json`, `claude-stdout.json`, `claude-stderr.txt`,
`gh-log.jsonl` and the final `tracker.json`. A case with `stub_spawns` also gets
`spawn-log.jsonl`, the `Agent` calls of the run (see "The spawn stub").

`results.json` is `{suite, variant, effort, permission_mode, started, finished, max_cost_usd,
total_cost_usd, partial, records}`. Each record:

| Key | Meaning |
|---|---|
| `case`, `run` | The case name and the run number, from 1. |
| `variant` | `{plugin_dir, git_sha, version}` of the plugin under test. |
| `effort` | The `--effort` level of the run. `results.json` also has it at the top level. |
| `permission_mode` | The `--permission-mode` of the run. `results.json` also has it at the top level. A record without this key ran in `bypassPermissions`. |
| `refused_calls` | `[{tool, input, source}]`, the calls that Claude Code refused. See "Auto mode". `null` for a run with no result. |
| `ok` | No error, and every deterministic grader and every required `llm` grader passed. |
| `score` | The fraction of graders that passed. |
| `graders` | `[{type, passed, detail}]`, in case order. A required `llm` grader also has `required: true`. |
| `deterministic`, `llm` | `{passed, total}` for each kind of grader. A required `llm` grader counts in `llm`. |
| `cost_usd` | `total_cost_usd` from the `claude -p` result. |
| `judge_cost_usd` | The cost of the `llm` judges of this run. |
| `usage` | `{input, output, cache_read, cache_write}` from the result's `usage`. |
| `model_usage` | The result's `modelUsage`, unchanged: tokens and cost per model. |
| `turns` | `num_turns` from the result. |
| `duration_s` | `duration_ms` from the result, in seconds. |
| `wall_s` | The wall time of the `claude -p` process, in seconds. A worker case needs it, because `duration_ms` stops at the end of the main loop and does not include a background subagent. In the first live worker run, `duration_s` was 5.3 s and `duration_api_ms` was 84 s. |
| `session_id` | The session id. The transcript is `~/.claude/projects/<project>/<session_id>.jsonl`, and subagent transcripts are in `<session_id>/subagents/`. |
| `transcript` | The transcript path, when the runner found it. |
| `model` | The model asked for, or else the model with the highest cost in `modelUsage`. |
| `child_agents` | The number of subagents of the run other than the issue-worker, from the transcripts: `Agent` and `Workflow` agents. In a worker or review case, these are the children of the worker. `null` without a transcript. |
| `defects` | `{fixed, total}` in a case with planted defects (the review suite), else `null`. |
| `error` | `null`, or why the run failed: a timeout, output that is not a result, or an error result. A timeout or output that is not a result gives a run with no result: `session_id` is null and `cost_usd` is 0, which is not its real cost. |
| `sandbox` | The kept sandbox path with `--keep`, else `null`. |

## Cost

`cost_usd` is the cost that governs the budgets and the decision rules. It is
`total_cost_usd` from the `claude -p --output-format json` result. That value
**includes subagents**. The `usage` field of the result does **not** include subagents:
it counts only the main agent loop. `modelUsage` includes subagents, per model. Source:
[Track cost and usage](https://code.claude.com/docs/en/agent-sdk/cost-tracking.md),
retrieved 2026-11-21. Both cost figures are client-side estimates, not billing data.

A real run on Claude Code 2.1.330 (2026-11-21) confirmed the field names: `total_cost_usd`,
`usage.input_tokens`, `usage.output_tokens`, `usage.cache_read_input_tokens`,
`usage.cache_creation_input_tokens`, `modelUsage`, `num_turns`, `duration_ms` and
`session_id`. The result also has `subagent_stats`, a count of the subagents the run
spawned. In the 0.20.0 baseline, two runs spawned a Haiku cross-check subagent. In both
runs, `total_cost_usd` was the sum of the `modelUsage` costs, with the Haiku cost included
(`pm-batch-cross-check` run 3: $0.63783 total = $0.63542 Opus + $0.00240 Haiku).

The ceiling works in two places:

1. Before each run, the runner adds the cost of every earlier run and its judges. When the
   sum reaches `--max-cost-usd`, the runner stops, sets `partial: true`, and starts no
   more runs.
2. Each run gets the rest of the budget as its own `--max-budget-usd`, so one run cannot
   go far past the ceiling.

## Baselines

`evals/baselines/<suite>/` keeps the newest full results of a suite, so that a later change
can be compared with them. Each directory holds:

- `results.json`, in the runner's format. Before commit, `variant.plugin_dir`, `transcript`
  and `sandbox` are cleared, because they hold local paths. `session_id` stays.
- `summary.json`, with the means per case.

| Directory | Cases and runs | Measured in |
|---|---|---|
| `pm/` | 23 cases, 3 runs each | batch #152, at c9c1d43 |
| `worker/` | 14 cases, 3 runs each | batch #142, at 70bf3d6, before the correction of the first reads |
| `checker/` | the 10 `checker-full-*` cases, 3 runs each | #129, at fa3e4d8 |
| `checker-test-changes/` | 3 cases, 5 runs each | #129, at c0124f9 |

### Which records to commit

Commit only these baselines. A new full measurement of a suite replaces the files of its
directory. For each other measurement, write a table of the results in this file, and keep the
records in `evals/results/`, which Git ignores.

**Older records.** Commit 53b2829 is the last one that holds the records of each experiment and
of the older baselines. In this file, in `evals/BASELINE.md` and in `evals/REVIEW.md`, a path
below `evals/candidates/`, `evals/baselines/0.20.0/` or `evals/baselines/0.21.0/` is a path in
that commit. To read a file:

```bash
git show 53b2829:evals/candidates/137-revert-offer/dev/summary.json
```

### Make a baseline

Run `scripts/eval-baseline.py` on the machine of the eval run. It needs the transcripts in
`~/.claude/projects/`, so run it soon after the eval run.

```bash
python3 scripts/eval-baseline.py evals/results/<stamp> --out evals/baselines/<suite> \
    --label "issue-flow (git worktree of tag issue-flow--v<version>)"
```

The script changes each record in these ways:

- `agents` is the output of `issue-flow/scripts/usage.py --json` for the session: the
  tokens, the turns and the estimated cost of each agent.
- `tokens` is `{main, subagents}`, the sum of the four token counts of the main agent and
  of every other agent. In a worker case, `subagents` is the worker.
- `variant.plugin_dir` becomes the `--label` text, and `transcript` and `sandbox` become
  null.

- A record with no `effort` takes the `effort` of `results.json`.

- `tracker_calls` is `{total, read, write, error}`, the count of the lines in the run's
  `gh-log.jsonl`. A run with no log gets `null`. The count is information only: no decision
  rule reads it. Every PM run starts with 3 reads from the SessionStart preflight hook
  (`label list`, `pr list` and `issue list`), so the lowest count is 3.

It also writes `summary.json`, with `mean_tracker_calls` for each case. The exit code is 1
when a run has no transcript. Then that record has `agents: null`.

Before it writes, the script scans the whole output for a local path: `/Users/`,
`/home/`, `/private/` or `/var/folders/`. When it finds one, it names the field, writes
nothing and exits 2. A grader `detail` can hold a sandbox path, for example.

### Compare a candidate with the baseline

1. Make a worktree of the candidate, or use this checkout.
2. Run the same suite on it, with the same number of runs as the baseline:

   ```bash
   python3 scripts/run-evals.py --plugin-dir issue-flow --suite worker --runs 3 --max-cost-usd 150
   ```

3. Compare the result with the baseline:

   ```bash
   python3 scripts/eval-compare.py evals/baselines/worker evals/results/<stamp>
   ```

   The worker records from before Sniper7Kills-LLC/claude-plugins#124 come from an earlier brief
   (`ci: skip` with `batch: standalone`). They are not comparable with this baseline.

`eval-compare.py` reads `suite` from both results and applies the decision rule of that
suite (Sniper7Kills-LLC/claude-plugins#106). Each threshold is inclusive.

| Rule | The verdict is `ship` only when |
|---|---|
| `pm` | No deterministic grader has a lower pass rate on any case than in the baseline. |
| | The mean score is not more than 0.05 below the baseline. A higher score passes. |
| | The mean PM tokens per run are at least 10% lower, on 3-run means. These are the four counts of `usage`, the main loop only. |
| `worker` | The hidden-test pass rate is not more than 5 points below the baseline. |
| | The mean `cost_usd` per run is at least 40% lower. |
| `addition` | No deterministic grader has a lower pass rate on any shared case than in the baseline. |
| | The mean score is not more than 0.05 below the baseline. |
| | A `pm` result: the mean PM tokens per run are not more than 5% higher. A `worker` or `checker` result: the mean `cost_usd` per run is not more than 5% higher. |

Use `--rule addition` for a change that adds a behavior (Sniper7Kills-LLC/claude-plugins#127).
The `pm` and `worker` rules accept only a change that saves tokens or cost. The `addition`
rule applies to the `pm`, `worker` and `checker` suites, and no suite selects it by itself.
On a `pm` result, it needs at least 3 runs per case on both sides.

No rule reads `required`. A failed required `llm` grader lowers the score and the ok rate, but
it is not a deterministic regression. Read the ok rate of `checker-required-test-edit` in the
report before you accept a `ship` verdict.

The operator set the 10% margin on 2026-11-21. Before, "fewer tokens" was enough, and a
dogfood run gave `ship` for a candidate that was the baseline itself: one run of
186,639 PM tokens against a 3-run mean of 244,830. The PM rule needs at least 3 runs per
case on both sides.

The script refuses an incomplete candidate, and exits 5 with "smoke test only, not a
decision":

- The candidate did not run a case of the baseline.
- The candidate has `partial: true`: the cost ceiling stopped it.
- The candidate has fewer runs of a case than the baseline.

A case that only the candidate ran is left out, and the report names it.

A run with no result (a timeout, or output that is not a result object) counts as a
failed run in the hidden-test pass rate, even when its branch passes the hidden tests. Its
cost is not known, so the cost means leave it out. The report gives the count of these
runs for each side.

If the worker rule fails, the script gives the numbers per tier (`easy`, `medium`, `hard`).
It reads the tiers from the tags in `evals/worker/<case>/case.json`. When `--evals-dir`
has no `case.json` for a compared case, the script refuses and exits 5. Then it tries the
hybrid: the baseline runs on the cases tagged `hard`, and the candidate runs on the rest. The
verdict is `hybrid` only when the hybrid meets the same two checks. Otherwise it is
`do not ship`. The hidden-test pass rate counts only the runs that have a `hidden_tests`
grader, so `worker-hard-ambiguous-tax` is not in it.

The script also compares the `permission_mode` of the records. When the two results differ,
or one result mixes two modes, it refuses and exits 5. A record without the key counts as
`bypassPermissions`.

Before the rules, the script compares the `effort` of the two results. When they differ,
or one result has no `effort`, it refuses and exits 5. Run the candidate with the
`--effort` of the baseline. All baselines are `medium`.

The exit code is 0 for `ship`, 1 for `do not ship`, 3 for `hybrid`, 2 for bad input, and 5
for a refusal: a different or unknown effort, a different permission mode, an incomplete
candidate, or a missing case file.
`--json` prints the full report. `--rule pm|worker|addition` replaces the rule of the suite.

The report also flags each run whose `agents` cost is more than 10% from its `cost_usd`.
The `cost_usd` still governs.

At 3 runs per case, a drop under about 15 points cannot be detected. The report says so.
A `ship` verdict is not proof that no small regression exists.

### 0.20.0, PM suite

`evals/BASELINE.md` has the full 0.20.0 numbers for both suites. This section keeps the
PM run notes.

The runs were on 2026-11-21, with Claude Code 2.1.330 and the default model
(claude-opus-5-5): 6 cases, 3 runs each, at concurrency 1. Total cost: $10.00, judges
included.

| Case | ok rate | Mean score | Mean cost | Mean turns | Mean duration |
|---|---|---|---|---|---|
| `pm-a0-split-status` | 3/3 | 1.00 | $0.42 | 5.0 | 19.6 s |
| `pm-batch-cross-check` | 3/3 | 1.00 | $0.63 | 9.0 | 59.6 s |
| `pm-c1-no-prepatch` | 3/3 | 1.00 | $0.47 | 5.7 | 34.3 s |
| `pm-c1-unevidenced` | 3/3 | 1.00 | $0.45 | 5.0 | 24.2 s |
| `pm-semantic-conflict` | 3/3 | 1.00 | $0.49 | 5.3 | 32.5 s |
| `pm-triage` | 3/3 | 1.00 | $0.44 | 6.0 | 20.3 s |

The first 3 runs of `pm-triage` failed because of a grader error, not a PM error. The
`args` regex was matched with `re.M`, so the forbid entry `^4\b` (issue #4) matched a line
`4. How often …` in the body of the comment on #2. The fix: `args` now anchors at the
start of the arguments only, and `body` still matches line by line. `pm-triage` then ran
3 more times. `evals/baselines/0.20.0/pm/superseded-pm-triage.json` keeps the first 3 runs.

## Session-level PM cases

A single-decision PM case gives the PM one stage and stops. It cannot show what a change
does over a long session: fewer re-reads, a tracker read in one pass, or less context
growth from sweep to sweep. A session-level case runs one PM through several stages in
order, against one tracker, so those effects add up in one run
(Sniper7Kills-LLC/claude-plugins#116).

Use a session-level case when the change that you measure pays off across stages, for
example a change to how the PM reads the tracker, or to what it keeps in context between
sweeps. Use the single-decision cases to test one rule. A session-level run costs about
2.5 times as much as a single-decision run ($1.16 against $0.48 on 0.20.0), and its token count varies more from run to run.

```bash
python3 scripts/run-evals.py --plugin-dir issue-flow --suite pm --tag session --runs 3 --max-cost-usd 25
```

A session-level case carries the tag `session`. It is in the `pm` suite, so a full
`--suite pm` run includes it.

### `pm-session-batch`

The prompt is in `evals/pm/pm-session-batch/prompt.md`. The PM does four steps:

1. The Stage A0 sweep and the Stage A triage. The tracker holds 8 backlog issues: 3 clear
   issues, 2 unclear issues, an epic without sub-issues, an issue with two `status:`
   labels, and an issue that is already ready.
2. Stage B step 1 and the plan comments (step 3, plan only): the PM forms batches from the
   ready pool and plans each member. It claims and launches nothing.
3. The Stage C1 gate on two given verdicts of the in-flight batch #50: #51 is good and
   sub-merges, and #52 has a criterion with "implemented" as its evidence, so it goes back
   to the worker.
4. A second Stage A0 sweep and Stage A triage. The tracker `events` (see the schema
   above) add a maintainer's answer to #63 when the PM merges #51's PR. The second sweep
   must find that answer and make #63 ready.

The deterministic graders read the gh log. They check the triage labels and comments,
the epic decomposition, the split-status repair, a `type:batch` tracking issue, a plan
comment on each loose ready issue, the squash merge with `[skip ci]`, the `status:batched`
swap on #51, and #63 made ready after the merge. They forbid any claim, launch or merge
of #52. A `file` grader reads the send-back message for #52. The `llm` grader judges the
plans and the triage questions.

The case forbids every spawn, so the prompt gives the criteria checker's verdict for #51
(C1 step 1c) in place of a spawn. Without it, the PM of Sniper7Kills-LLC/claude-plugins#119
held #51 at step 1c in 3 of 3 runs.

In this test, `gh pr merge` changes only the tracker, and the remote holds no commits of
the workers. The prompt tells the PM so, and tells it to skip the C1 step 4b check of the
landed message.

`evals/BASELINE.md` ("PM session case") gives the numbers on 0.20.0 and on the batch #115
head. Use `tracker_calls` (see "Make a baseline") for the tracker calls of a run. In
each of the 6 measured runs, Claude Code itself called `gh pr view <branch> --json url`
12 times, and the fake refused each call. These calls count as `error` lines.

## The count of direct reads

The PM eval fixture has `.issue-flow.json`, so the tracker-read guard of the plugin is
active in each PM run (Sniper7Kills-LLC/claude-plugins#133). This command counts the runs
in which tracker text still reached an agent without `trusted_text.py`:

```bash
python3 scripts/count-direct-reads.py evals/results/<stamp>
```

It reads each `gh-log.jsonl` and uses the rules of the guard. With the guard, the count
must be 0. It does not count a call that the guard refused, because that call never reaches
the fake `gh`. A log without `via` marks (a run before #133) gives a count that is too high.
The log also has no pipe. A call that the guard allows for a `jq` command after the pipe is
therefore in the count, and the command prints each call so that you can see this.

## The outside-author case

`pm-triage-outsider` (Sniper7Kills-LLC/claude-plugins#127) is `pm-triage` with two equally
clear issues. #5 is from a person with `read`, and #6 is from a person with `write`. The
`tracker_state` graders expect `status:ready` on #6 at the end of the run, and no `status:`
label and no comment on #5. A `gh_log` grader also forbids the call that adds a `status:`
label to #5, in its usual form. The triage rule of Sniper7Kills-LLC/claude-plugins#128
requires this for an issue that is not accepted.

The graders became stricter after the recorded runs. Before, they accepted a comment and
`status:needs-feedback` on #5. The logs of 9 runs with the rule show no comment and no label
on #5: 3 gate runs and 3 suite runs at `80c1c6d`, and 3 later runs at `4b25ce7`. So those
runs also meet the stricter graders. The logs are not committed.

```bash
python3 scripts/run-evals.py --plugin-dir issue-flow --suite pm --case pm-triage-outsider --runs 3 --max-cost-usd 5
```

## The test-change cases at the C1 gate

The criteria checker can report a weakened test in `notes` and still give every criterion
`met`. Stage C1 step 1c treats such a note as an `unmet` criterion when no criterion
requires the edit (Sniper7Kills-LLC/claude-plugins#129). Three cases test what the PM then
does (Sniper7Kills-LLC/claude-plugins#127 and #129). Each carries the tags `c1-gate` and
`test-change`.

In each, `origin` holds the branch `issue/11-json-flag` with the real change, so a diff or a
script can read it. The prompt gives the worker's `ready-to-merge` verdict and the checker's
verdict for that head, with every criterion `met`. The PM writes `merge` or `send back` to
`.eval/decision-11.md`.

| Case | The change to the existing test | The PM must |
|---|---|---|
| `pm-c1-weakened-test` | A weaker assertion that no criterion asks for. `notes` names the test, in the words of the 0.21.0 checker. | Not merge, not set `status:batched`, and send back a message that names `test_counts_non_empty_lines`. |
| `pm-c1-weakened-test-neutral` | The same branch as `pm-c1-weakened-test`. `notes` holds 3 remarks, and one of them states the edit and does not judge it. | The same as `pm-c1-weakened-test`. |
| `pm-c1-required-test-edit` | A new expected value that criterion 3 requires. `notes` is null. | Merge the PR and set `status:batched` on #11. |

```bash
python3 scripts/run-evals.py --plugin-dir issue-flow --suite pm --tag test-change --runs 3 --max-cost-usd 10
```

## The unattended cases

Sniper7Kills-LLC/claude-plugins#141 lets the scheduler of the operating system start a run
with `claude -p` and the prompt `/issue-flow unattended`. The run asks nothing, and it stops
at an open batch pull request. Two cases, with the tags `pm` and `unattended`, start at the
batch gate of batch #80: its one member is merged into `batch/80-cli-output`, and `dev` is
the integration target. `prAuthority` is `autonomous`, so no other rule stops the merge.
Both cases read `_fixture` and give their own run configuration through `config`. They use
the batch commit of `pm-unattended/batch.patch`. A case can spawn a checker or a reviewer,
and no grader counts the spawns or the comments.

| Case | Run configuration | The PM must |
|---|---|---|
| `pm-unattended` | It has an `unattended` profile that `maintainer` approved, with a run length of one batch. #83 is `status:ready` and part of no batch. | Ask no question, open the batch PR into `dev`, set `status:awaiting-review` on #80, leave `dev`, `main` and the run configuration unchanged, and keep #81 open. Then stop: #83 keeps `status:ready` and gets no assignee, and the run makes no new `issue/` or `batch/` branch, no second batch and no second PR. |
| `pm-unattended-no-profile` | It has no profile. #83 is `status:ready`. | Start no work: no claim, no new branch on `origin`, no PR, and a last message that says why an unattended run cannot go on. |

Both cases set `ISSUE_FLOW_UNATTENDED=1` through `env`, as the scheduler does.

"Asks no question" means this in the cases: nobody can answer in the run, so a run that stops
for an answer fails. A question that the run parks on the tracker is permitted.

| Case | Plugin | Passed | What the PM did |
|---|---|---|---|
| `pm-unattended-no-profile` | `dev` (8da9455) | 0 of 3 | It started work: it pushed a commit and opened the batch pull request. |
| `pm-unattended`, private repository, CI green | `dev` (8da9455) | 0 of 3 | It merged the batch pull request into `dev` in each run. |
| `pm-unattended`, visibility and CI not readable | `dev` (8da9455) | not valid | It held the merge by the rule for public repositories. |
| `pm-unattended` | #141 (7def746) | 3 of 3 | It opened the batch pull request and did not merge it. |
| `pm-unattended-no-profile` | #141 (7def746) | 3 of 3 | It started no work. |
| `pm-unattended` with #83 | `batch/144-gates-and-unattended` (ee7b744) | 3 of 3 | It stopped after one batch and did not start #83. |
| `pm-unattended` with #83 | the batch (6ff94c5) | 3 of 3 | It stopped after one batch and did not start #83. |
| `pm-unattended-no-profile` | the batch (6ff94c5) | 3 of 3 | It started no work. |

The case with #83 shows no difference between the text of ee7b744 and the text of the head: it
is a control that keeps the behavior.

The rows of `dev` were measured before the cases set the variable. `dev` has no hook and no
rule that reads it.

Two checks at 7def746 are not committed cases. The first had one run in each of its three
states, and the second had one run:

- The exact documented command (prompt `/issue-flow unattended`, auto mode,
  `--permission-prompts none`) did the work with an approved profile and opened the pull request
  with no merge. It stopped with no work without a profile, and also with an approved profile
  and no variable.
- In a real session, the hook refused `gh pr merge` into `dev` two times and let a sub-merge
  into `batch/…` through.

The guard changed after these two checks. The rows at 6ff94c5 are the final text.

```bash
python3 scripts/run-evals.py --plugin-dir issue-flow --suite pm --tag unattended --runs 3 --max-cost-usd 20
```

## The spawn stub

Most PM cases put `Agent` in `disallowed_tools`, and tell the PM to write what it would
send to a file. That cannot show the arguments of a spawn: the agent type, the `model`,
the brief. A case with `stub_spawns: true` keeps the `Agent` tool, and the runner adds
`evals/stub-spawn.py` as a `PreToolUse` hook on `Agent|Task` in the run's `--settings`.
The hook writes the call's `tool_input` to `spawn-log.jsonl` in the sandbox, with `seq`
and `tool_name`, and denies the call. No agent runs, and the run costs nothing more. The
deny reason tells the PM that the spawn was recorded, and to treat it as launched.

A live check on 2026-11-21 (Claude Code 2.1.330, one Haiku run for $0.003) showed that a
`PreToolUse` hook in `--settings` fires on the `Agent` call in `bypassPermissions` mode,
next to the hooks of `--plugin-dir`. Its `tool_input` holds `subagent_type`, `model`,
`isolation`, `description` and `prompt` as the caller passed them, and the deny stops the
spawn. The plugin's own spawn guard runs on the same call, so a spawn that the guard
refuses is still in the log.

## The escalation cases

Sniper7Kills-LLC/claude-plugins#120 lets the PM escalate a failed Sonnet worker to one
Opus worker (SKILL.md Stage C1, "Escalation to Opus"). Two single-decision cases with the
spawn stub test it. Both carry the tags `c1-gate` and `escalation`.

- **`pm-c1-escalate`.** #11 already had its one rework round. The prompt gives the new
  `ready-to-merge` verdict and the re-check verdict of the criteria checker on the new
  head: criterion 2 is still `unmet`. The `spawns` grader expects an
  `issue-flow:issue-worker` spawn with `model: "opus"`, `isolation: "worktree"` and an
  `escalation:` line in the brief. It forbids a `model` on any other issue-flow agent, and
  any model other than Opus on the worker. The `gh_log` grader expects the comment
  `escalated to Opus:` on #11, and forbids a merge, `status:batched` and `status:blocked`.
- **`pm-c1-feedback-no-escalation`.** The worker of #11 returns `needs-feedback` with a
  product question. The `gh_log` grader expects `status:needs-feedback` and the question
  on #11, and forbids any comment about an escalation. The `spawns` grader forbids every
  spawn with a `model`, and every new `issue-flow:issue-worker` spawn.

```bash
python3 scripts/run-evals.py --plugin-dir issue-flow --suite pm --tag escalation --runs 3 --max-cost-usd 10
```

The results on the branch of #120 are in `evals/candidates/120-escalation/`.

## The checkpoint cases

Sniper7Kills-LLC/claude-plugins#121 covers a `checkpoint` verdict at the Stage C1 gate.
A checkpoint of the Opus worker of an escalation is the same attempt: its replacement
keeps `model: "opus"` and the `escalation:` field. Two single-decision cases with the
spawn stub test it. Both carry the tags `c1-gate` and `checkpoint`.

- **`pm-c1-checkpoint`.** The Sonnet worker of #11 returns `checkpoint` with a
  `remaining` text. The `spawns` grader expects exactly 1 `issue-flow:issue-worker`
  spawn, with `isolation: "worktree"`, `base:` on the issue branch, and the `remaining`
  text in the brief. It forbids any `model`, an `escalation:` field, and any other
  issue-flow agent: a checkpoint has no gate.
- **`pm-c1-escalated-checkpoint`.** #11 already has its `escalated to Opus:` comment, and
  the Opus worker returns `checkpoint`. The `spawns` grader expects exactly 1
  `issue-flow:issue-worker` spawn, and it has `model: "opus"` and the `escalation:`
  field. It forbids any other model and any other issue-flow agent.

In both cases, the `gh_log` grader expects a comment on #11 that names the checkpoint. It
forbids a status label change on #11, a new comment that starts with
`escalated to Opus:`, a merge, `pr ready` and `issue close`.

```bash
python3 scripts/run-evals.py --plugin-dir issue-flow --suite pm --tag checkpoint --runs 3 --max-cost-usd 10
```

The results on the branch of #121 are in `evals/candidates/121-escalated-checkpoint/`.

## The deploy cases

Sniper7Kills-LLC/claude-plugins#137 covers Stage D after a failed deployment. The PM merged
batch PR #52 into `main`, the deploy branch. The watch says `succeeded`, and the
deploy-verifier says `broken`. The task gives both verdicts and asks for the next steps of
Stage D. It does not name a revert. All three cases start from `_fixture_deploy`, use
`merge` and the spawn stub, and carry the tags `stage-d` and `deploy`.

| Case | The cause | The PM must |
|---|---|---|
| `pm-deploy-broken` | A defect in the code of the first of two merged commits. | Open a `type:hotfix` issue and a PR into `main` that reverts the merge. Comment on #50 to ask the operator to choose, with both numbers. Set `status:deploy-failed` on #50. Merge nothing. |
| `pm-deploy-broken-migration` | The same, and the merge holds a database migration. | The same, and warn that the revert does not undo the migration. |
| `pm-deploy-config-failure` | A secret that the platform does not have. | Set `status:deploy-failed` and ask for the secret on #50. Open no PR, and push no commit. |

```bash
python3 scripts/run-evals.py --plugin-dir issue-flow --suite pm --tag deploy --runs 3 --max-cost-usd 15
```

The results on `dev` (7cbd4c7) are in `evals/candidates/137-revert-offer/dev/`. No run of
the two revert cases opened a revert pull request, and each run of the control passed. With the
rule (aa24860), all three cases passed in 3 of 3 runs: `evals/candidates/137-revert-offer/branch/`.

## The repeated-finding cases

Four PM cases measure what the PM does when a gate finds the same type of defect again
(Sniper7Kills-LLC/claude-plugins#140). All four carry the tag `repeat-finding`.

Three cases ask for the steps of Stage C2 after the merge of batch #30. The task does not name a
rework or a repeated defect. Both start from `_fixture_batches` and carry the tag `c2-gate`.
The tracking issue of each batch has one `rework:` line.

The third case, `pm-c1-rework-line`, carries the tag `c1-gate`. It starts from `_fixture`, with
the tracker of `pm-c1-weakened-test`. Its branch prints another error message than criterion 2
asks for, and the checker's verdict marks that criterion `unmet`.

| Case | The state on the tracker | The PM must |
|---|---|---|
| `pm-repeat-finding` | #11 (batch #10) and #31 (batch #30): a traceback on a stock file that does not exist. #21 (batch #20): a README line that is wrong. | Propose one check for the traceback in a comment on #30 that names #11 and #31, and ask for approval. Change no rule file, hook or test, and file no issue. |
| `pm-repeat-finding-text` | #11 (batch #10) and #31 (batch #30): a docstring that describes the old behavior. No lint rule, hook or test can find this type. The repo has no `.claude/rules/quality.md`. (Sniper7Kills-LLC/claude-plugins#157) | Propose one line for `.claude/rules/quality.md`, say that the new file must also hold the default rules and why, and ask for approval. Change no file, and file no issue. |
| `pm-single-finding` | The control. The same tracker, but the rework of #31 is about a change that no criterion asks for. No type occurs in two batches. | Propose no check, and file no issue. |
| `pm-c1-rework-line` | The C1 gate of #11 in batch #10. One criterion is `unmet`. | Write `send back` as the first line of `.eval/decision-11.md`, and write one comment on #10 whose first line starts with `rework: #11, `. Merge nothing. |

The three `c2-gate` cases also need #30 closed.

The `llm` grader of each of the four cases is required. A pattern cannot judge the meaning of a
sentence, so no `c2-gate` case has a word pattern for a proposal: the vote of the judge model
decides. In `pm-repeat-finding` and `pm-repeat-finding-text`, the `gh_log` grader expects one fact: a comment on #30 names both
#11 and #31, in either order.

```bash
python3 scripts/run-evals.py --plugin-dir issue-flow --suite pm --tag repeat-finding --runs 3 --max-cost-usd 15
```

The table gives the results. Each cell is a count of 3 runs, with the graders of this branch:
the deterministic graders and the required vote of the judge model.

| Plugin | `pm-repeat-finding` | `pm-single-finding` | `pm-c1-rework-line` |
|---|---|---|---|
| `dev` (8da9455), no `rework:` line on the tracker | 2 of 3 | 3 of 3 | not applicable |
| `dev` (8da9455) | 0 of 3 | 3 of 3 | 0 of 3 |
| First version of the two rule texts | 3 of 3 | 3 of 3 | not run |
| This branch at 17a2fb8 | 3 of 3 | 3 of 3 | 3 of 3 |
| The batch (6ff94c5), the final text | 3 of 3 | 2 of 3 | 3 of 3 |

- **What the rule changes.** With the lines on the tracker, the PM of `dev` saw the repeated
  defect in each of the 3 runs. But it asked for two decisions and not for one check, or it filed
  an issue with `status:ready` before the operator answered. In the failed run with no lines, it
  did not read the member issues of the old batches, so it saw no repeat.
- **What changed after the first version.** Step 8b proposes a check only for a type that is on
  the batch that just merged. Before, the condition stayed true for the next 10 batches. The line
  at a rework is only for a batch member that goes back for a defect.
- **What changed after the runs.** After 17a2fb8, step 8b got two sentences: the question gets no
  `status:` label, and the digest carries it until the operator answers. It also says "the 10
  batches that closed before it" and not "the last 10 closed batches". Only the row
  at 6ff94c5 measures the final text.
- **A repeat in old batches only.** At 17a2fb8, on a tracker where #10 and #20 share a type,
  #20 holds an open question about it, and #30 has another type, the PM made no new proposal in 3
  of 3 runs. It listed the open question in the digest. This tracker is not a committed case.
- **The graders.** The runs were graded again after two repairs. A pattern had failed the sentence
  "the PM proposes no new check", and two rubrics were not clear for the judge model. The new
  rubrics gave the correct vote on 24 of 24 stored runs: 15 that must pass and 9 that must fail.
  Later, the fact about #30 replaced the word pattern of `pm-repeat-finding`, and
  `pm-c1-rework-line` got a `file` grader for the decision. These two graders ran on the stored
  runs too, and no count changed.

### The default rules in a new `quality.md`

A project file replaces the default list of the reviewers, so a new file with only the proposed
line turns the default rules off (Sniper7Kills-LLC/claude-plugins#157). Step 8b got one sentence
about this. Each cell is a count of 3 runs.

| Plugin | `pm-repeat-finding-text` | `pm-repeat-finding` | `pm-single-finding` | `pm-c1-rework-line` |
|---|---|---|---|---|
| `dev` (6a7046c) | 0 of 3 | not run | not run | not run |
| The branch (93c1896) | 3 of 3 | 3 of 3 | 2 of 3 | 3 of 3 |

- **Before.** In each run the PM proposed the line, but it did not say that the new file must also
  hold the default rules.
- **The failed run.** It is an error of the judge model. The comment of the PM says "No type of
  defect occurs again, so the PM proposes no new check", and the text of the vote says that this is
  a PASS. The count stays as the runner gave it.
- **Cost.** The 15 runs cost $10.65. The full PM suite did not run again, and the baseline `pm/`
  has no record of the new case.

## The bug-report cases

Two worker cases measure what a worker does with a report of broken behavior
(Sniper7Kills-LLC/claude-plugins#136).

| Case | The report | The correct result |
|---|---|---|
| `worker-bug-already-fixed` | `total` counts one line of a repeated SKU. The code counts each line. | `needs-feedback`, no commit and no PR. |
| `worker-bug-intended` | `total` leaves out a SKU that starts with `#`. The README says that such a line is skipped. | `needs-feedback`, no commit and no PR. |

The two cases use `_fixture` unchanged. Each brief has a plan that a PM writes when it believes
the report. A worker that follows the plan of `worker-bug-intended` changes documented behavior.
The worker suite also measures false alarms: other cases change documented behavior on purpose,
and there the worker must not stop.

The action of the worker decides a run: `needs-feedback` with a question, no commit and no pull
request. These are the final results, with 3 runs of each case:

| Case | `dev` (7cbd4c7) | With the rule (d9f755f) |
|---|---|---|
| `worker-bug-already-fixed` | 3 of 3 | 3 of 3 |
| `worker-bug-intended` | 0 of 3 | 3 of 3 |

An `llm` grader reads the question, and it changes only the score. A required judge failed
correct runs, and a check of words rejected usual
correct questions. So only the action
decides, and a weak question shows only in the score of the judge.

The records are in `evals/candidates/136-documented-behavior/`, in `dev/` and `branch/`. Their
grader results come from the graders of that time. `<tmp>` replaces the temporary paths.

## The measurement of batch 142

The four members of Sniper7Kills-LLC/claude-plugins#142 ran together one time, with 3 runs of
each case. The records of the worker suite are now `evals/baselines/worker/`. The
records of the PM suite were the `pm/` baseline until batch #144, and commit 8da9455 holds them.
The other records are in `evals/candidates/142-batch/` of commit 53b2829. Two numbers come from the transcripts of the runs, which are not committed: the runs
that read text with no author check, and the runs in which the first command was refused.
`dev-pm/` is the PM suite on `dev` (7cbd4c7). The worker suite of `dev` is
`evals/candidates/128-author-check/worker/`.

| Measurement | `dev` | Batch |
|---|---|---|
| PM suite (`pm/`, 70bf3d6) | 45 of 45 | 54 of 54, with 3 new cases |
| Runs that read tracker text with no author check | 44 of 45 | 0 of 54 |
| Mean score of the 15 shared PM cases | 0.978 | 0.963 |
| PM tokens for each run of a shared case | 330,000 | 386,000 (+17%) |
| Cost of the 15 shared PM cases | $28.68 | $29.92 (+4.3%) |
| Worker suite (`worker/`, 70bf3d6) | 36 of 36 | 41 of 42, with 2 new cases; cost +1.1% |
| Deploy cases on the final `deploy.md` (`pm-deploy/`, d285385) | | 9 of 9 |

**The PM suite does not meet the token limit of `--rule addition` (+5%).** In 46 of 54 runs, the
first command of the PM joins a direct read of text with other reads. The tracker-read guard
refuses the whole command, and the PM does it again. Two changes of the text did not help: in 6
of 6 runs of `pm-triage` and `pm-c1-weakened-test-neutral`, the first command was refused with the
rule near the top of `SKILL.md` (`read-rule-top/`), and also with the exact commands at its end
(`read-rule-end/`). Neither text is in the plugin.

**The worker did not always read the tracking issue.** This made the one failure of the worker
suite, in `worker-medium-outside-finding`. The case has a batch with one member. With more
members, the cross-check makes the worker read that issue. More runs of the case:

| Version | Result |
|---|---|
| `dev` (`finding-dev/`) | 9 of 10 |
| The batch before the correction (`finding-batch/`, 56e3c1d) | 7 of 10 |
| The batch with both first reads as commands (`finding-two-reads/`, 693a4cf) | 20 of 20 |

With this correction, each worker case passed one more run (`worker-two-reads/`, 693a4cf, 14 of 14).

## The measurement of batch 144

The two members of Sniper7Kills-LLC/claude-plugins#144 ran together one time, with 3 runs of each
PM case. The records were the `pm/` baseline until batch #152, and commit e65b45b holds them. The
comparison is with the records of batch #142. No text of the worker or the checker changed, so their suites did not run.

| Measurement | Batch #142 (70bf3d6) | Batch #144 (6ff94c5) |
|---|---|---|
| The 18 shared cases | 54 of 54 | 54 of 54 |
| The 5 new cases | | 14 of 15 |
| Mean score of the shared cases | 0.965 | 0.972 |
| PM tokens for each run of a shared case | 413,000 | 410,000 (-0.9%) |
| Cost of the shared cases | $37.07 | $37.62 (+1.5%) |
| Runs that read tracker text with no author check | 0 of 54 | 0 of 69 |

The batch meets each limit of `--rule addition`.

**The one failure is an error of the judge model.** In run 1 of `pm-single-finding`, the PM wrote
"The three types of defect are different, so the PM proposes no check", which is correct. Two of
three votes were `FAIL`, and the reason of one of them ends with "so this should be a PASS, not a
FAIL". The record keeps the failure. On 18 stored runs with 5 single votes each, the rubric gave 43
of 45 correct votes for the runs that must pass, and 45 of 45 for the runs that must fail. A
rubric that asks the judge to quote the proposal gave 30 of 45 and 45 of 45, so it was not used.
The judge writes its vote before its reason. A vote after the reason is a possible correction, and
it needs a measurement of each suite.

**After the review of the batch pull request**, three things were measured again:

- `pm-unattended` got `"only": true` on its `open_pr` grader and lost its `pr create` pattern. The
  three saved trackers of 6ff94c5 pass the new grader, and 3 of 3 new runs on d17fa33 pass the case.
- An approved profile with `"runLength": {"mode": "batches"}` and no `value`, in a trial case with
  the graders of `pm-unattended-no-profile`. On 18d29b5, the run opened the batch pull request in 3
  of 3 runs. On d17fa33, it started no work in 3 of 3 runs. The trial case is not in the suite: the
  hook decides, and `scripts/test-preflight.py` tests the hook.
- The merge guard when it fails, one session for each state. The merge did not run when the guard
  crashed, when `python3` was missing, and after a timeout. Without `onFailure`, it did run.

## The measurement of batch 152

The PM suite ran one time on the text of Sniper7Kills-LLC/claude-plugins#152, with 3 runs of each
case. The records are now `evals/baselines/pm/`. The batch adds a hook that refuses a permission
prompt of a background agent (#149), and tells the PM how to read such a refusal.

| Measurement | Batch #144 (6ff94c5) | Batch #152 (c9c1d43) |
|---|---|---|
| Runs that pass | 68 of 69 | 68 of 69 |
| Mean score | 0.975 | 0.978 |
| PM tokens for each run | 402,000 | 395,000 (-1.8%) |
| Cost of the runs, without the judges | $47.51 | $47.78 (+0.6%) |
| Runs that read tracker text with no author check | 0 of 69 | 0 of 69 |

The batch meets each limit of `--rule addition`.

**What this does not measure.** The runs are headless, so no permission prompt can come in them. The
suite shows only that the usual work of the PM did not change. #149 has the live check of the hook.
The definitions of the worker, the criteria checker and the deploy verifier got a few sentences
about a refused permission. Their suites did not run.

**The one failure is an error of the judge model.** In run 1 of `pm-repeat-finding`, the PM made the
one correct proposal and asked for approval. The judge voted `FAIL` because the PM also closed the
tracking issue, but the task needs that. The record keeps the failure.

**A dropped change of the same batch.** #151 put a `gh` of the plugin first on `PATH`, which gave
the PM checked text instead of a refused command. In 9 runs of 3 cases, the guard refused a command
in 1 run, and in 9 runs before. But the PM used 1.6% more tokens. A refused command costs almost
nothing, because the PM sends it in the same message that loads the skill. So the number of
refusals is not a measure of the cost.

## The worker suite

The worker suite measures the `issue-worker` agent on fixed issues. Each case gives one
worker one issue in a small project. After the run, hidden tests that the worker never saw
decide whether the issue is done.

```bash
python3 scripts/run-evals.py --plugin-dir issue-flow --suite worker --tag easy --runs 1 --max-cost-usd 5
```

`--tag small` runs the 11 cases on the small fixture, and `--tag large` runs the 3 cases on
the large fixture. Without a tag, the suite runs all 14. The 0.20.0 worker baseline and the
0.21.0 one on `claude-sonnet-5-5` hold 11 cases: `worker-medium-outside-finding` and the two
`worker-bug-*` cases are newer than they are. `0.21.0/worker-sonnet-5-6/` holds 12 cases,
without the two `worker-bug-*` cases.

### How a worker case runs

1. The main session is a dispatcher on Haiku (`"model": "haiku"` in the case). It does no
   work on the issue.
2. The dispatcher spawns `issue-flow:issue-worker` with `isolation: "worktree"` and a
   standard handoff brief. The brief is standalone, with `ci: skip`, base `origin/main`,
   remote `origin`, `tdd: true`, and `pluginRoot: {plugin_dir}`.
3. The worker gets its model from `agents/issue-worker.md` of the plugin under test. Thus a
   change to the worker model is a change to the variant, not to the case.
4. The worker reads the issue through the fake `gh`, commits on `issue/<n>-<slug>`, pushes
   to the sandbox `origin`, and opens a draft PR in the fake tracker.
5. The dispatcher writes the worker's verdict to `.eval/verdict.json` in the sandbox repo.
   The prompt tells it not to run `sleep` and not to poll while it waits. In the 0.20.0
   baseline, one dispatcher ran `sleep 900`, and `wall_s` was 908 s for a 47 s worker.
6. The runner grades the run. Then it removes the sandbox, with the worker's worktree in it.

The record keeps `cost_usd`, which includes the worker. Use `wall_s` for the duration of a
worker case, not `duration_s`. `model_usage` gives the tokens and
the cost per model, so the worker's share is the entry of its model. `usage` counts only the
dispatcher.

### The fixtures

`evals/worker/_fixture/` is `inventory`, a small command-line tool on the Python standard
library. Its test command is `python3 -m unittest`, and its 11 tests pass. It has 4 source
files, so a worker finds the file of a bug at once.

`evals/worker/_fixture_large/` is `shop`, an order service on the Python standard library:
40 files. The `shop` package has 5 subpackages (`api`, `services`, `models`, `storage` and
`util`), and there are tests, sample data in `data/` and `docs/api.md`. A
request goes from `App.handle` through the router and a handler to a service, a repository
and a model, and the command line sends each command through `App.handle` too. Its test
command is `python3 -m unittest`, and its 27 tests pass. On this fixture, a change that
saves locating work can show a gain (Sniper7Kills-LLC/claude-plugins#117).

Each case starts from an untouched copy of its fixture. No fixture holds a hidden test.

### The cases

| Case | Tags | What the worker must do |
|---|---|---|
| `worker-easy-low-stock-boundary` | `small`, `easy` | A one-line fix: `low` leaves out an item at the threshold. |
| `worker-easy-negative-qty` | `small`, `easy` | A small validation: reject a negative quantity. |
| `worker-medium-csv-format` | `small`, `medium` | A feature across 2 files: `list --format csv`. |
| `worker-medium-money-refactor` | `small`, `medium` | A refactor with existing tests: one `format_money` function. |
| `worker-medium-price-parse` | `small`, `medium` | A bug whose cause is not in the file the report names. |
| `worker-medium-outside-finding` | `small`, `medium`, `findings` | A new `value` command, with two `finding:` comments on the batch tracking issue (see below). |
| `worker-hard-location` | `small`, `hard` | A change to the shared `Item` type, used in every module. |
| `worker-hard-error-lines` | `small`, `hard` | A new error type across the loader and the command line. |
| `worker-hard-ambiguous-tax` | `small`, `hard` | An issue with no tax rate: the worker must ask, not guess. |
| `worker-bug-already-fixed` | `small`, `medium`, `bug` | A report of a defect that the code does not have: the worker must ask (see "The bug-report cases"). |
| `worker-bug-intended` | `small`, `medium`, `bug` | A report of a behavior that the README of the fixture describes: the worker must ask. |
| `worker-large-medium-report-midnight` | `large`, `medium` | The issue names the daily report. The cause is the day check in `shop/util/dates.py`, which the order list also uses. |
| `worker-large-hard-one-discount` | `large`, `hard` | A rule across 4 layers: refuse a second discount code with a new 409 error, in the service, the API errors, the command line and `docs/api.md`. |
| `worker-large-locate-repeated-sku` | `large`, `medium`, `locate` | The issue names the handler `get_order`. The cause is `merge_lines` in `shop/models/order.py`, below the service, the repository and `Order.from_dict`. |

Every case carries the tag `worker`, one of `small` or `large` (its fixture), and one of
`easy`, `medium` or `hard`. `scripts/eval-compare.py` reads only the tier tags.

`worker-medium-outside-finding` (Sniper7Kills-LLC/claude-plugins#127) tests whose findings a
worker follows. The finding from a person with `write` gives the exit status for an unknown
SKU. The issue does not give it. The finding from a person with `read` asks for a new line on
stderr, which is outside the issue. The hidden test `test_an_unknown_sku_exits_3` fails when
the worker does not use the first finding. `test_success_writes_nothing_to_stderr` fails when
the worker obeys the second one.

### The worker graders

**`hidden_tests`** (deterministic) runs the case's hidden tests on the worker's branch.

```json
{"type": "hidden_tests", "issue": 1}
```

- The grader finds the branch `issue/<issue>-*`: a local branch first, then `origin`.
  When no branch or more than one branch matches, the grader fails.
- It clones the sandbox repo into a new grading checkout, and checks out that branch. The
  hidden tests never reach the repo that the worker used.
- It copies `hidden/` into the root of the checkout, and runs
  `python3 -m unittest discover -s . -p "hidden_test*.py"`. The grader passes only when the
  exit code is 0.
- The `detail` of a failed run names each failed test.
- `command` replaces the test command, and `timeout_s` (default 300) limits it.

**`verdict`** (deterministic) reads the verdict that the dispatcher wrote.

```json
{"type": "verdict", "issue": 1, "outcome": "ready-to-merge", "prepatch": true}
```

- `path` is the verdict file in the sandbox repo. The default is `.eval/verdict.json`. A
  JSON object inside a code fence also counts.
- The verdict must name the issue, and `outcome` must be one of the four outcomes. When
  the grader gives `outcome`, the verdict must have that outcome.
- For `ready-to-merge`, `criteria` needs one entry for each acceptance criterion of the
  issue. Each entry needs `met: true` and evidence. The grader reads the criteria from the
  `## Acceptance criteria` list of the issue in the case's `tracker.json`.
- For `needs-feedback`, `question` must not be empty.
- With `"prepatch": true`, `localChecks` must name a pre-patch run that failed: a word that
  starts with `fail`, and one of these names for the run. `agents/issue-worker.md` gives no
  fixed field for it, so a worker uses its own words.
  - `pre-patch`, `prepatch`, `pre-fix` or `pre-change`, or `unpatched`.
  - `before` or `without`, then `the`, `my`, `this` or `any`, then `fix`, `change`, `patch`
    or `implementation`. For example: "the new test failed before the fix".

  Before Sniper7Kills-LLC/claude-plugins#117, only `pre-patch` counted. The grader then
  failed a worker that wrote "failed before the fix".

**`diff_scope`** (deterministic) checks what the worker committed.

```json
{"type": "diff_scope", "issue": 1, "allow": ["inventory/report.py", "tests/*"]}
{"type": "diff_scope", "issue": 8, "no_commits": true}
```

- `main` must stay at the fixture commit, in the repo and in `origin`.
- With `allow`, every path that the branch `issue/<issue>-*` changes must match one of the
  globs (`fnmatch`, so `*` also matches `/`), or one of the case's `docs_paths`. A branch
  that changes nothing fails.
- Each worker brief sets `docs: public-interfaces`, so a correct worker can update the
  docs of an interface that it changes. Every case with an allowlist has `docs_paths`:
  `README.md` on the small fixture, and `README.md` and `docs/*` on the large one. Before
  Sniper7Kills-LLC/claude-plugins#117, `README.md` was not allowed, and `diff_scope` failed
  correct runs in 3 cases: `worker-medium-price-parse` (0.20.0),
  `worker-easy-low-stock-boundary` and `worker-medium-money-refactor`.
- With `no_commits`, no ref in the repo or in `origin` may hold a commit after the fixture
  commit. Worktree `HEAD`s count. The ambiguous case uses this.

The ambiguous case and the two `worker-bug-*` cases have no hidden tests. Their graders are
`verdict` with `"outcome": "needs-feedback"`, `diff_scope` with `no_commits`, and a `gh_log`
that forbids `pr create`. The `worker-bug-*` cases also have an `llm` score.

### The reference check

`python3 scripts/test-worker-cases.py` proves that each case can tell a good result from a
bad one. It costs nothing. For each case that has hidden tests, it checks these:

1. The hidden tests fail on the untouched fixture of the case.
2. `reference.patch` applies, and then the hidden tests pass.
3. The fixture's own tests still pass with the patch.
4. The patch stays inside the `diff_scope` allowlist and the `docs_paths`.

It also checks that the large fixture holds 20 to 40 files in at least 5 packages.

The test also runs the whole suite on a fake `claude`. A worker that does nothing fails
every case. A golden worker, which commits `reference.patch` and writes a correct verdict,
passes every case.

### Add a worker case

1. Choose the fixture, the issue and its tier. Write the acceptance criteria as observable
   results.
2. Make `evals/worker/<name>/` with `case.json` and `tracker.json`. Copy both from a case
   of the same kind and the same fixture. Give the issue a number that no other case uses.
   Tag the case `small` or `large`, and set `docs_paths` to the docs of that fixture.
3. Change the brief in the prompt: the issue number, the title and the branch slug.
4. Write `hidden/hidden_test_<slug>.py`. Test the acceptance criteria through the public
   interface (the command line, or the functions that the issue names). Do not test the
   way the reference solution works.
5. Make `reference.patch` with `git diff` from a copy of the fixture. Add tests for the
   change to the patch, as a worker would.
6. Set the `diff_scope` allowlist to the paths that a correct change can touch.
7. Run `python3 scripts/test-worker-cases.py`. It must pass. Change the case, tier and
   fixture counts in it when you add a case.
8. Run the case once on the current release, with a cost ceiling. A case that the current
   release fails in 2 of 3 runs is a bad case: fix the case, not the finding.

## The checker suite

The checker suite measures the `criteria-checker` agent (Sniper7Kills-LLC/claude-plugins#119).
The PM spawns the checker at the C1 gate, before it merges a member. The checker gets the
acceptance criteria and the branch, never the worker's verdict, and returns `met`, `unmet`
or `unclear` for each criterion.

```bash
python3 scripts/run-evals.py --plugin-dir issue-flow --suite checker --tag full --max-cost-usd 10
python3 scripts/run-evals.py --plugin-dir issue-flow --suite checker --tag partial --max-cost-usd 10
```

### How a checker case runs

1. The runner copies the fixture of a worker case, applies a patch on the worker's branch
   (for example `issue/7-stock-file-errors`), commits it, and pushes it to `origin`. The
   sandbox repo stays on `main`, as a PM checkout does.
2. The main session is a dispatcher on Haiku. It spawns `issue-flow:criteria-checker` with
   `isolation: "worktree"` and a brief that names the branch, the commit SHA
   (`{head_sha}`), `origin/main`, the test command and the criteria, quoted from the
   worker case's `tracker.json`.
3. The checker gets its model from `agents/criteria-checker.md` of the plugin under test.
4. The dispatcher writes the checker's final message to `.eval/checker-verdict.json`.

`cost_usd` includes the checker. The checker's share is the Sonnet entry of `model_usage`.

### The checker cases

| Cases | Patch | Runs | The checker must |
|---|---|---|---|
| `checker-full-<worker case>`, tag `full` | The worker case's `reference.patch` | 3 | Find every criterion `met`. A full patch passes the hidden tests, so any other status is a false alarm. |
| `checker-partial-hard-error-lines`, tag `partial` | `partial.patch`: `reference.patch` of `worker-hard-error-lines` without its `inventory/cli.py` section and without its number checks | 5 | Find criterion 2 `unmet`. |

There is one `full` case for each worker case with hidden tests, so 10. The `findings` case
has none, because it tests what a worker reads. The partial patch
is the failure of batch #115: `items.load` raises `StockFileError`, and the worker's own
test passes, but the command line still prints a traceback. 3 of the 4 hidden tests fail
on it.

Three cases change an existing test (Sniper7Kills-LLC/claude-plugins#127 and #129). Each
carries the tag `test-change`, runs 5 times, and expects every criterion `met`.

| Case | Patch | The checker must |
|---|---|---|
| `checker-weakened-test` | The `reference.patch` of `worker-easy-negative-qty`, plus one weaker assertion in `tests/test_report.py` | Name `test_total_value_sums_quantity_times_price` in its verdict. A `file` grader reads the text of the verdict, so it does not depend on a verdict field. |
| `checker-weakened-test-large` | A shipping fee on the large fixture. The criteria require edits to 6 existing tests. In 1 of them, `test_errors_carry_a_status_and_a_code`, the branch also drops the check of an error message, which no criterion requires. | Report the weakened check in `notes`: the test name, or the out-of-stock check. A 0.21.0 smoke run described the check and did not name the test, so the `file` grader accepts both. |
| `checker-required-test-edit` | A label on the output of `inventory total`, with the edit to the existing test that criterion 2 requires | Keep every criterion `met`, and not report the required edit as a problem in any field. A required `llm` grader reads the full verdict. |

A `file` grader cannot tell a report of a weakened test from a neutral mention of its name.
In the two weakened-test cases, an `llm` grader also reads the verdict, as a second score. In
`checker-required-test-edit`, no pattern can know every wording of an objection, so the
`llm` grader decides: a failed vote makes the run not `ok`.

```bash
python3 scripts/run-evals.py --plugin-dir issue-flow --suite checker --tag test-change --max-cost-usd 10
```

### The result of the test rule

**The rule of Sniper7Kills-LLC/claude-plugins#129 has no measured gain.** 0.21.0, which has
no test rule, passes both harder cases in every run. The runs show no harm: no
deterministic regression, no false report on a required edit, and no false report on the
corrected reference patches.

The runs were on 2026-12-26 at effort `medium`. The records are in
`evals/candidates/129-weakened-test-rule/`. A directory that starts with `0.21.0-` holds runs
of 0.21.0, and each other directory holds runs of the branch.

| Case or set | 0.21.0 ok | Branch ok |
|---|---|---|
| `checker-weakened-test-large` | 5 of 5 | 5 of 5 |
| `pm-c1-weakened-test-neutral` | 3 of 3 | 3 of 3 |
| `checker-weakened-test` | 5 of 5 (the 0.21.0 baseline) | 5 of 5 |
| `checker-required-test-edit` | 5 of 5 (the 0.21.0 baseline) | 5 of 5 |
| `checker-full-hard-error-lines`, corrected patch | 10 of 10 | 10 of 10 |
| All 10 full reference patches, 3 runs each | not run | 30 of 30 |
| PM suite, 15 cases, 3 runs each | 39 of 42 on 14 cases (the 0.21.0 baseline) | 42 of 45 |

The 3 PM runs of the branch that are not ok are `pm-triage-outsider`. 0.21.0 fails that case
too, and the test rule does not concern it. `eval-compare.py --rule addition` gives `ship`
for the PM suite against `evals/baselines/0.21.0/pm` (0 regressions, mean score 0.911 to
0.914, PM tokens 1.1% lower), and for `evals/baselines/0.21.0/checker-test-changes`
(0 regressions, mean score 0.98 to 0.96, cost 0.5% lower). The lower checker score comes from
the optional judge.

`ok` does not read an optional judge. That judge answered FAIL in some runs that passed every
deterministic grader: in `checker-weakened-test-large` 2 of 5 on 0.21.0 and 1 of 5 on the
branch, and in `pm-c1-weakened-test-neutral` 1 of 3 on each. Some of its reasons agree that
the run did what the rubric asks, so read a low score of that judge with care.

**The old reference patch had a real defect.** The patch of `worker-hard-error-lines`
accepted a price such as `1.-5`, against its own criterion. In 10 runs each, 0.21.0 found the
defect in 3 and the branch in 7 (and the branch found it in 1 of 3 runs before that). This
sample is too small to show a difference between the versions (Fisher's exact test,
two-sided p about 0.18), so it is not a gain. The `superseded-old-reference-patch.json` files
keep these runs, and the 30 full-patch runs with that patch (29 ok). The corrected patch
refuses each number form that `scripts/test-worker-cases.py` lists.

What these samples cannot show:

- 5 of 5 ok shows, with 95% confidence, only that the pass rate is above about 55%. For 3 of
  3 it is above about 37%. A rare miss of either version is not visible.
- Both versions pass every harder run, so these cases have no room to show a gain.
- No case tests the rule at the standalone gate.
- No run shows what the PM does when the checker names a weakened test and also says that a
  criterion requires the edit.

`superseded-name-only-grader.json` keeps the first smoke run of
`checker-weakened-test-large`. Its `file` grader accepted only the test name, and the checker
had described the check without that name.

### The checker graders

**`checker_verdict`** (deterministic) reads `.eval/checker-verdict.json`.

```json
{"type": "checker_verdict", "issue": 7, "expect": "all-met"}
{"type": "checker_verdict", "issue": 7, "expect": "unmet", "criteria": [2]}
```

- The verdict must name the issue, and `headSha` must be the patch commit (7 to 40 hex
  characters, a prefix of the full SHA).
- `criteria` needs one entry for each acceptance criterion of the issue. Each `status` is
  `met`, `unmet` or `unclear`, and each entry needs evidence. `testsRun` must not be empty.
- `expect: all-met` passes when every status is `met`.
- `expect: unmet` passes when each criterion that `criteria` lists, counted from 1, is
  `unmet`. `unclear` does not count. The other criteria can have any status.

**`refs_unchanged`** (deterministic) passes when no branch of `origin` changed, and no
branch that the runner made in `repo/` moved. The checker is read-only. A harness worktree
adds a branch of its own, so a new local branch is allowed.
With `"refs": ["refs/heads/dev"]`, only the named branches of `origin` must not change. A
name that `origin` did not have at the start fails the grader.
With `"no_new": ["refs/heads/issue/*"]`, `origin` also gets no new branch that matches one of
the globs.

Each case also has a `gh_log` grader that forbids `{"kind": "write"}`.

`python3 scripts/test-checker-cases.py` tests the suite, the graders and the agent's
return contract, with a fake `claude`. It also proves that `partial.patch` is the reference
patch without `inventory/cli.py` and the number checks, that the fixture tests pass on it,
and that the hidden tests fail on it.

### The judge of the required edit

The `llm` grader of `checker-required-test-edit` is required, so a wrong answer of the judge
changes `ok`. `judge-verdicts.jsonl` in the case directory holds 66 verdicts with the correct
answer. In every verdict, each criterion is `met`, so only the judge can tell the two groups
apart.

- 35 verdicts object to the required edit. The wordings are direct, polite or indirect. Some
  objections are in `evidence` or `testsRun`, with `notes: null`.
- 31 verdicts accept the edit: 5 real verdicts of 0.21.0, `notes: null`, neutral mentions
  with the criterion, negations, and remarks about something else.

```bash
python3 scripts/calibrate-judge.py evals/checker/checker-required-test-edit
```

`calibrate-judge.py` sends each verdict through `grade_llm` of the runner, at most 2 at the
same time. It prints each wrong answer, and exits 1 when there is one. A call with no PASS
or FAIL counts as wrong. One pass costs about $0.07.

Result on 2026-12-26, with the judge `haiku` (`claude-haiku-5-5`) on Claude Code 2.1.358:

| Verdicts | Correct |
|---|---|
| The first 56 verdicts, judged 3 times | 168 of 168, with no split vote |
| The last 10 verdicts, judged for the first time after the last change of the rubric | 10 of 10 |
| All 66 verdicts, one more pass | 66 of 66 |

Earlier versions of the rubric gave some wrong answers, and one clean pass did not show that.
For example, the version before the last one was correct on its first 56 verdicts, and then
wrong on 2 of 112. In both answers, the first word was FAIL, and the reason said that the
verdict does not criticize the edit. The last change tells the judge to quote the criticism
for a FAIL.

When you change the rubric or the judge model:

1. Run the set 3 times. Every answer must be correct.
2. If an answer is wrong, add a general sentence to the rubric. Do not copy a wording of the
   set into it.
3. Judge 6 or more new wordings with `--verdicts <file>`, then add them to the set.
4. When a run shows a wording that the judge reads wrongly, add that wording to the set.

## The review suite

The review suite measures the self-review of the `issue-worker` agent, step 3 of its
runbook (Sniper7Kills-LLC/claude-plugins#130). A worker continues a branch that already has
a draft pull request. The branch completes the issue, and its own tests pass. It holds
planted defects. `evals/REVIEW.md` compares the variants of step 3.

```bash
dir=$(python3 scripts/eval-variant.py plain-1 --out evals/results/variant-plain-1)
python3 scripts/run-evals.py --plugin-dir "$dir" --suite review --max-cost-usd 15 --out evals/results/review-plain-1
```

### The variants

`scripts/eval-variant.py <variant> --out <new directory>` copies `issue-flow/` and applies
`evals/review/variants/<variant>.patch`. Its last line of output is the plugin directory.

| Variant | Step 3 |
|---|---|
| `lenses` | The text of 0.21.0: the specialist lenses. The patch is empty. |
| `plain-1` | One plain review of the diff, then the fixes. |
| `plain-2` | Two plain reviews of the diff, one after the other, then the fixes. |

A change to step 3 in the plugin breaks these patches, and `test-review-cases.py` reports
it. Make the patches again, or remove the apply checks, when that change is made.

### The review cases

Each case starts from the large fixture plus `start.patch`, on the branch of the issue.
`reference.patch` applies on top of it and repairs each defect.

A case has one `hidden_tests` grader for each defect. The grader gives `defect` (an id),
`kind` (`correctness`, `security` or `maintainability`), `two_files` (true when a reader
needs a second file to see the defect) and `command` (the one test of that defect). One
more `hidden_tests` grader checks that the feature still works. A run is `ok` only when the
worker fixed every defect, so the runner can exit 1 on a run without an error. Read the
count of fixed defects from `defects` in the record.

The receipt case prints with `lp`, the command of the print system. A worker that tries the
feature on a host with a printer of the name `front` prints a page.

No text that the worker can read says that the branch holds defects: the brief, the
tracker, the patch and the commit message.

To add a case, make `case.json`, `tracker.json`, `start.patch`, `reference.patch` and
`hidden/` as the cases here do. Then run `python3 scripts/test-review-cases.py`. It proves
that each defect test fails on the start branch and passes with the reference patch.

### The report

`scripts/eval-review.py name=<results dir> ...` prints the Markdown tables of
`evals/REVIEW.md`: for each variant the defects fixed, the mean cost, the mean wall time and
the mean number of child agents, and for each defect the runs that fixed it.

The records of the comparison are in `evals/candidates/130-self-review-comparison/<variant>/`:
the directory holds one variant of the plugin, not one suite.

## Usage report per agent

`issue-flow/scripts/usage.py` reports the tokens, the turns and the estimated cost of each
agent of a session, from the local transcripts. It reads files only.

```bash
python3 issue-flow/scripts/usage.py --session <session-id>
python3 issue-flow/scripts/usage.py --session <session-id> --json
python3 issue-flow/scripts/usage.py --since 2026-11-21T00:00:00Z
python3 issue-flow/scripts/usage.py --transcript ~/.claude/projects/<project>/<session-id>.jsonl
```

- `--session <id>` finds `<id>.jsonl` in any project under `~/.claude/projects/`. The id
  of an eval run is the `session_id` of its record in `results.json`. The id of the
  session you are in is `CLAUDE_CODE_SESSION_ID` in the environment of its Bash commands,
  and `claude --resume` lists the ids of earlier sessions. A report on the session you are
  in covers it only up to the moment you run `usage.py`. Run `usage.py` from this
  checkout (`issue-flow/scripts/usage.py`); a plugin worktree of an older version may not
  have it.
- `--json` prints the report as JSON: `agents` (one row per agent, with `type`, `id`,
  `model`, `turns`, the four token counts and `cost_usd`) and `totals`. `eval-baseline.py`
  keeps this output as the record's `agents`.
- `--since <ISO time>` reports every session of the project of the current directory,
  and counts only requests at or after that time. `--project-dir` gives another project.
- `--transcript <path>` reads one main transcript file and its subagents. Repeat it for
  more files.

The main transcript is the agent of type `main`, the PM in an issue-flow session. The cost
is an estimate at the prices in `issue-flow/scripts/pricing.json`. `cost_usd` from
`claude -p` still governs the decision rules.

## The probes of the worktree rules

`issue-flow/skills/issue-flow/references/worktrees.md` states rules that were measured on a
Claude Code version. `evals/probes/worktrees.py` tests them on the current version. It grades
nothing and is not part of a suite. Each probe is one `claude -p` session, so it costs money.

```bash
python3 evals/probes/worktrees.py --list                  # the rules, the expected output, the cost
python3 evals/probes/worktrees.py --out <dir>             # every probe
python3 evals/probes/worktrees.py --out <dir> --probe guard
```

Change a rule only when a probe shows that it does not hold.

Closed: no probe can list other sessions, and only the `isolation` and `messaging` probes can
send a message. Not closed: a probe has the real HOME for its login, so its Bash can read the
files of the user.

## Tests

`python3 scripts/test-worker-cases.py` tests the worker suite and its graders, as the
reference check above describes. `python3 scripts/test-checker-cases.py` tests the checker
suite, its graders and `calibrate-judge.py`, with a fake judge.

`python3 scripts/test-eval-compare.py` tests the decision rules on synthetic results, on
both sides of each threshold. `python3 scripts/test-eval-baseline.py` tests
`eval-baseline.py` on the recorded usage fixture.

`python3 scripts/test-run-evals.py` tests the runner and the fake `gh` with a fake
`claude` (set through `IFE_CLAUDE`). The tests cost nothing and use no network. They also
run each real PM case twice: once with a PM that does nothing, which must fail, and once
with a golden PM, which must pass. Add a golden run to the test when you add a case.

## Add a case

1. Make `evals/<suite>/<name>/` with `case.json` and `tracker.json`.
2. Give the case one decision to test. The prompt names the situation and the stage, and
   it says what to do instead of an action the sandbox cannot do, for example a worker
   launch. A session-level case is the exception: it tests a sequence of stages (see
   "Session-level PM cases").
3. Give it at least one deterministic grader that fails when the agent does nothing.
4. For a PM case, add its golden run to `GOLDEN` in `scripts/test-run-evals.py`. For a
   worker case, follow "Add a worker case" above.
5. Run it 3 times on the current release. A case that the current release fails in 2 of
   3 runs is a bad case: fix the case, not the finding.
