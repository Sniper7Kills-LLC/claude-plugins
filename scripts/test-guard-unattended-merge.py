#!/usr/bin/env python3
"""Tests for issue-flow/hooks/guard-unattended-merge.py and its entry in hooks.json.

`gh` and `tea` are fakes on PATH, so no test reaches a forge.
"""

import json
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PLUGIN = os.path.join(ROOT, "issue-flow")
HOOK = os.path.join(PLUGIN, "hooks", "guard-unattended-merge.py")
EVAL_FAKES = os.path.join(ROOT, "evals", "fakegh")

# The base branch of each pull request that the fakes know.
BASES = {"5": "batch/80-cli-output", "6": "epic/42-auth", "7": "dev", "8": "main", "9": "batch-notes",
         "issue/82-json": "batch/80-cli-output", "release": "dev",
         "https://github.com/o/r/pull/5": "batch/80-cli-output", "https://github.com/o/r/pull/7": "dev"}

FAKE = """#!%s
import json, os, sys
args = sys.argv[1:]
with open(os.environ["FAKE_LOG"], "a") as handle:
    handle.write(json.dumps([os.path.basename(sys.argv[0])] + args) + "\\n")
bases = json.loads(os.environ["FAKE_BASES"])
if args[:2] == ["pr", "view"]:
    base = bases.get(args[2])
    answer = {"baseRefName": base}
else:
    base = bases.get(args[1].rstrip("/").split("/")[-1])
    answer = {"base": {"ref": base}}
if base is None:
    print("not found", file=sys.stderr)
    sys.exit(1)
print(json.dumps(answer))
""" % sys.executable

ALLOWED = [
    # The forms that SKILL.md and references/forge.md tell the PM to write.
    "gh pr merge 5 --merge --delete-branch",
    "gh pr merge 5 --squash --subject 'feat: add it (#5)' --body '[skip ci]' --delete-branch",
    "gh pr merge 6 --merge --subject 'feat: add it (#6)' --body \"\"",
    "gh pr merge 5 -R o/r --squash --match-head-commit abc123",
    "gh pr ready 6 && gh pr merge 6 --squash --body '[skip ci]'",
    "tea pr merge 5 --style merge",
    "tea pulls merge 6 --style squash",
    "tea pull m 5",
    # Calls that merge nothing.
    "gh pr merge 5 --disable-auto",
    "gh pr list --search merge",
    "gh pr view 5 --json mergeable",
    "git commit -m 'gh pr merge 5 is documented'",
    "gh pr create --base dev --title x --body 'Then run gh pr merge 5'",
    "gh api --silent repos/o/r/pulls/7/merge",
    "gh api repos/o/r/issues/5/comments -f body=see/pulls/7/merge",
    "gh pr merge 5 --squash --delete-branch",
    "gh pr merge 6 --merge",
    "gh pr merge 5 --repo o/r",
    "gh pr merge 5 --repo=o/r",
    "rtk gh pr merge 5",
    "gh pr merge 5 --squash 2>&1 | tail -3",
    "gh pr merge 5 --body \"$(cat msg)\"",
    "gh pr ready 5 && gh pr merge 5 --squash",
    "gh pr merge 5; gh pr merge 6",
    "gh pr merge 5\\\n  --squash",
    "bash -c 'gh pr merge 5 --squash'",
    "gh pr merge 7 --disable-auto",
    "gh pr merge 7 -h",
    "time -p gh pr merge 5",
    "builtin command gh pr merge 6",
    "gh api /graphql -f query='query { viewer { login } }'",
    "gh pr merge --help",
    "gh api repos/o/r/pulls/7/merge",  # GET: it only says whether the PR is merged.
    "tea pr merge 5 --style squash --title 'a (#5)' --message '[skip ci]'",
    "tea pulls m 5",
    # Text that only mentions a merge.
    "gh pr comment 5 --body 'Do not run gh pr merge 7 here'",
    "git commit -m 'gh pr merge 7 is refused'",
    "echo \"tea pr merge 8\"",
    "gh issue comment 5 --body-file - <<'END'\ngh pr merge 7\nEND",
    "git merge --no-ff issue/82-json",
    "gh pr create --base dev --title 'merge batch 80' --body x",
    "ls",
]

