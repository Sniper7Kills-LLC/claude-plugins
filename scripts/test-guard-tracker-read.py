#!/usr/bin/env python3
"""Tests for issue-flow/hooks/guard-tracker-read.py."""

import importlib.util
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PLUGIN = os.path.join(ROOT, "issue-flow")
HOOK = os.path.join(PLUGIN, "hooks", "guard-tracker-read.py")

spec = importlib.util.spec_from_file_location("guard_tracker_read", HOOK)
guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)

REFUSED = [
    "gh issue view 5",
    "gh issue view 5 --comments",
    "gh pr view 5 -c",
    "gh pr view",
    "gh issue view 5 --json body",
    "gh issue view 5 --json number,title,body --jq .body",
    "gh issue view 5 --json=comments",
    "gh pr view 5 --json state,reviews,mergeable",
    "gh pr view 5 --json latestReviews",
    "gh issue view 5 --json \"$FIELDS\"",
    "gh -R o/r issue view 5",
    "gh issue -R o/r view 5",
    "gh issue list --json number,title,labels,body,comments",
    "gh issue ls --state all --json comments",
    "gh pr list --json number,body",
    "gh pr status --json body",
    "gh search issues foo --json number,body",
    "gh search prs foo --json body",
    "gh api repos/{owner}/{repo}/issues",
    "gh api repos/o/r/issues/5",
    "gh api /repos/o/r/issues/5/comments --paginate",
    "gh api 'repos/o/r/issues/5/comments?per_page=100'",
    "gh api repos/o/r/issues/comments/99 --jq .body",
    "gh api repos/o/r/issues/5/timeline",
    "gh api repos/o/r/pulls/5",
    "gh api repos/o/r/pulls/5/comments",
    "gh api repos/o/r/pulls/5/reviews",
    "gh api repos/o/r/pulls/5/reviews/7/comments",
    "gh api repos/$REPO/issues/$N",
    "gh api https://api.github.com/repos/o/r/issues/5",
    "gh api -X GET search/issues -f q=is:open",
    "gh api --method GET repos/o/r/issues -f state=open",
    "gh api graphql -f query='query { repository(owner:\"o\", name:\"r\") { issue(number: 5) { body } } }'",
    "tea api /repos/{owner}/{repo}/issues/5",
    "tea api '/repos/{owner}/{repo}/pulls?state=open&limit=50&page=1'",
    "tea api /repos/{owner}/{repo}/pulls/5 | cat",
    "tea api /repos/{owner}/{repo}/pulls/5 | jq .",
    "tea api /repos/{owner}/{repo}/pulls/5 | jq -r .body",
    "tea api /repos/{owner}/{repo}/pulls/5 | jq '{number, body}'",
    "tea api /repos/{owner}/{repo}/pulls/5 | jq '.[\"body\"]'",
    "tea api /repos/{owner}/{repo}/issues | jq '.[] | select(.number == 5)'",
    "tea api /repos/{owner}/{repo}/issues | jq '.[]'",
    "tea api /repos/{owner}/{repo}/issues | jq '.number, .'",
    "tea api /repos/{owner}/{repo}/issues | jq -f filter.jq",
    "tea issues 5",
    "tea issue 5 --comments",
    "tea i 5",
    "tea issues list --fields index,body",
    "tea issues --fields comments --output json",
    "tea comments 5",
    "tea comment 5",
    "tea comments list 5",
    "tea pulls 5",
    "tea pr 5",
    "tea pr list --fields index,body",
    "tea pulls review-comments 5",
    # Nothing in front of a call hides it.
    "rtk gh issue view 5",
    "rtk proxy gh issue view 5",
    "GH_TOKEN=x gh issue view 5",
    "env GH_PAGER=cat gh issue view 5",
    "timeout 30 gh issue view 5",
    "/opt/homebrew/bin/gh issue view 5",
    "cd /tmp/x && gh issue view 5",
    "git status; gh issue view 5",
    "true || gh issue view 5",
    "git log\ngh issue view 5",
    "gh issue view 5 | head -20",
    "echo 5 | xargs gh issue view",
    "echo 5 | xargs -I{} gh issue view {}",
    "(cd x && gh issue view 5)",
    "x=$(gh issue view 5); echo \"$x\"",
    "echo \"$(gh issue view 5 --json body --jq .body)\"",
    "echo `gh issue view 5`",
    "for n in 1 2; do gh issue view $n; done",
    "if gh issue view 5 >/dev/null; then echo y; fi",
    "bash -c 'gh issue view 5'",
    "sh -lc \"gh issue view 5\"",
    "eval 'gh issue view 5'",
    "bash <<'EOF'\ngh issue view 5\nEOF",
    "cat <<EOF\n$(gh issue view 5)\nEOF",
    "gh issue view 5 > /tmp/body.md",
    "gh issue view 5 2>&1",
    "gh \\\n  issue view 5",
    "gh issue comment 5 --body x && gh issue view 5",
    "gh api repos/o/r/issues/1 --jq '.\"body\"'",
    "gh api repos/o/r/issues/1 --jq '{\"body\"}'",
    "gh api repos/o/r/issues --jq '.[].\"body\"'",
    "gh api repos/o/r/issues/1 --jq error",
    "gh api repos/o/r/issues/1 --jq '\"x \\(.body)\"'",
    "gh api repos/o/r/issues/1 --jq '\"x \\(.)\"'",
    "gh api repos/o/r/issues --jq '[.[] | select(.number > 1)]'",
    "gh api repos/o/r/issues --jq '[error(.)] | length'",
    "gh api repos/o/r/issues --jq '.[] | .milestone'",
    "gh api repos/o/r/issues --jq '.[] | .pull_request'",
    "gh api repos/o/r/events --jq '.[].payload'",
    "gh api repos/o/r/issues/events",
    "watch -n 5 gh pr view 1",
    "seq 3 | parallel gh issue view {}",
    "function f { gh issue view 1; }",
    "cat <<'EOF' | bash\ngh issue view 5\nEOF",
    "gh api repositories/123/issues/5",
    "gh api repositories/123/pulls/5/comments",
    # In double quotes the shell keeps the backslash of `\\(`, and it expands `$F` before jq runs.
    r'''gh api repos/o/r/issues --jq ".[] | \"\(.number) \(.body)\""''',
    r'''gh api repos/o/r/issues --jq $'.[] | "\\(.body)"\'''',
    'gh api repos/o/r/issues/5 --jq "$F"',
    'gh api repos/o/r/issues/5 --jq "$(cat f.jq)"',
    "gh api repos/o/r/issues/5 --template '{{.number}}'",
    "gh api repos/o/r/issues/5 | grep state",
    "gh api repos/o/r/issues/5 | tee x.json | jq .number",
    "gh api repos/o/r/issues --jq '.[]' | jq .body",
    "tea api /repos/o/r/issues/5 | jq . --arg a null",
    "tea api /repos/o/r/issues/5 | jq -rf state",
    "tea api /repos/o/r/issues/5 | jq --rawfile a f '$a'",
    "gh issue view 5 --json comments --jq '.comments'",
    "gh issue view 5 --json comments --jq '.comments[-1].body'",
    "gh pr view 5 --json reviews --jq '.reviews[]'",
    "gh issue list --json number,body --jq '.[] | {number, body}'",
    "gh api repos/o/r/issues/5/timeline --jq '.[].comments'",
    "gh api repos/o/r/issues/5/timeline --jq '.[].comments[].body'",
    "gh api graphql -f query='{ repository(owner:\"o\", name:\"r\") { issue(number: 5) { number: body } } }' --jq .data.repository.issue.number",
    "gh api repos/o/r/pulls/$n/comments?x=.diff",
    # Other endpoints that return whole issues or pull requests.
    "gh api issues",
    "gh api user/issues",
    "gh api orgs/o/issues",
    "gh api repos/o/r/issues/5/parent",
    "gh api repos/o/r/issues/5/sub_issues",
    "gh api repos/o/r/issues/5/dependencies/blocked_by",
    "tea api /repos/{owner}/{repo}/issues/pinned",
    "tea api /repos/{owner}/{repo}/issues/5/blocks",
    "tea api /repos/{owner}/{repo}/pulls/main/issue/5-x",
    # Each way to name the repository, and the pull requests of a commit.
    "gh api repos/{owner}/{repo}/issues/5",
    "gh api repos/:owner/:repo/issues/5",
    "gh api repos/$REPO/issues/5",
    "gh api repos/\"$O\"/\"$R\"/issues/5",
    "gh api repos/${REPO%/*}/${REPO#*/}/issues/5",
    "gh api repos/$(gh repo view --json nameWithOwner --jq .nameWithOwner)/issues/5",
    "gh api https://api.github.com/repos/o/r/issues/5",
    "gh api https://ghe.example.com/api/v3/repos/o/r/issues/5",
    "gh api repos/o/r/commits/abc/pulls",
    "gh api repos/o/r//issues/5",
    "gh api repos/{owner}/{repo}/commits/$SHA/pulls",
    "gh api repos/$REPO/commits/release/1.0/pulls",
    # No exception for a file or a branch named `issues`: the shell has too many ways to write `..`.
    "gh api repos/o/r/contents/docs/issues",
    "gh api repos/o/r/git/refs/heads/issues/5",
    "gh api repos/o/r/contents/$'\\x2e\\x2e'/issues/5",
    "tea api repos/o/r/contents/.{.,}/issues/5",
    "gh api repos/${R:-${O}/a/b}/issues/5",
    "gh api repos/o/r/./issues/5",
    "gh api repos/./o/r/issues/5",
    "gh api repos/o/r/x/../issues/5",
    "gh api repos/o/r/./issues",
    "gh api repos/o/r/%2e/issues/5",
    "gh api repos/o/r/contents/../issues/5",
    "gh api repos/o/r/git/%2e%2e/issues/5",
    "gh api repos/o/r/contents/$P/issues/5",
    "gh api repos/o/r/contents//issues/5",
    "gh api repos/o/../contents/issues/5",
    "gh api repos/o/r/issues//5",
]

