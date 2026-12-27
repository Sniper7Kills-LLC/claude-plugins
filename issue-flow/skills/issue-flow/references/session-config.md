# Session configuration (PM-facing)

Every issue-flow session runs under an explicit **run configuration**: how much work to
do, how much autonomy the PM has, and which engineering practices workers must follow.

**It is saved, and it is re-confirmed every session.** Saved values are the defaults you
present; they are never applied silently. The user's answer this session becomes the new
saved default. Two reasons: the answers are cheap to re-confirm and expensive to get
wrong (an autonomous merge the user didn't expect), and the right answer changes run to
run — "just this batch" today, "until the backlog is empty" tomorrow. An approved
[unattended run](#unattended-runs) is the one exception: it uses the saved values and asks
nothing.

## Storage

`.issue-flow.json` at the repo root. Committed and team-shared — it is project policy,
and it must be visible to every operator and every worktree.

`.issue-flow.local.json` beside it, **gitignored**, holds one operator's personal
overrides and wins key-by-key over the committed file. Use it for anything that is about
*you* rather than the project — a lower `concurrency` on a small laptop, a shorter
`runLength` for a quick session. Without it, two people running concurrent sessions
would each write the committed file and produce a merge conflict in the very config that
governs them. Rule of thumb: **`prAuthority` and `practices` are project policy and
belong in the committed file** (a local override that loosens the merge gate defeats the
point); `concurrency`, `batchSize`, `runLength` and `review.when` are fine to override
locally. Write the session's answers to the local file when a co-operator is active,
to the committed file otherwise — and say which you wrote. (Phase 0 runs the
co-operator check, step 10, **before** the run configuration, step 11, precisely so
this decision has its input.)

```json
{
  "version": 1,
  "pluginVersion": "0.21.0",
  "forge": {
    "type": "gitea",
    "host": "http://gitea.example:3000",
    "owner": "acme",
    "repo": "widgets",
    "interface": "cli"
  },
  "concurrency": 3,
  "batchSize": 4,
  "runLength": { "mode": "issues", "value": 25 },
  "prGranularity": "batch",
  "prAuthority": "batch-review",
  "planReview": false,
  "reviewWipLimit": 2,
  "review": { "when": "end-of-session" },
  "deploy": {
    "mode": "command",
    "statusCmd": "./scripts/deploy-status.sh",
    "startCmd": null,
    "workflow": null,
    "url": "https://app.example.com",
    "previewUrlPattern": null,
    "pollSeconds": 30,
    "maxMinutes": 30
  },
  "docsMcp": { "offered": ["<server name>"], "installed": ["<server name>"], "marketplacesAdded": ["<source>"], "declined": true, "restartPending": false },
  "practices": {
    "tdd": true,
    "ddd": false,
    "e2e": "user-facing",
    "coverage": null,
    "commitStyle": "conventional",
    "docs": "public-api"
  },
  "notes": "<anything the user said that doesn't fit a field>"
}
```

Seed the first-run defaults from `docs/specs/spec.md` when a spec exists — its
`## Testing strategy` and `## Cross-cutting concerns` sections usually answer the
practices block. Say which defaults came from the spec when you present them.

If the file is missing, malformed, or from a newer `version`, fall back to the built-in
defaults below and say so. Never crash the session over config.

## pluginVersion — upgrade detection

Two versions live in this file and they answer different questions. `version` is the
**config schema** (a newer one than you know → defaults, as above). `pluginVersion` is
the **plugin release that last ran this project**, stamped by Phase 0 step 11 every
time the config is written. The preflight hook compares it against the installed
plugin's manifest and puts any drift in the session's first digest.

On drift, the config was written by an older plugin, so its silence is not consent:
a field the saved file lacks may be a question that did not exist yet. During the
step 11 confirm rounds, ask about every option the current tables define that the file
has no value for — never default one silently — then stamp the current version. When
the field is absent entirely (a pre-tracking config), treat it the same way. The
committed file carries the stamp; a `.issue-flow.local.json` override session leaves
the committed `pluginVersion` alone and notes the drift for the config's owner in the
digest instead.

Version drift can also mean the **spec package** predates the current format (missing
diagrams, hand-written `spec.html`, no quality rules). That is not config business:
mention it once and point the user at `/spec-update` (refresh mode) between runs.

## forge — which tracker this project uses

`type` is `github` or `gitea`. `interface` is `cli` or `mcp` and selects the primary
interface; the other stays available as the fallback. `host`, `owner` and `repo` are
recorded by Phase 0 rather than typed by the user.

**The block is optional.** When it is absent, Phase 0 detects the forge from the remote
and defaults to `github`, so every configuration file written before this field existed
keeps working untouched.

It is **not** one of the startup questions. Phase 0 detects it, states what it found in
the first digest, and asks only when detection is ambiguous. The mechanics are in
[../../../references/forge.md](../../../references/forge.md).

## The startup prompt (Phase 0)

Ask in **two batched `AskUserQuestion` rounds** — four questions each, saved values
pre-selected as the first option and labeled `(saved)`. Never more than two rounds;
anything unresolved falls back to the saved/default value and is stated in the digest.

### Round 1 — how this run should behave

| Question | Field | Options |
|---|---|---|
| How many workers in parallel? | `concurrency` | `1` (serial, easiest to follow) · `3` (default) · `5` (fast, more merge conflicts) |
| How far should this run go? | `runLength` | `one batch` · `N issues` · `until the backlog is empty` · `until you stop me` |
| Review plans before workers build them? | `planReview` | `no` (default) · `yes — hold each batch until I approve its plans` |
| How much merge authority do I have? | `prAuthority` | see the table below |

### Round 2 — how the work should be built

| Question | Field | Options |
|---|---|---|
| PR granularity? | `prGranularity` | `batch` (one CI run per epic/batch — default) · `per-issue` (a PR + CI per issue) |
| Development method? | `practices.tdd` / `.ddd` | `tests first (TDD)` · `domain-driven design` · `both` · `neither — follow existing repo style` (multi-select) |
| E2E test coverage? | `practices.e2e` | `none` · `user-facing changes only` (default) · `every issue` |
| Anything else — coverage, commit style, docs, `/project-review` cadence? | `practices.coverage`, `.commitStyle`, `.docs`, `review.when`, `notes` | free text + common options (coverage threshold, Conventional Commits, docs for public APIs, when a `/project-review` runs — default `end of session`) |

Round 2 is skippable when a saved config exists **and** the user picked a saved-defaults
option in round 1 — offer "keep saved build practices" as the first choice.

## prAuthority — the merge gate

This is the security-relevant setting. Read the options to the user in full; do not
abbreviate them.

| Value | Sub-PR into the integration branch | Batch PR into dev | Promotion dev → live |
|---|---|---|---|
| `autonomous` | PM merges | PM merges | still user-approved, always |
| `batch-review` (default) | PM merges | **PM opens it, requests review, and waits for a human approving review before merging** | user-approved |
| `review-all` | **human approval required** | **human approval required** | user-approved |
| `propose-only` | PM opens PRs, merges nothing | PM opens it, merges nothing | user-approved |

**A standalone PR into dev takes the batch-PR column.** A hotfix, an urgent
`priority:high` singleton, a `type:spec-update` PR, `project-review`'s docs PR, and
every PR under `per-issue` granularity all run CI and land on dev — exactly what the
batch-PR column governs. Hotfixes skip *batching*, never the merge gate: under the
default `batch-review` a hotfix PR still needs a human approving review before the PM
merges it. An attended session that must merge its own hotfixes needs `autonomous`, chosen
explicitly. A scheduled run never merges into dev ([Unattended runs](#unattended-runs)).

**The revert of a failed deployment is the exception.** The PM never merges it on its own
authority, with any value of `prAuthority`. The operator chooses the revert first
([deploy.md](deploy.md), "Revert offer"), and then the batch-PR column governs its merge.

Rules:

- **`autonomous` on a public repository needs a separate confirmation, every session.**
  Read the visibility (`forge.repo.visibility`, [forge.md](../../../references/forge.md)).
  When the repository is public, or the read fails, ask one `AskUserQuestion` for this
  alone: it says that the repository is public and that the PM merges with no human
  review. A saved value or the answer to the option list is not this confirmation. Without
  a yes, use `batch-review`. An unattended run does not ask: it never merges into dev or live.
- **Promotion to live is never autonomous**, whatever this is set to.
- When approval is required, the PM labels the tracking issue `status:awaiting-review`,
  requests review (`forge.pr.reviewer.add`, or comments naming the reviewers when no
  reviewer can be set), notifies once, and **moves on to other work** — it never blocks.
- The PM merges only on an actual **approving review** on the forge from a human other than
  itself, plus green checks and no unresolved threads. A thumbs-up reaction or a
  "looks good" comment is not an approval; a comment that says "approved, merge it" from
  a repo collaborator counts only if the PM records it as the authorization in a PR
  comment.
- Requested changes on a PR → route to a worker as PR feedback (human review is
  authoritative), then re-request review.
- If the repo has branch protection requiring reviews, that wins regardless of this
  setting — never try to route around it, and never use admin merge to bypass it.

## prGranularity — batch vs per-issue

- `batch` (default): the model documented in [batching.md](batching.md) — integration
  branch, CI-free draft sub-PRs, one CI run per batch.
- `per-issue`: no integration branch. Every issue gets its own worker branch off dev, a
  **normal (non-draft) PR into dev with `ci: run`**, and its own CI run; the worker
  watches CI itself. Stage C1 becomes the only merge gate and Stage C2 is skipped;
  conflicts are resolved per PR against dev rather than once per batch. Epics still
  exist as trackers and still close when their children do. Say plainly at startup that
  this multiplies CI usage by the number of issues — and that every one of those PRs
  takes the **batch-PR column** of `prAuthority`, so under the default `batch-review`
  each needs a human approving review. Pick `autonomous` when an attended session must
  merge them itself. A scheduled run never merges into dev.

Hotfixes are `per-issue` regardless of this setting.

## planReview — human review at the plan stage

Off by default. When `true`, the PM holds each multi-member batch after the Stage B
cross-check and presents the member plans to the operator — one line per member with the
plan-comment link — via `AskUserQuestion`: approve, revise named plans, or proceed
without review this batch (SKILL.md Stage B step 4b).

Why it exists: under the default `batch-review`, the human's first contact with a batch
is the finished multi-issue diff — the most expensive possible review point. The plans
already exist as issue comments before any code is written, and re-steering there costs
one comment edit. "A bad line of a plan could lead to hundreds of bad lines of code" —
the review is deliberately placed where a correction is cheap, not where the diff is
complete.

Two caveats, stated to the user when they switch it on:

- **It makes the loop synchronous at every batch start.** The plan ask is a real
  interactive question, and the batch does not launch until it is answered. `planReview`
  is for sessions where the operator is at the keyboard; an unattended run wants it off. With
  it on, an unattended run parks the plans on the tracker and launches no worker. Each member
  gets `status:needs-feedback`, so the next run does not plan it again.
- It complements, never replaces, the merge gates — `prAuthority` still governs what the
  PM may merge.

## reviewWipLimit — the cap in front of the human review gate

Soft cap on batches with anything simultaneously parked `status:awaiting-review`
(default **2**). A batch counts when its **tracking issue** carries the label (the C2
hold under `batch-review`) or **any member** does (the C1 per-PR holds under
`review-all` / `propose-only` — counting only tracking issues would leave the cap
permanently at zero there, since no batch ever reaches C2 while its members are held).
At or above it, the PM forms no new batches: it keeps filling worker slots for batches
already in flight, works parked questions, and notifies the operator once that reviews
are the constraint, naming the setting and value (SKILL.md Stage B step 1). An approval
or merge frees the cap.

Why: "the PM moves on rather than block" is correct per batch and wrong in aggregate —
when human review is the bottleneck, every additional finished-but-unreviewed batch is
inventory in front of it, aging against a moving dev, not throughput. The cap converts
silent stacking into one explicit signal.

It binds only under an authority setting that parks batches for review
(`batch-review`, `review-all`, `propose-only`); under `autonomous`, in an attended session, nothing is ever
`status:awaiting-review` long enough to count. An [unattended run](#unattended-runs) is the
exception: it parks each batch pull request, so the cap binds also under `autonomous`. Set it to `null` to disable the cap
explicitly — recorded, like every other setting.

## runLength

| Mode | Meaning | Stop condition |
|---|---|---|
| `batches` | finish N batches | N batches merged (or terminally parked); unattended: N batches that wait for review |
| `issues` | up to N issues (default 25) | N issues closed; unattended: N issues whose pull request into dev is open |
| `backlog` | until nothing is workable | Stage A finds no workable issue |
| `open` | until the user stops it | user says stop, or budget spent |

Whatever the mode, the existing stop conditions still apply (nothing workable, budget
spent, user stop). Reaching the limit stops the loop cleanly with a final digest — it
never abandons in-flight work: let running workers finish and gate their results first,
then stop.

## deploy — how Stage D watches deployments

Recorded by Phase 0 step 6, not asked in the startup rounds (confirm only when detection
was ambiguous). The plugin ships no provider integrations — the platform is a project
architecture choice, and this block is where the project's wiring is recorded
([deploy.md](deploy.md)):

- `mode` — `actions` (a deploy workflow in the forge's own Actions; Stage D watches its
  runs), `command` (a project-supplied status command), or `none` (Stage D skipped).
- `statusCmd` — `mode: command` only: a one-shot command printing
  `<state> <jobId> <sha>` with `state` normalized to
  `pending | running | succeeded | failed | rolled-back`. Must be in the committed
  allow-list.
- `startCmd` — optional: how to start a deploy by hand when the branch is
  push-protected.
- `workflow` — `mode: actions` only: the deploy workflow file name.
- `url` / `previewUrlPattern` — what the deploy-verifier loads.
- `pollSeconds` / `maxMinutes` — the watch loop's interval and budget (defaults 30/30).

## docsMcp — documentation access

Set in Phase 0 step 8, not in the startup questions. It records which documentation MCP
servers the PM offered, which the user installed, and whether they declined.

- A recorded `declined: true` means **do not offer again** in later sessions. Offer once
  more only when the project gains a dependency on a service none of the installed
  servers cover.
- `installed` and `marketplacesAdded` are notes, not guarantees — always confirm with
  `claude mcp list` / `claude plugin marketplace list` at startup rather than trusting the
  file.
- `restartPending: true` means something was installed in a previous session and had not
  appeared yet. At startup, re-check whether it is live now: it is → clear the flag and
  say the server is available; it is not → tell the user once and keep the `WebFetch`
  fallback. Never block the loop on it.
- This setting never changes what workers must do: the interface still comes from the
  vendor's documentation ([external-apis.md](../../../references/external-apis.md)). A
  doc MCP server makes that lookup fast and reliable; `WebFetch` makes it slow. Neither
  makes assuming acceptable.

## review.when

When the trigger fires, the PM **asks** before launching `/project-review` (it is a long,
browser-driving run) unless the user chose it explicitly for this session. A review that
files issues feeds straight back into Stage A triage.

## practices — how they reach the workers

Practices are not decoration; they change the worker's definition of done. Carry them in
the handoff brief (`practices:` block in
[issue-worker.md](issue-worker.md)) and enforce them at the sub-merge gate:

| Practice | What the PM checks at the gate |
|---|---|
| `tdd: true` | the verdict's `localChecks` shows tests that exercise the new behaviour **and the pre-patch check** (the new tests were run against the pre-patch code and failed — a test that passed before the change proves nothing), and the PR history shows tests landing with (or before) the implementation |
| `ddd: true` | the plan you commented named the domain concepts/boundaries the issue touches |
| `e2e: user-facing` / `every issue` | a user-facing change ships with an E2E spec, or the verdict states why one isn't applicable |
| `coverage: <n>` | the coverage number is in `localChecks` and meets the threshold |
| `commitStyle` | the sub-PR's commits match the style before you merge |
| `docs` | public API/interface changes ship with their doc update |

A worker that cannot satisfy a practice returns `needs-feedback` naming the practice —
it never silently drops one. If a practice is repeatedly impossible for this repo (no
E2E harness exists yet), file it as an issue rather than quietly disabling the practice.

## Unattended runs

The scheduler of the operating system can start a run with no operator. The run asks
nothing, parks each question on the tracker, and stops at open pull requests into dev. The
plugin installs no scheduled job.

### The profile

```json
"unattended": {
  "approved": true,
  "approvedBy": "<login of the operator>",
  "runLength": { "mode": "batches", "value": 1 }
}
```

The profile is in the committed `.issue-flow.json`. The preflight hook does not read it from
`.issue-flow.local.json`. `approvedBy` is a name that is not blank. For the `mode` `batches` or
`issues`, `value` is an integer of 1 or more. The PM writes the profile only when both conditions
are true:

- the operator asks for unattended runs in an attended session;
- the operator answers yes to an `AskUserQuestion` that shows the profile and the limits
  below.

Before the PM writes the profile, it records the branch model in `notes` of the file, because
an unattended run cannot ask for it.

An unattended run never writes the profile. A usual session asks no new question. The
profile removes the questions of Phase 0. It removes no gate.

### The limits

The profile cannot change these limits:

- No merge into dev or into live, also with `prAuthority: autonomous`. No promotion.
- No change of the run configuration.
- Sub-merges into an `epic/` or `batch/` branch stay permitted as `prAuthority` allows.
- For the run length, a batch counts when its pull request into dev is open and its tracking
  issue has `status:awaiting-review`, an issue counts when its pull request into dev is open,
  and `reviewWipLimit` applies with each `prAuthority`.

The cost limit is the option `--max-budget-usd` of the start command. Claude Code applies it.

### What counts as set

The scheduler sets `ISSUE_FLOW_UNATTENDED=1`. The variable is set when its value is not
empty and is not `0`. Each other value counts, also `false`.

When it is set:

- The preflight digest has one `- unattended:` line. It gives the approval, or `STOP` and the
  reason. This line is also the proof that the hooks run. There is no digest, and so no line,
  without a `.issue-flow.json` or with `ISSUE_FLOW_PREFLIGHT=off`. With no line, the run stops.
- A guard (`hooks/guard-unattended-merge.py`) lets a merge through in one form only:
  `gh pr merge <number>` or `tea pr merge <number>` (also `tea pulls`, `tea pull` and `m`),
  with the flags that [forge.md](../../../references/forge.md) uses. It reads the base branch
  of the pull request, and the base must start with `epic/` or `batch/`. It refuses each other
  merge call, and each `gh api` or `tea api` call that merges. It also refuses a read of a
  merge endpoint that has other options, for example `--jq`. The refusal names the accepted
  form. When the guard cannot read the base, it refuses.

**What the guard is for.** Its purpose is to stop a merge that the PM makes by habit, or by a
wrong reading of `prAuthority`. It does not protect against a command that hides a merge, for
example `gh pr mer''ge 5` or `echo 'gh pr merge 5' | sh`.

**Known limits of the guard.** It also does not see these:

- a `git push` to a branch;
- a `gh api` call that moves a branch (`git/refs/heads/…`), and `gh repo sync --branch`;
- a merge through an MCP tool or through `curl`;
- a call inside a script file, or a program that a variable or an alias names;
- an API endpoint or a GraphQL query that a variable, a file or the standard input holds;
- a call behind a wrapper program that the guard does not know, for example `setsid` or
  `flock`;
- a change of directory or of base in the same command (`cd`, `gh pr edit --base`).

**The strong protection is on the forge.** Set a branch protection rule on dev and on the
live branch that requires a review. Use it for each repository that has unattended runs.

### The command

```bash
cd /path/to/repo && git pull --ff-only && \
ISSUE_FLOW_UNATTENDED=1 \
CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS=7200000 \
claude -p "/issue-flow unattended" \
  --permission-mode auto \
  --permission-prompts none \
  --max-budget-usd 20 \
  --output-format json
```

- Use a clone that only the scheduled run uses. The hook reads the profile from the files of
  that clone, so each example pulls first. If the pull fails, the run does not start.
- This command was run on Claude Code 2.1.358.
- `CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS` sets how long `-p` waits for background work after
  the last turn. The default is 10 minutes, and a worker can need more. This command sets 2
  hours. Do not set `0`: a worker that hangs then keeps the run open.
- Do not add `--bare`. It skips the hooks of the plugin, and the run then stops.
- `--permission-prompts none` denies each call that needs an answer. The commands that the
  run needs must be in the permission allow-list, or auto mode must permit them.
- Check that `gh auth status` or `tea logins list` works in the environment of the scheduler.

Sources: https://code.claude.com/docs/en/headless,
https://code.claude.com/docs/en/env-vars, https://code.claude.com/docs/en/cli-reference.

### Example: `launchd` (macOS)

Save this as `~/Library/LaunchAgents/com.example.issue-flow.plist`. Replace each path. The
`PATH` must hold `claude`, `git`, `python3` and `gh` or `tea`.

```xml
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>com.example.issue-flow</string>
  <key>WorkingDirectory</key><string>/path/to/repo</string>
  <key>EnvironmentVariables</key>
  <dict>
    <key>PATH</key><string>/path/to/bin:/usr/local/bin:/usr/bin:/bin</string>
    <key>ISSUE_FLOW_UNATTENDED</key><string>1</string>
    <key>CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS</key><string>7200000</string>
  </dict>
  <key>ProgramArguments</key>
  <array>
    <string>/bin/sh</string>
    <string>-c</string>
    <string>git pull --ff-only &amp;&amp; exec claude -p "/issue-flow unattended" --permission-mode auto --permission-prompts none --max-budget-usd 20 --output-format json</string>
  </array>
  <key>StartCalendarInterval</key>
  <dict><key>Hour</key><integer>2</integer><key>Minute</key><integer>0</integer></dict>
  <key>StandardOutPath</key><string>/path/to/logs/issue-flow.json</string>
  <key>StandardErrorPath</key><string>/path/to/logs/issue-flow.err</string>
</dict>
</plist>
```

Load it with `launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.example.issue-flow.plist`.
`launchd` does not start a job that still runs.

### Example: `cron`

```
PATH=/path/to/bin:/usr/local/bin:/usr/bin:/bin
0 2 * * * cd /path/to/repo && git pull --ff-only && ISSUE_FLOW_UNATTENDED=1 CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS=7200000 claude -p "/issue-flow unattended" --permission-mode auto --permission-prompts none --max-budget-usd 20 --output-format json >>/path/to/logs/issue-flow.json 2>>/path/to/logs/issue-flow.err
```

`cron` starts a job also when the last one still runs. The plugin has no lock between two
runs. Set an interval that is longer than a run, or add a lock of your own.

### The next day

Read these:

1. The open pull requests into dev. Each one waits for your review. You review and merge
   them. The next session, attended or not, does the steps after the merge.
2. The `issue-flow: session status` issue.
3. The issues with `status:needs-feedback` or `status:blocked`. They hold the parked questions.

**Exit code 0 does not prove that all work is complete.**

| The run | Exit code | Final report |
|---|---|---|
| sees that the budget is almost used, and stops | 0 | yes |
| goes over the cap in one turn | 1 | no |
| loses background work after the wait limit | 0 | yes, but without the lost work |
| starts no work | 0 | yes. The reason is only in the output of the run |

For lost background work, look in the error output for the line that starts with
`Background tasks still running`. The exit codes were measured on Claude Code 2.1.358.

### To stop

- A run that works now: `pkill -f 'issue-flow unattended'`.
- A `launchd` job: `launchctl bootout gui/$(id -u)/com.example.issue-flow`. A `cron` job:
  delete its line with `crontab -e`.
- The approval: delete the `unattended` block, or set `approved` to `false`. Commit and push
  the file, and pull it in the clone of the scheduled run.

## Reporting

Include the active configuration in the **first digest of the session** (one line:
concurrency, run length, PR granularity, authority, practices) so anyone reading the
status issue knows the rules this session ran under. Re-state it in the final digest if
it changed mid-session.