REFUSED = [
    # A merge in a form that the guard does not accept, also into an integration branch.
    "gh pr merge --squash --subject 'feat: add it (#5)' --body '[skip ci]' 5",
    "gh pr merge -s 5",
    "gh pr merge -sd 5",
    "gh -R o/r pr merge 5 --squash",
    "gh pr -R o/r merge 5",
    "gh pr merge 5 -Ro/r",
    "gh pr merge issue/82-json --squash",
    "gh pr merge https://github.com/o/r/pull/5",
    "gh pr merge 5 -sd",
    "gh api -iX PUT repos/o/r/pulls/5/merge",
    "gh api -X PUT repos/o/r/pulls/5/merge -f merge_method=squash",
    "gh api --method PUT /repos/{owner}/{repo}/pulls/6/merge",
    "gh api repos/o/r/merges -f base=batch/80-cli-output -f head=issue/82-json",
    "tea pulls merge -s squash 6",
    "tea api -X POST /repos/{owner}/{repo}/pulls/5/merge -f Do=squash",
    "gh pr merge 5 --auto",
    "gh pr merge 5 --admin",
    "gh pr merge 7 -t -h",
    "gh pr merge 5 $FLAGS",
    "tea pr --style squash merge 7",
    "gh api -X PUT repos/o/r/pulls/5/merge --silent",
    # A merge into dev or main, or with a base that the guard cannot read.
    "gh pr merge 7 --merge",
    "gh pr merge 7 --help=false",
    "gh pr merge 7 --disable-auto=false",
    "gh pr merge 7 --body -h",
    "time -p gh pr merge 7",
    "builtin command gh pr merge 7",
    "export GH_REPO=o/other; gh pr merge 5",
    "GH_HOST=other.example; gh pr merge 5",
    "gh pr merge 5 && export GH_REPO=o/other",
    "gh api -iX PUT repos/o/r/pulls/7/merge",
    "gh api -iXPUT repos/o/r/pulls/7/merge",
    "gh api /graphql -f query='mutation{mergePullRequest(input:{pullRequestId:\"x\"}){clientMutationId}}'",
    "gh api https://api.github.com/graphql -f query='mutation{mergePullRequest(input:{})}'",
    "gh api graphql -f query='mutation{enqueuePullRequest(input:{})}'",
    "gh api graphql -fquery='mutation{enqueuePullRequest(input:{})}'",
    "gh pr merge 8",
    "gh pr merge 9",
    "gh pr merge 404",
    "gh pr merge",
    "gh pr merge --squash --delete-branch",
    "gh pr merge $PR",
    "gh pr merge \"$(cat n)\"",
    "gh pr merge 5 7",
    "gh pr merge release",
    "gh pr merge https://github.com/o/r/pull/7",
    "gh -R o/r pr merge 7",
    "gh pr merge 7 --repo o/r",
    "gh pr merge 7 --auto --squash",
    "gh pr merge 7 --admin",
    "GH_REPO=o/other gh pr merge 5",
    "rtk gh pr merge 7",
    "gh pr merge 5 && gh pr merge 7",
    "gh pr merge 5; gh pr merge 8",
    "gh pr merge 5\ngh pr merge 7",
    "bash -c 'gh pr merge 7'",
    "sh -lc \"cd x && gh pr merge 7\"",
    "eval 'gh pr merge 7'",
    "echo $(gh pr merge 7)",
    "bash <<'END'\ngh pr merge 7\nEND",
    "gh api -X PUT repos/o/r/pulls/7/merge",
    "gh api repos/o/r/pulls/7/merge -f merge_method=merge",
    "gh api --method=PUT /repos/{owner}/{repo}/pulls/8/merge",
    "gh api -X PUT repos/o/r/pulls/$N/merge",
    "gh api repos/o/r/merges -f base=dev -f head=batch/80-cli-output",
    "gh api repos/o/r/merges --input body.json",
    "gh api graphql -f query='mutation { mergePullRequest(input: {pullRequestId: \"x\"}) { clientMutationId } }'",
    "tea pr merge 7",
    "tea pulls merge 8 --style merge",
    "tea pull m 7",
    "tea pr merge",
    "tea pr merge 404",
    "tea api -X POST /repos/o/r/pulls/7/merge -f Do=merge",
]