ALLOWED = [
    "gh issue view 5 --json number,title,state,labels",
    "gh issue view 5 --json createdAt,updatedAt,closedAt --jq .updatedAt",
    "gh pr view 5 --json state,reviewDecision,mergeable",
    "gh pr view 5 --json files,commits,statusCheckRollup,headRefOid",
    "gh pr view 5 --web",
    "gh issue view --help",
    "gh issue view 5 --json",
    "gh issue list",
    "gh issue list --state all --search 'updated:>=2026-01-01'",
    "gh issue list --search 'body in:body' --json number,title",
    "gh pr list --head issue/5-x --state open --json number --jq '.[].number'",
    "gh search issues body comments",
    "gh pr diff 5",
    "gh pr checks 5 --watch",
    "gh issue comment 5 --body-file /tmp/c.md",
    "gh issue comment 5 --body 'gh issue view 5'",
    "gh issue edit 5 --body-file /tmp/b.md",
    "gh issue edit 5 --add-label status:ready --remove-label status:blocked",
    "gh issue create --title t --body b",
    "gh issue close 5 --comment done",
    "gh pr create --draft --base dev --title t --body-file /tmp/b.md",
    "gh pr review 5 --comment --body x",
    "gh pr merge 5 --squash --subject s --body ''",
    "gh label list --json name",
    "gh repo view --json visibility",
    "gh run view 5 --log-failed",
    "gh api user",
    "gh api repos/o/r",
    "gh api repos/o/r/issues/5/labels",
    "gh api repos/o/r/issues/5/events",
    "gh api repos/o/r/pulls/5/files",
    "gh api repos/o/r/commits/abc/check-runs",
    "gh api repos/o/r/collaborators/kim/permission",
    "gh api repos/o/r/issues/5 --jq .state",
    "gh api repos/o/r/issues/5 --jq '{number, title, state, labels: [.labels[].name]}'",
    "gh api repos/o/r/issues/5 --silent",
    "gh api repos/o/r/issues --jq '.[] | \"#\\(.number) \\(.title)\"'",
    "gh api repos/o/r/issues --jq '.[] | [.number,.title] | @tsv'",
    "gh api repos/o/r/issues --jq '[.[] | select(.state==\"open\")] | length'",
    "gh api repos/o/r/issues --jq '.[] | select(.pull_request == null) | .number'",
    "gh api repos/o/r/issues/1 --jq '{n: .number, m: .milestone.title}'",
    "gh api repos/o/r/issues/5/comments -f body=hi",
    "gh api repos/o/r/issues/5 -X PATCH -f state=closed",
    "gh api -XPOST repos/o/r/issues/5/labels",
    "gh api repos/o/r/issues --input /tmp/x.json",
    "gh api graphql -f query='query { repository(owner:\"o\", name:\"r\") { pullRequest(number: 5) "
    "{ reviewThreads(first: 50) { nodes { id isResolved } } } } }'",
    "gh api graphql -f query='mutation { addComment(input: {subjectId: \"x\", body: \"y\"}) "
    "{ clientMutationId } }'",
    "tea api /user",
    "tea api /repos/{owner}/{repo}",
    "tea api -X POST /repos/{owner}/{repo}/issues/5/comments --data @/tmp/c.json",
    "tea api /repos/{owner}/{repo}/pulls --data @/tmp/p.json",
    "tea api /repos/{owner}/{repo}/pulls/5.diff",
    "tea api /repos/{owner}/{repo}/pulls/5 | jq '{number, state, mergeable, head: .head.ref}'",
    "tea api /repos/{owner}/{repo}/pulls/5 | jq -r .mergeable",
    "tea issues list --state open --output json --fields index,title,labels,assignees,updated",
    "tea issues",
    "tea issues edit 5 --add-labels status:ready",
    "tea issues create --title t --description d",
    "tea issues close 5",
    "tea comment 5 'a note'",
    "tea comments add 5 'a note'",
    "tea pr create --title t",
    "tea pr merge 5 --style squash",
    "tea pr list --fields index,title,state,mergeable",
    "tea pr edit 5 --ready",
    "python3 /p/scripts/trusted_text.py 5 --repo o/r --forge github",
    "python3 \"${CLAUDE_PLUGIN_ROOT}/scripts/trusted_text.py\" 5 --raw > /tmp/body.md",
    "git commit -m 'never run gh issue view 5'",
    "git commit -m \"docs: replace gh issue view with the script\"",
    "git commit -m \"$(cat <<'EOF'\nfix: the hook\n\ngh issue view 5 (no longer used)\nit's done\nEOF\n)\"",
    "cat > /tmp/note.md <<'EOF'\ngh issue view 5\n$(gh issue view 5)\nEOF",
    "grep -rn 'gh issue view' references/",
    "rtk git grep \"tea comments\"",
    "echo gh issue view",
    "ls # gh issue view 5",
    "command -v gh",
    "cat <<'EOF' | gh issue comment 5 --body-file -\ngh issue view 5\nEOF",
    "gh api repositories/123/issues/5/labels",
    # A mutation that the hook cannot read must pass.
    "gh api graphql -f query=\"$MUTATION\" -f id=x",
    "gh api graphql -F query=@resolve.graphql -f id=x",
    "gh api graphql -f query='{ search(query: \"in:body x\", type: ISSUE, first: 5) { nodes { ... on Issue { number } } } }'",
    "",
    r'''gh api repos/o/r/issues --jq ".[] | \"\(.number) \(.title)\""''',
    'gh api repos/o/r/issues --jq ".[] | select(.number == $N) | .title"',
    "gh api repos/o/r/issues --jq '.[]' | jq -r .number",
    "gh api repos/o/r/issues --paginate | jq -s 'map(.[].number)'",
    "tea api /repos/o/r/pulls | jq '.[] | select(.head.ref == $b) | .number' --arg b x",
    "tea api /repos/o/r/pulls/5 | rtk jq --indent 2 .number",
    "gh api repos/o/r/pulls/5/reviews --jq '.[] | {state, submitted_at}'",
    "gh api \"repos/o/r/pulls/$n.diff\"",
    "tea api /repos/{owner}/{repo}/pulls/$PR.diff",
    "tea api \"/repos/{owner}/{repo}/pulls/${PR}.patch\"",
    "gh issue view 5 --json comments --jq '.comments | length'",
    "gh issue view 5 --json state,comments --jq .state",
    "gh pr view 5 --json reviews --jq '.reviews[] | {state, login: .author.login, submittedAt}'",
    "gh issue list --json number,comments | jq '.[] | [.number, (.comments | length)]'",
    "gh issue view -h",
]

# Filters for one issue, a list or a search result. The hook must follow the text, not the words.
FILTERS_THAT_PRINT_TEXT = [
    ".", ".[]", ".[0]", ".[-1]", ".[1:3]", "..", ". as $x | $x", ".[] | .", "first", "last(.[])", ".items",
    ".body", ".[].body", ".body?", ".body[0:80]", '.["body"]', '. "body"', '."b\\u006fdy"', '.["bo" + "dy"]',
    ".body_text", ".issue.body", ".source.issue", ".payload.comment.body", ".payload.changes.body.from",
    ".pinned_comment", ".head.repo", ".milestone.description", ".reviews[0]",
    ".[] | tostring", ".[] | tojson", "tojson | fromjson | .number", "@json", '@base64 "\\(.body)"', '@text "\\(.)"',
    "map(.body)", "map(.)", "map({number, body})", ".[] | {number, text: .body}", '{"body"}', '{"a": {"b": .body}}',
    "{(.body): 1}", "{(.body): 1} | keys", "{title: .body} | .title", '{"title": .} | .title', "{number, b: .body | ascii_downcase}",
    "with_entries(select(.key == \"body\"))", "to_entries", "to_entries[] | .value", "to_entries | map(.value)",
    "del(.body)", "del(.title)", "getpath([\"body\"])", '"body" as $k | .[$k]', "[paths] as $p | getpath($p[0])",
    ".title = .body | .title", ".title |= . | .title", "{} | .[$x] = 1", ".body as $b | {} | .[$b] = 1 | tostring",
    '"\\(.body)"', '"\\(.number) \\(.)"', '"\\([.[].body] | join(","))"', '"\\("\\(.body)")"',
    ".number, .body", ".number // .body", ".body // empty", "(.number | tostring) + .body", "[.number, .body] | @tsv",
    "if .number == 1 then .body else 1 end", "if .number then 1 elif .title then . else 2 end", "if .draft then 1 end",
    "try .body catch 1", "try error(.) catch .", ".body as $b | .number as $b | $b", ".body as $b | (1 as $b | 2), $b",
    "reduce .[] as $i (\"\"; . + $i.body)", "reduce .[] as $i ({}; .[$i.body] = 1)", "reduce (1, 2) as $i ([., 0]; [.[1], $i.x])",
    "error", "error(.body)", "debug | .number", "debug(.body) | .number", "stderr | .number", "halt_error",
    "[debug(.body)] | length", "input", "[inputs]", "limit(1; .[])", "limit(1; .[].body)", "sort_by(.number)",
    "group_by(.state)", "min_by(.number)", "reverse", "unique_by(.title) | .[0]", "add", "pick(.body)", "pick(.[0])",
    ".[] | select(.number == 5)", "select(.body | test(\"x\"))", "walk(.)", "ascii_downcase", "splits(\"x\")",
    # The guard cannot follow these, so it refuses them.
    "", "$ENV", "$x", ".number | $x", "def f: .body; f", "def f: .number; f", "foreach .[] as $i (0; 1; $i)",
    ". as {body: $b} | $b", ".number # \\\n | .", ".number )", "(.number", '"\\(.number', "{number", ".number .. .", "frob",
]
FILTERS_THAT_PRINT_METADATA = [
    # The findings of the second criteria check.
    ".[] | {state, submitted_at}", "{number, state, closed_at, state_reason}", ".milestone.due_on",
    "sort_by(.updated_at) | reverse | .[] | .number", "map(.number) | sort", ".[].number | tostring",
    "[.[].labels[].name] | unique", '.[] | "\\(.number) \\([.labels[].name] | join(","))"',
    "map({number, title, state}) | reverse", ".merge_commit_sha", ".head.repo.full_name",
    # Other names, functions and forms.
    ".node_id", ".locked", ".draft, .mergeable", ".additions + .deletions", ".requested_reviewers[].login", ".closed_by.login",
    ".author_association", ".reactions[\"+1\"]", ".comments", ".milestone | {title, state, due_on}", ".milestone == null",
    ".items[] | {number, title}", ".total_count", '."state"', '.["state"]', ".[0][\"state\"]", ".[-1].updated_at",
    ".[0:5][] | .number", ".. | .number?", ".[]?.number", "length", "type", "keys", "has(\"pull_request\")", ".body | length",
    ".body == null", ".[] | select(.body | contains(\"x\")) | .number", ".[] | select(.pull_request | not) | .number",
    "[.[] | select(.state == \"open\" and (.labels | length) > 0)] | length", "limit(5; .[]) | .number", "first(.[]).number",
    "[.[].created_at | fromdateiso8601] | max | todate", ".[] | select(.updated_at < (now - 86400 * 7 | todate)) | .number",
    "group_by(.state) | map({(.[0].state): length}) | add", "group_by(.user.login)[] | \"\\(.[0].user.login) \\(length)\"",
    ".[] | [.number, (.assignee.login // \"none\")] | @csv", ".[] | [.number, .title] | join(\" \")",
    ".[] | . as $i | $i.labels[] | \"\\($i.number) \\(.name)\"", ".number as $n | .labels[] | [$n, .name] | @tsv",
    "map(.state) | group_by(.) | map([.[0], length])",
    ".[] | if .draft then \"d\" elif .merged_at then \"m\" else .state end", "try .number catch 0", "(.labels | map(.name) | index(\"x\")) != null",
    ".url | split(\"/\") | last | tonumber", ".title | ascii_downcase | gsub(\"\\\\s+\"; \"-\") | .[0:40]", "{number, user} | to_entries",
    "[.labels[] | {name, color}] | map(select(.name | startswith(\"status:\"))) | .[0].name", "pick(.number, .state)",
    ".[]|\"\\(.number): \\(if .pull_request then \"PR\" else \"issue\" end)\"", "del(.body) | .number", "(-.number)", "[]",
    "any(.labels[]; .name == \"x\")", "if type == \"array\" then .[].number else error(\"not a list\") end", "[inputs | .number]",
]