class Guard(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.dir = directory.name
        self.log = os.path.join(self.dir, "calls.jsonl")
        for name in ("gh", "tea"):
            path = os.path.join(self.dir, name)
            with open(path, "w") as handle:
                handle.write(FAKE)
            os.chmod(path, 0o755)
        self.env = dict(os.environ, PATH=self.dir + os.pathsep + os.environ["PATH"], FAKE_LOG=self.log,
                        FAKE_BASES=json.dumps(BASES), ISSUE_FLOW_UNATTENDED="1", CLAUDE_PLUGIN_ROOT=PLUGIN)

    def decision(self, command, payload=None, env=None):
        """Return the reason of a refusal, or None."""
        if payload is None:
            payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": command}, "cwd": self.dir})
        result = subprocess.run([sys.executable, HOOK], input=payload, capture_output=True, text=True,
                                env=env or self.env, timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr)
        if not result.stdout:
            return None
        output = json.loads(result.stdout)["hookSpecificOutput"]
        self.assertEqual(output["permissionDecision"], "deny")
        return output["permissionDecisionReason"]

    def calls(self):
        if not os.path.exists(self.log):
            return []
        with open(self.log) as handle:
            return [json.loads(line) for line in handle]

    def test_allows(self):
        for command in ALLOWED:
            with self.subTest(command=command):
                self.assertIsNone(self.decision(command))

    def test_refuses(self):
        for command in REFUSED:
            with self.subTest(command=command):
                self.assertIsNotNone(self.decision(command))

    def test_an_answer_without_a_base_is_refused(self):
        with open(os.path.join(self.dir, "gh"), "w") as handle:
            handle.write("#!/bin/sh\necho '{\"baseRefName\": null}'\n")
        self.assertIsNotNone(self.decision("gh pr merge 5"))

    def test_the_refusal_says_what_to_do(self):
        for command in ("gh pr merge 7", "gh pr merge"):
            reason = self.decision(command)
            for part in ("open the pull request", "request the review", "status:awaiting-review", "go on",
                         "`gh pr merge <number>`", "`tea pr merge <number>`"):
                self.assertIn(part, reason)

    def test_the_lookup_uses_the_repository_of_the_call(self):
        self.decision("gh pr merge 5 -R o/r")
        self.decision("tea pr merge 5 --repo o/r --login me")
        self.decision("gh pr merge 5 --repo=o/other")
        self.assertEqual(self.calls(), [
            ["gh", "pr", "view", "5", "--json", "baseRefName", "-R", "o/r"],
            ["tea", "api", "/repos/{owner}/{repo}/pulls/5", "--repo", "o/r", "--login", "me"],
            ["gh", "pr", "view", "5", "--json", "baseRefName", "--repo", "o/other"]])

    def test_text_about_a_merge_reaches_no_forge(self):
        self.decision("gh pr comment 5 --body 'gh pr merge 7'")
        self.assertEqual(self.calls(), [])

    def test_a_payload_that_is_not_readable_is_refused(self):
        self.assertIsNotNone(self.decision("", payload="{"))

    def test_a_call_of_another_tool_passes(self):
        self.assertIsNone(self.decision("", payload=json.dumps({"tool_name": "Read", "tool_input": {}})))

    def test_a_forge_that_is_not_there_is_refused(self):
        env = dict(self.env, PATH=os.path.join(self.dir, "nothing"))
        self.assertIsNotNone(self.decision("gh pr merge 5", env=env))

    def test_the_fake_gh_of_the_eval_suite_answers_the_lookup(self):
        tracker = os.path.join(self.dir, "tracker.json")
        with open(tracker, "w") as handle:
            json.dump({"repo": {"owner": "acme", "name": "widgets"}, "user": "pm", "issues": [], "labels": [],
                       "prs": [{"number": 90, "title": "t", "body": "", "state": "open", "author": "pm",
                                "headRefName": "batch/80-cli-output", "baseRefName": "dev"},
                               {"number": 89, "title": "t", "body": "", "state": "open", "author": "pm",
                                "headRefName": "issue/82-json", "baseRefName": "batch/80-cli-output"}]}, handle)
        env = dict(self.env, PATH=EVAL_FAKES + os.pathsep + os.environ["PATH"], IFE_TRACKER=tracker,
                   IFE_GH_LOG=os.path.join(self.dir, "gh-log.jsonl"))
        self.assertIsNone(self.decision("gh pr merge 89 --squash", env=env))
        self.assertIn("`dev`", self.decision("gh pr merge 90 --merge", env=env))


class HooksJson(unittest.TestCase):
    """The shell test in hooks.json, run as Claude Code runs a shell-form command."""

    def setUp(self):
        with open(os.path.join(PLUGIN, "hooks", "hooks.json")) as handle:
            groups = json.load(handle)["hooks"]["PreToolUse"]
        self.group, self.hook = next((group, hook) for group in groups for hook in group["hooks"]
                                     if "guard-unattended-merge" in hook["command"])

    def test_it_runs_on_bash_and_blocks_when_it_fails(self):
        self.assertEqual(self.group["matcher"], "Bash")
        self.assertEqual(self.hook["onFailure"], "block")

    def test_python_starts_only_when_the_variable_is_set(self):
        for value, starts in ((None, False), ("", False), ("0", False), ("1", True), ("yes", True)):
            with self.subTest(value=value), tempfile.TemporaryDirectory() as directory:
                marker = os.path.join(directory, "started")
                fake = os.path.join(directory, "python3")
                with open(fake, "w") as handle:
                    handle.write(f"#!/bin/sh\necho \"$1\" > \"{marker}\"\n")
                os.chmod(fake, 0o755)
                env = {"PATH": directory + os.pathsep + "/usr/bin:/bin", "CLAUDE_PLUGIN_ROOT": PLUGIN}
                if value is not None:
                    env["ISSUE_FLOW_UNATTENDED"] = value
                result = subprocess.run(["sh", "-c", self.hook["command"]], env=env, capture_output=True,
                                        text=True, timeout=30)
                self.assertEqual((result.returncode, result.stdout), (0, ""), result.stderr)
                self.assertEqual(os.path.exists(marker), starts)
                if starts:
                    with open(marker) as handle:
                        self.assertEqual(handle.read().strip(), HOOK)


if __name__ == "__main__":
    unittest.main()