class Classification(unittest.TestCase):
    def test_refuses_each_command_that_prints_tracker_text(self):
        for command in REFUSED:
            with self.subTest(command=command):
                self.assertIsNotNone(guard.find_read(command))

    def test_refuses_each_filter_that_can_print_text(self):
        for expression in FILTERS_THAT_PRINT_TEXT:
            with self.subTest(expression=expression):
                self.assertIsNotNone(guard.find_read("gh api repos/o/r/issues/5 --jq " + shlex.quote(expression)))
                self.assertIsNotNone(guard.find_read("tea api /repos/o/r/issues/5 | jq " + shlex.quote(expression)))

    def test_allows_each_filter_that_prints_metadata_only(self):
        for expression in FILTERS_THAT_PRINT_METADATA:
            with self.subTest(expression=expression):
                self.assertIsNone(guard.find_read("gh api repos/o/r/issues/5 --jq " + shlex.quote(expression)))
                self.assertIsNone(guard.find_read("tea api /repos/o/r/issues/5 | jq " + shlex.quote(expression)))

    def test_refuses_a_filter_that_is_too_deep_to_follow(self):
        self.assertIsNotNone(guard.find_read("gh api repos/o/r/issues/5 --jq " + "[" * 5000 + "."))

    def test_allows_metadata_reads_writes_and_quoted_text(self):
        for command in ALLOWED:
            with self.subTest(command=command):
                self.assertIsNone(guard.find_read(command))


class RuleText(unittest.TestCase):
    """A command that the rules tell an agent to run must pass the hook."""

    FILES = ["references/forge.md", "skills/issue-flow/SKILL.md", "agents/issue-worker.md",
             "skills/issue-flow/references/collaboration.md", "skills/issue-flow/references/deploy.md",
             "skills/project-review/SKILL.md"]

    def text(self, path):
        with open(os.path.join(PLUGIN, path), encoding="utf-8") as handle:
            return handle.read()

    def test_every_command_in_the_forge_tables_passes(self):
        for row in self.text("references/forge.md").splitlines():
            if not row.startswith("| `forge."):
                continue
            for code in re.findall(r"`((?:gh|tea) [^`]*)`", row.replace("\\|", "\0")):
                with self.subTest(code=code):
                    self.assertIsNone(guard.find_read(re.sub(r"<[\w-]+>", "5", code.replace("\0", "|"))))

    def test_every_shell_block_passes(self):
        for path in self.FILES:
            for block in re.findall(r"^ *```bash\n(.*?)^ *```", self.text(path), re.M | re.S):
                with self.subTest(path=path, block=block[:80]):
                    self.assertIsNone(guard.find_read(block))

    def test_every_inline_command_passes(self):
        for path in ["skills/issue-flow/references/deploy.md", "skills/project-review/SKILL.md"]:
            prose = re.sub(r"^ *```.*?^ *```", "", self.text(path), flags=re.M | re.S)
            for code in re.findall(r"`([^`]+)`", prose):
                code = " ".join(code.split())
                if code.startswith(("gh ", "tea ")):
                    with self.subTest(path=path, code=code):
                        self.assertIsNone(guard.find_read(re.sub(r"<[^<>]+>", "5", code)))

    def test_the_worker_pull_request_lookup_passes(self):
        lines = [line for line in self.text("agents/issue-worker.md").splitlines() if "`tea api " in line]
        self.assertTrue(lines)
        for line in lines:
            for code in re.findall(r"`(tea api [^`]*)`", line):
                self.assertIsNone(guard.find_read(code), code)


class Hook(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = os.path.realpath(temporary.name)

    def make(self, path, text=""):
        path = os.path.join(self.root, path)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as handle:
            handle.write(text)
        return path

    def run_hook(self, command="gh issue view 5", cwd="repo", raw=None, env=None, tool="Bash"):
        payload = raw if raw is not None else json.dumps(
            {"tool_name": tool, "cwd": os.path.join(self.root, cwd), "tool_input": {"command": command}})
        environment = {name: value for name, value in os.environ.items() if name != "ISSUE_FLOW_READ_GUARD"}
        environment.update(env or {})
        done = subprocess.run([sys.executable, HOOK], input=payload, capture_output=True, text=True,
                              env=environment)
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout)["hookSpecificOutput"] if done.stdout else None

    def project(self):
        os.makedirs(os.path.join(self.root, "repo", ".git"))
        os.makedirs(os.path.join(self.root, "repo", "src", "deep"))
        self.make("repo/.issue-flow.json", "{}")

    def test_denies_and_names_the_script_and_the_raw_option(self):
        self.project()
        answer = self.run_hook()
        self.assertEqual(answer["permissionDecision"], "deny")
        reason = answer["permissionDecisionReason"]
        self.assertIn(os.path.join(PLUGIN, "scripts", "trusted_text.py"), reason)
        self.assertIn("--raw", reason)

    def test_the_refusal_does_not_tell_how_to_turn_the_check_off(self):
        self.project()
        reason = self.run_hook()["permissionDecisionReason"]
        self.assertNotIn("ISSUE_FLOW_READ_GUARD", reason)
        self.assertNotIn("settings.json", reason)
        self.assertIn("README", reason)

    def test_denies_from_a_subdirectory(self):
        self.project()
        self.assertIsNotNone(self.run_hook(cwd="repo/src/deep"))

    def test_denies_in_a_linked_worktree_without_its_own_file(self):
        # `.issue-flow.json` can be untracked, so a worktree does not get a copy.
        self.project()
        self.make("repo/.git/worktrees/w/commondir", "../..\n")
        self.make("elsewhere/w/.git", f"gitdir: {self.root}/repo/.git/worktrees/w\n")
        self.assertIsNotNone(self.run_hook(cwd="elsewhere/w"))

    def test_does_nothing_without_the_file(self):
        os.makedirs(os.path.join(self.root, "repo", ".git"))
        self.assertIsNone(self.run_hook())

    def test_does_not_look_above_the_git_root(self):
        self.make(".issue-flow.json", "{}")
        os.makedirs(os.path.join(self.root, "repo", ".git"))
        self.assertIsNone(self.run_hook())

    def test_off(self):
        self.project()
        self.assertIsNone(self.run_hook(env={"ISSUE_FLOW_READ_GUARD": "off"}))

    def test_any_other_value_denies(self):
        self.project()
        self.assertIsNotNone(self.run_hook(env={"ISSUE_FLOW_READ_GUARD": "ask"}))

    def test_an_internal_fault_allows_the_call(self):
        self.project()
        for raw in ("not json", "[]", '{"tool_name": "Bash"}',
                    '{"tool_name": "Bash", "tool_input": {"command": 7}, "cwd": 7}'):
            with self.subTest(raw=raw):
                self.assertIsNone(self.run_hook(raw=raw))
        self.assertIsNone(self.run_hook(command="bash -c '" * 1 + "(" * 5000))

    def test_ignores_other_tools(self):
        self.project()
        self.assertIsNone(self.run_hook(tool="Monitor"))

    def test_hooks_json_runs_the_guard_on_bash(self):
        with open(os.path.join(PLUGIN, "hooks", "hooks.json")) as handle:
            entries = json.load(handle)["hooks"]["PreToolUse"]
        timeouts = {hook["command"]: hook.get("timeout") for entry in entries
                    if entry["matcher"] == "Bash" for hook in entry["hooks"]}
        guard = 'python3 "${CLAUDE_PLUGIN_ROOT}/hooks/guard-tracker-read.py"'
        self.assertIn(guard, timeouts)
        # A PreToolUse hook that times out does not block the call.
        self.assertEqual(timeouts[guard], 10)


if __name__ == "__main__":
    unittest.main()
