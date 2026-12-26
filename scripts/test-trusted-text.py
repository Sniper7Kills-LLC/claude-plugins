#!/usr/bin/env python3
"""Tests for issue-flow/scripts/trusted_text.py, with a fake `gh` and `tea`."""

import contextlib
import glob
import importlib.util
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(ROOT, "issue-flow", "scripts", "trusted_text.py")

spec = importlib.util.spec_from_file_location("trusted_text", SCRIPT)
tt = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tt)

ACCEPTED_AT = "2026-11-02T10:00:00Z"
BEFORE = "2026-11-01T10:00:00Z"
AFTER = "2026-11-03T10:00:00Z"
LATER = "2026-11-04T10:00:00Z"
PERMISSIONS = {"boss": "admin", "kim": "write", "lee": "maintain", "tri": "triage",
               "out": "read", "nobody": "none", "gitowner": "owner"}


def issue(author="out", labels=("status:ready",), body="Do the thing.", number=5, pr=False):
    path = "pull" if pr else "issues"
    return {"number": number, "title": "A title", "body": body, "state": "open",
            "user": None if author is None else {"login": author},
            "labels": [{"name": name} for name in labels],
            "html_url": f"https://github.com/acme/widgets/{path}/{number}"}


def comment(author, body, number=1):
    return {"id": number, "user": {"login": author}, "body": body,
            "html_url": f"https://github.com/acme/widgets/issues/5#issuecomment-{number}"}


def labeled(actor, at, name="status:ready", event="labeled"):
    return {"id": hash((actor, at, name, event)), "event": event, "actor": {"login": actor},
            "label": {"name": name}, "created_at": at}


class Fake:
    """Answer the `gh api` and `tea api` calls from one dictionary of responses."""

    def __init__(self, item, comments=(), events=(labeled("boss", ACCEPTED_AT),), edits=(),
                 reviews=(), review_comments=(), graphql=None, permissions=PERMISSIONS):
        self.item, self.comments, self.events = item, list(comments), list(events)
        self.reviews, self.review_comments = list(reviews), list(review_comments)
        self.permissions = permissions
        self.teams = {"message": "repo is not owned by an organization"}
        self.graphql = graphql if graphql is not None else {"data": {"repository": {"issueOrPullRequest": {
            "lastEditedAt": None, "editor": None,
            "userContentEdits": {"pageInfo": {"hasNextPage": False},
                                 "nodes": [{"editedAt": at, "editor": who and {"login": who}}
                                           for who, at in edits]}}}}}
        self.calls = []

    def __call__(self, args):
        self.calls.append(args)
        if "graphql" in args:
            if self.graphql == "fail":
                return 1, "", "boom"
            if isinstance(self.graphql, list):  # One answer for each page of the edit history.
                return 0, json.dumps(self.graphql[sum("graphql" in call for call in self.calls) - 1]), ""
            return 0, json.dumps(self.graphql), ""
        path, _, query = args[-1].partition("?")
        page = int((re.search(r"page=(\d+)$", query) or [0, 1])[1])
        match = re.search(r"/collaborators/([^/]+)/permission$", path)
        if match:
            login = match[1]
            if login not in self.permissions:
                # `tea api` exits 0 on an API error and `gh api` exits 1.
                return (0 if args[0] == "tea" else 1), '{"message":"Not Found"}', "HTTP 404"
            return 0, json.dumps({"permission": self.permissions[login]}), ""
        for suffix, rows in (("/issues/5/comments", self.comments), ("/issues/5/events", self.events),
                             ("/issues/5/timeline", self.events), ("/pulls/5/reviews", self.reviews),
                             ("/pulls/5/comments", self.review_comments),
                             ("/pulls/5/reviews/7/comments", self.review_comments)):
            if path.endswith(suffix):
                if rows == ["fail"]:
                    return 1, "", "boom"
                # The Gitea timeline sends `null` for an empty page.
                empty = None if suffix.endswith("timeline") else []
                return 0, json.dumps(rows if page == 1 else empty), ""
        if path.endswith("/teams"):
            return 0, json.dumps(self.teams), ""
        if path.endswith("/issues/5"):
            return 0, json.dumps(self.item), ""
        return 1, "", f"unexpected {path}"


def read(fake, forge="github"):
    return tt.Reader(forge, run=fake).read(5)


class Permissions(unittest.TestCase):
    def test_write_access_is_write_maintain_and_admin_only(self):
        reader = tt.Reader("github", run=Fake(issue()))
        allowed = {login for login in PERMISSIONS if reader.can_write(login)}
        self.assertEqual(allowed, {"boss", "kim", "lee"})

    def test_gitea_owner_has_write_access(self):
        self.assertTrue(tt.Reader("gitea", run=Fake(issue())).can_write("gitowner"))

    def test_unknown_login_has_no_write_access_on_both_forges(self):
        for forge in ("github", "gitea"):
            self.assertFalse(tt.Reader(forge, run=Fake(issue())).can_write("ghosty"))

    def test_deleted_account_has_no_write_access_and_needs_no_lookup(self):
        fake = Fake(issue(), permissions={"ghost": "admin", "Ghost": "admin"})
        reader = tt.Reader("github", run=fake)
        self.assertFalse(any(reader.can_write(login) for login in (None, "", "ghost", "Ghost")))
        self.assertEqual(fake.calls, [])

    def test_bot_login_is_encoded_and_failed_lookup_is_no_access(self):
        fake = Fake(issue())
        self.assertFalse(tt.Reader("github", run=fake).can_write("ci[bot]"))
        self.assertIn("ci%5Bbot%5D", fake.calls[0][-1])

    def test_garbage_response_is_no_access(self):
        for out in ("", "not json", "[]", "null", '{"permission": null}'):
            self.assertFalse(tt.Reader("github", run=lambda args, out=out: (0, out, "")).can_write("kim"))

    def test_missing_program_is_no_access(self):
        self.assertEqual(tt.run_command(["no-such-program-here"])[0], 127)

    def test_each_login_is_looked_up_once(self):
        fake = Fake(issue("kim"), comments=[comment("kim", "a", 1), comment("kim", "b", 2)])
        read(fake)
        self.assertEqual(sum("permission" in call[-1] for call in fake.calls), 1)


class Comments(unittest.TestCase):
    def test_outside_finding_comment_is_held_back_with_author_and_url(self):
        fake = Fake(issue("boss"), comments=[comment("kim", "finding: keep me", 1),
                                             comment("out", "finding: drop me", 2)])
        result = read(fake)
        self.assertEqual([c["body"] for c in result["comments"]], ["finding: keep me"])
        self.assertEqual(result["heldBack"], [{"author": "out", "kind": "comment",
                         "url": "https://github.com/acme/widgets/issues/5#issuecomment-2"}])
        self.assertNotIn("drop me", json.dumps(result))

    def test_pull_request_reviews_and_line_comments_are_filtered(self):
        fake = Fake(issue("boss", pr=True),
                    reviews=[{"id": 7, "user": {"login": "kim"}, "body": "", "state": "CHANGES_REQUESTED"},
                             {"id": 8, "user": {"login": "out"}, "body": "drop me", "state": "COMMENTED"}],
                    review_comments=[{"id": 9, "user": {"login": "kim"}, "body": "line", "path": "a.py"},
                                     {"id": 10, "user": {"login": "out"}, "body": "drop me too"}])
        result = read(fake)
        self.assertEqual([c["kind"] for c in result["comments"]], ["review", "review-comment"])
        self.assertEqual(result["comments"][0]["state"], "CHANGES_REQUESTED")
        self.assertEqual(len(result["heldBack"]), 2)
        self.assertNotIn("drop me", json.dumps(result))

    def test_gitea_reads_the_line_comments_of_each_review(self):
        fake = Fake(issue("boss", pr=True), reviews=[{"id": 7, "user": {"login": "kim"}, "body": "ok"}],
                    review_comments=[{"id": 9, "user": {"login": "kim"}, "body": "line"}])
        self.assertEqual([c["body"] for c in read(fake, "gitea")["comments"]], ["ok", "line"])

    def test_the_line_of_a_gitea_line_comment_comes_from_position(self):
        # Gitea names the line `position`. On GitHub, `position` is an offset in the diff.
        row = {"id": 9, "user": {"login": "boss"}, "body": "line", "path": "a.py", "position": 12}
        for forge, line in (("gitea", 12), ("github", None)):
            with self.subTest(forge=forge):
                fake = Fake(issue("boss", pr=True), reviews=[{"id": 7, "user": {"login": "boss"}, "body": "ok"}],
                            review_comments=[row])
                self.assertEqual(read(fake, forge)["comments"][-1].get("line"), line)

    def test_a_failed_comment_read_fails_the_whole_read(self):
        with self.assertRaises(tt.ReadError):
            read(Fake(issue("boss"), comments=["fail"]))


class Acceptance(unittest.TestCase):
    def test_writer_issue_needs_no_label_and_no_event_read(self):
        fake = Fake(issue("kim", labels=(), body="<!-- mine -->"))
        result = read(fake)
        self.assertTrue(result["accepted"])
        self.assertEqual(result["body"], "<!-- mine -->")
        self.assertFalse(any("events" in c[-1] or "graphql" in c for c in fake.calls))

    def test_outside_issue_without_status_label_is_held_back(self):
        result = read(Fake(issue(labels=())))
        self.assertFalse(result["accepted"])
        self.assertEqual((result["title"], result["body"]), (None, None))
        self.assertEqual(result["heldBack"][0], {"author": "out", "kind": "body",
                         "url": "https://github.com/acme/widgets/issues/5"})

    def test_deleted_author_is_outside(self):
        self.assertFalse(read(Fake(issue(None, labels=())))["accepted"])

    def test_label_from_a_writer_accepts_the_issue(self):
        result = read(Fake(issue()))
        self.assertTrue(result["accepted"])
        self.assertEqual(result["body"], "Do the thing.")

    def test_label_from_a_person_without_write_access_does_not_accept(self):
        for actor in ("out", "tri"):
            self.assertFalse(read(Fake(issue(), events=[labeled(actor, ACCEPTED_AT)]))["accepted"])

    def test_edit_before_the_label_is_accepted(self):
        self.assertTrue(read(Fake(issue(), edits=[("out", BEFORE)]))["accepted"])

    def test_edit_after_the_label_by_the_author_is_not_accepted(self):
        for who in ("out", None):
            result = read(Fake(issue(), edits=[(who, AFTER), ("out", BEFORE)]))
            self.assertFalse(result["accepted"])
            self.assertIsNone(result["body"])
            self.assertIn("edited", result["reason"])

    def test_a_later_writer_edit_does_not_hide_an_outside_edit(self):
        self.assertFalse(read(Fake(issue(), edits=[("kim", LATER), ("out", AFTER)]))["accepted"])

    def test_edit_after_the_label_by_a_writer_is_accepted(self):
        self.assertTrue(read(Fake(issue(), edits=[("kim", AFTER)]))["accepted"])

    def test_title_rename_after_the_label_is_not_accepted(self):
        rename = {"id": 1, "event": "renamed", "actor": {"login": "out"}, "created_at": AFTER}
        self.assertFalse(read(Fake(issue(), events=[labeled("boss", ACCEPTED_AT), rename]))["accepted"])

    def test_a_status_swap_by_the_loop_keeps_the_first_acceptance(self):
        events = [labeled("boss", ACCEPTED_AT),
                  labeled("boss", AFTER, "status:ready", "unlabeled"), labeled("boss", AFTER, "status:in-progress"),
                  labeled("boss", LATER, "status:in-progress", "unlabeled"), labeled("boss", LATER)]
        fake = Fake(issue(), events=events, edits=[("out", "2026-11-02T12:00:00Z")])
        self.assertFalse(read(fake)["accepted"])

    def test_a_status_swap_over_two_seconds_is_not_a_new_acceptance(self):
        events = [labeled("boss", ACCEPTED_AT),
                  labeled("boss", AFTER, event="unlabeled"), labeled("boss", AFTER, "status:blocked"),
                  labeled("boss", "2026-11-04T10:00:00Z", "status:blocked", "unlabeled"),
                  labeled("boss", "2026-11-04T10:00:01Z")]
        self.assertFalse(read(Fake(issue(), events=events, edits=[("out", AFTER)]))["accepted"])

    def test_removing_and_adding_the_label_accepts_an_edited_issue_again(self):
        events = [labeled("boss", ACCEPTED_AT), labeled("boss", AFTER, event="unlabeled"), labeled("boss", LATER)]
        self.assertTrue(read(Fake(issue(), events=events, edits=[("out", AFTER)]))["accepted"])

    def test_a_first_label_that_replaces_another_status_accepts(self):
        events = [labeled("boss", BEFORE, "status:needs-feedback"),
                  labeled("boss", ACCEPTED_AT, "status:needs-feedback", "unlabeled"), labeled("boss", ACCEPTED_AT)]
        self.assertTrue(read(Fake(issue(), events=events))["accepted"])

    def test_every_failed_history_read_is_not_accepted(self):
        graphql_error = {"errors": [{"message": "no"}], "data": None}
        too_many = {"data": {"repository": {"issueOrPullRequest": {"userContentEdits": {
            "pageInfo": {"hasNextPage": True}, "nodes": []}}}}}
        for fake in (Fake(issue(), events=["fail"]), Fake(issue(), events=[]),
                     Fake(issue(), graphql="fail"), Fake(issue(), graphql=graphql_error),
                     Fake(issue(), graphql=too_many)):
            self.assertFalse(read(fake)["accepted"])

    def test_gitea_times_with_an_offset_compare_as_times(self):
        events = [{"type": "label", "body": "1", "created_at": "2026-11-02T12:00:00+02:00",
                   "user": {"login": "boss"}, "label": {"name": "status:ready"}},
                  {"type": "change_title", "created_at": "2026-11-02T11:00:00Z", "user": {"login": "out"}}]
        self.assertFalse(read(Fake(issue(), events=events), "gitea")["accepted"])

    def test_gitea_reads_labels_and_renames_from_the_timeline(self):
        def timeline(kind, at, body="1", who="boss"):
            return {"id": at + kind, "type": kind, "body": body, "created_at": at,
                    "user": {"login": who}, "label": {"name": "status:ready"}}
        fake = Fake(issue(), events=[timeline("label", ACCEPTED_AT)])
        self.assertTrue(read(fake, "gitea")["accepted"])
        self.assertFalse(any("graphql" in c for c in fake.calls))
        renamed = [timeline("label", ACCEPTED_AT), timeline("change_title", AFTER, "", "out")]
        self.assertFalse(read(Fake(issue(), events=renamed), "gitea")["accepted"])
        removed = [timeline("label", ACCEPTED_AT, "")]
        self.assertFalse(read(Fake(issue(), events=removed), "gitea")["accepted"])

    def test_gitea_outside_pull_request_is_never_accepted(self):
        # A page that has line comments only is `null`, so a later rename can be missed.
        events = [{"type": "label", "body": "1", "created_at": ACCEPTED_AT,
                   "user": {"login": "boss"}, "label": {"name": "status:ready"}}]
        result = read(Fake(issue(pr=True), events=events), "gitea")
        self.assertFalse(result["accepted"])
        self.assertIsNone(result["body"])
        self.assertIn("pull request", result["reason"])

    def test_gitea_refusal_of_a_permission_lookup_shows_the_server_message(self):
        # Gitea 1.25.3 sends this to a caller who is not an administrator, and `tea api` exits 0.
        refusal = json.dumps({"message": "Only admins can query all permissions", "url": "u"})
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            self.assertFalse(tt.Reader("gitea", run=lambda args: (0, refusal, "")).can_write("boss"))
        self.assertIn("Only admins can query all permissions", stderr.getvalue())


def message(text):
    """An API error body. `tea api` prints it and exits 0."""
    return json.dumps({"message": text, "url": "http://gitea.example/api/swagger"})


REFUSED = message("Only admins can query all permissions, repo admins can query all repo permissions, "
                  "collaborators can query only their own")
USER_OWNED = message("repo is not owned by an organization")


class WriteCollaborator(unittest.TestCase):
    """A Gitea token that is not an administrator token. The bodies are those of Gitea 1.25.3."""

    def reader(self, teams=USER_OWNED, assignees=None, permission=REFUSED, forge="gitea"):
        if assignees is None:
            assignees = json.dumps([{"login": "Owner"}, {"login": "writer"}])
        self.calls = []

        def run(args):
            path = args[-1].partition("?")[0]
            self.calls.append(path)
            if path.endswith("/permission"):
                return 0, permission, ""
            if path == "/user":
                return 0, json.dumps({"login": "someone-else"}), ""
            return 0, {"teams": teams, "assignees": assignees}[path.rsplit("/", 1)[1]], ""

        return tt.Reader(forge, run=run)

    def test_the_assignees_list_gives_write_access_after_a_refusal(self):
        reader = self.reader()
        self.assertEqual([reader.can_write(who) for who in ("owner", "writer", "reader", "outsider")],
                         [True, True, False, False])
        self.assertEqual(reader.lookups, dict.fromkeys(("owner", "writer", "reader", "outsider"), "assignees list"))
        self.assertEqual(sum(path.endswith("/assignees") for path in self.calls), 1)

    def test_the_list_is_not_used_for_an_organization_repository(self):
        # Gitea also lists a team that can only read pull requests.
        for teams in (json.dumps([{"name": "Owners"}]), "[]", message("Not Found"), "not json"):
            reader = self.reader(teams=teams)
            self.assertFalse(reader.can_write("writer"))
            self.assertFalse(any(path.endswith("/assignees") for path in self.calls))

    def test_a_refusal_of_both_lookups_is_no_access(self):
        for assignees in (message("user should have any permission to read repository"), "null", "", "[1]"):
            reader = self.reader(assignees=assignees)
            self.assertFalse(reader.can_write("writer"))
            self.assertEqual(reader.lookups, {})

    def test_the_list_is_not_read_when_the_permission_endpoint_answers(self):
        for permission in (json.dumps({"permission": "read"}), message("user does not exist [uid: 0, name: x]")):
            reader = self.reader(permission=permission)
            self.assertFalse(reader.can_write("writer"))
            self.assertEqual([path.rsplit("/", 1)[1] for path in self.calls], ["permission", "user"])

    def test_github_has_no_second_lookup(self):
        self.assertFalse(self.reader(forge="github").can_write("writer"))
        self.assertEqual(len(self.calls), 1)

    def test_the_output_says_which_lookup_gave_each_permission(self):
        def run(args):
            path = args[-1].partition("?")[0]
            if path.endswith("/permission"):
                return 0, REFUSED, ""
            if path.endswith("/teams"):
                return 0, USER_OWNED, ""
            if path.endswith("/assignees"):
                return 0, json.dumps([{"login": "kim"}]), ""
            return 0, json.dumps([] if path.endswith("/comments") else issue("kim")), ""

        result = tt.Reader("gitea", run=run).read(5)
        self.assertEqual((result["accepted"], result["permission"]), (True, "write"))
        self.assertEqual(result["lookups"], {"kim": "assignees list"})
        self.assertEqual(read(Fake(issue("kim")))["lookups"], {"kim": "permission endpoint"})


class OwnLogin(unittest.TestCase):
    """The login of the token. The bodies are those of Gitea 1.25.3."""

    TEAMS = json.dumps([{"name": "Owners", "permission": "owner"}])

    def reader(self, rights, permission=None, login="Kim", forge="gitea"):
        """`rights` is the `permissions` object of the repository, or a whole body."""
        permission = permission or json.dumps({"permission": "read"})
        body = rights if isinstance(rights, str) else json.dumps({"name": "gears", "permissions": rights})
        self.calls = []

        def run(args):
            path = args[-1].partition("?")[0]
            self.calls.append(path)
            if path.endswith("/permission"):
                return 0, permission, ""
            if path == "/user":
                return 0, json.dumps({"id": 3, "login": login}), ""
            if path == "/repos/{owner}/{repo}":
                return 0, body, ""
            if path.endswith("/teams"):
                return 0, self.TEAMS, ""
            return 1, "", f"unexpected {path}"

        return tt.Reader(forge, run=run)

    def test_push_access_of_a_team_is_write_access_for_the_own_login(self):
        for permission in (None, REFUSED):
            reader = self.reader({"admin": False, "push": True, "pull": True}, permission=permission)
            self.assertTrue(reader.can_write("kim"))
            self.assertEqual(reader.permissions["kim"], "write")
            self.assertEqual(reader.lookups["kim"], "repository permissions of the token")

    def test_admin_access_is_reported_as_admin(self):
        reader = self.reader({"admin": True, "push": True, "pull": True})
        self.assertEqual(reader.permission("kim"), "admin")

    def test_no_push_access_is_no_write_access(self):
        # A team with write access to issues only, or with read access.
        reader = self.reader({"admin": False, "push": False, "pull": True})
        self.assertFalse(reader.can_write("kim"))

    def test_no_other_login_gets_the_access_of_the_token(self):
        reader = self.reader({"admin": True, "push": True, "pull": True})
        self.assertFalse(reader.can_write("lee"))
        self.assertNotIn("/repos/{owner}/{repo}", self.calls)

    def test_a_failed_lookup_of_the_own_access_is_no_write_access(self):
        for body in (message("Not Found"), "null", "", json.dumps({"permissions": None}),
                     json.dumps({"permissions": {"push": "true"}})):
            self.assertFalse(self.reader(body).can_write("kim"))
        self.assertFalse(self.reader({"push": True}, login=None).can_write("kim"))

    def test_the_own_issue_of_a_team_writer_is_accepted(self):
        def run(args):
            path = args[-1].partition("?")[0]
            answers = {"/user": {"login": "kim"}, "/repos/{owner}/{repo}": {"permissions": {"push": True}},
                       "/repos/{owner}/{repo}/issues/5": issue("kim", labels=()),
                       "/repos/{owner}/{repo}/issues/5/comments": []}
            return 0, json.dumps(answers.get(path, {"permission": "read"})), ""

        result = tt.Reader("gitea", run=run).read(5)
        self.assertEqual((result["accepted"], result["permission"]), (True, "write"))

    def test_github_reads_neither_the_token_login_nor_the_repository(self):
        reader = self.reader({"push": True}, forge="github")
        self.assertFalse(reader.can_write("kim"))
        self.assertEqual(len(self.calls), 1)


def edit_page(editors, cursor=None):
    nodes = [{"editedAt": BEFORE, "editor": who and {"login": who}} for who in editors]
    return {"data": {"repository": {"issueOrPullRequest": {
        "lastEditedAt": None, "editor": None,
        "userContentEdits": {"pageInfo": {"hasNextPage": cursor is not None, "endCursor": cursor},
                             "nodes": nodes}}}}}


class Raw(unittest.TestCase):
    BODY = "<!-- issue-flow:begin @me -->\r\nold\n<!-- issue-flow:end @me -->\n\u200b"

    def raw(self, fake, forge="github"):
        return tt.Reader(forge, run=fake).raw(5)

    def test_gives_the_body_with_no_cleaning(self):
        fake = Fake(issue("kim", body=self.BODY), edits=[("boss", BEFORE)])
        self.assertEqual(self.raw(fake), self.BODY)

    def test_stops_when_the_author_has_no_write_access_even_when_accepted(self):
        with self.assertRaisesRegex(tt.ReadError, "out"):
            self.raw(Fake(issue("out")))

    def test_stops_when_an_editor_has_no_write_access(self):
        for editor in ("out", "tri", None):
            with self.subTest(editor=editor), self.assertRaisesRegex(tt.ReadError, "edited"):
                self.raw(Fake(issue("kim"), edits=[("boss", BEFORE), (editor, AFTER)]))

    def test_reads_each_page_of_a_long_edit_history(self):
        fake = Fake(issue("kim"), graphql=[edit_page(["kim"], "c1"), edit_page(["out"])])
        with self.assertRaisesRegex(tt.ReadError, "out"):
            self.raw(fake)
        self.assertIn("after=c1", [arg for call in fake.calls for arg in call])

    def test_stops_when_the_edit_history_is_not_readable(self):
        for graphql in ("fail", {"errors": ["no"]}, {}):
            with self.subTest(graphql=graphql), self.assertRaises(tt.ReadError):
                self.raw(Fake(issue("kim"), graphql=graphql))

    def test_gitea_gives_the_body_of_a_writer_in_a_repository_of_a_user(self):
        fake = Fake(issue("kim", body=self.BODY))
        self.assertEqual(self.raw(fake, "gitea"), self.BODY)
        self.assertFalse(any("graphql" in call for call in fake.calls))

    def test_gitea_stops_for_an_outside_author(self):
        with self.assertRaisesRegex(tt.ReadError, "out"):
            self.raw(Fake(issue("out")), "gitea")

    def test_gitea_organization_stops_when_a_team_can_edit_bodies_without_code_write(self):
        def team(issues, code, permission="read", pulls="read"):
            return {"name": "t", "permission": permission,
                    "units_map": {"repo.issues": issues, "repo.code": code, "repo.pulls": pulls}}
        fake = Fake(issue("kim", body=self.BODY))
        fake.teams = [team("write", "write"), team("read", "none"), team("admin", "admin", "admin")]
        self.assertEqual(self.raw(fake, "gitea"), self.BODY)
        fake.teams = [team("write", "read")]
        with self.assertRaisesRegex(tt.ReadError, "team"):
            self.raw(fake, "gitea")
        for teams in ({"message": "Not Found"}, [{"name": "t"}]):
            fake.teams = teams
            with self.subTest(teams=teams), self.assertRaises(tt.ReadError):
                self.raw(fake, "gitea")

    def test_the_command_prints_the_body_only(self):
        fake = Fake(issue("kim", body=self.BODY))
        out = io.StringIO()
        with mock.patch.object(tt.Reader.__init__, "__defaults__", (None, None, fake, ())), \
                mock.patch.object(tt, "github_host", return_value=(None, set())), \
                contextlib.redirect_stdout(out):
            self.assertEqual(tt.main(["5", "--raw"]), 0)
        self.assertEqual(out.getvalue(), self.BODY)

    def test_the_command_prints_nothing_when_it_stops(self):
        fake = Fake(issue("out"))
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(tt.Reader.__init__, "__defaults__", (None, None, fake, ())), \
                mock.patch.object(tt, "github_host", return_value=(None, set())), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            self.assertEqual(tt.main(["5", "--raw"]), 1)
        self.assertEqual(out.getvalue(), "")
        self.assertIn("--raw", err.getvalue())


class Sanitize(unittest.TestCase):
    def test_accepted_outside_issue_has_no_html_comments_or_invisible_characters(self):
        hidden = "".join(chr(c) for c in (0x200B, 0x202E, 0x2066, 0xE0041, 0xFE0F, 0xE0101, 0x3164, 0x07))
        body = f"Keep{hidden} this.\n<!-- hidden\nlines -->\n\tAnd<!\u200b-- x --> this.\n<!-- never closed"
        item = issue(body=body)
        item["title"] = f"Ti{hidden}tle<!-- t -->"
        result = read(Fake(item))
        self.assertEqual(result["body"], "Keep this.\n\n\tAnd this.\n")
        self.assertEqual(result["title"], "Title")

    def test_nested_comment_markers_leave_no_comment(self):
        self.assertNotIn("<!--", tt.clean("a <!<!-- -->-- b --> c"))


class Command(unittest.TestCase):
    def run_cli(self, script, *args):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "gh")
            with open(path, "w") as handle:
                handle.write(f"#!{sys.executable}\nimport sys, json\n{script}\n")
            os.chmod(path, 0o755)
            env = dict(os.environ, PATH=folder + os.pathsep + os.environ["PATH"])
            return subprocess.run([sys.executable, SCRIPT, *args], capture_output=True, text=True, env=env)

    def test_prints_json_for_one_issue(self):
        script = ("p = sys.argv[-1]\n"
                  "if p.endswith('permission'): print(json.dumps({'permission': 'write'}))\n"
                  "elif 'comments' in p: print('[]')\n"
                  f"else: print({json.dumps(issue('kim'))!r})")
        done = self.run_cli(script, "5", "--repo", "acme/widgets")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertTrue(json.loads(done.stdout)["accepted"])

    def test_a_failed_issue_read_exits_1_and_prints_no_json(self):
        done = self.run_cli("sys.exit(1)", "5")
        self.assertEqual((done.returncode, done.stdout), (1, ""))

    def test_a_failed_read_through_gh_names_the_forge_option(self):
        done = self.run_cli("sys.stderr.write('unable to expand placeholder in path'); sys.exit(1)", "5")
        self.assertEqual((done.returncode, done.stdout), (1, ""))
        self.assertIn("--forge gitea", done.stderr)


def git_remotes(*urls):
    """The output of `git remote -v` for these URLs."""
    return "".join(f"r{i}\t{url} ({way})\n" for i, url in enumerate(urls) for way in ("fetch", "push"))


class GithubHost(unittest.TestCase):
    """The host of the repository, from the Git remotes. `gh api` does not read it from the checkout."""

    def host(self, *urls, repo="acme/widgets", ssh=None, logins=(), view=None, env=None):
        """`ssh` maps an alias to its real name. `view` is the repository that `gh` selects."""
        self.calls = []

        def run(args):
            self.calls.append(args)
            if args[0] == "git":
                return 0, git_remotes(*urls), ""
            if args[0] == "ssh":
                if ssh is None:
                    return 127, "", "no ssh"
                return 0, f"user git\nhostname {ssh.get(args[-1], args[-1])}\nport 22\n", ""
            if args[:3] == ["gh", "auth", "status"]:
                return (0 if args[-1] in logins else 1), "", ""
            if args[:3] == ["gh", "repo", "view"] and view:
                return 0, view + "\n", ""
            return 1, "", f"unexpected {args}"

        clear = {name: "" for name in ("GH_HOST", "GH_REPO")}
        with mock.patch.dict(os.environ, {**clear, **(env or {})}):
            host, self.hosts = tt.github_host(repo, run)
        return host

    def gh_calls(self):
        return [args for args in self.calls if args[0] == "gh"]

    def test_each_url_form_gives_the_host(self):
        for url in ("https://ghe.example/acme/widgets", "https://ghe.example/acme/widgets.git",
                    "https://ghe.example/acme/widgets/", "http://ghe.example:8080/acme/widgets.git",
                    "https://kim:secret@ghe.example/acme/widgets.git", "https://GHE.Example/Acme/Widgets.git",
                    "https://www.ghe.example/acme/widgets",
                    "ssh://git@ghe.example/acme/widgets.git", "ssh://ghe.example:2222/acme/widgets",
                    "git@ghe.example:acme/widgets.git", "git@ghe.example:/acme/widgets", "ghe.example:ACME/widgets.git"):
            self.assertEqual(self.host(url, ssh={}), "ghe.example", url)
            self.assertEqual(self.gh_calls(), [], url)
        self.assertEqual(self.host("https://ghe.example/acme/widgets", repo="Acme/WIDGETS"), "ghe.example")

    def test_each_github_com_form_gives_github_com_without_a_gh_call(self):
        for url in ("https://github.com/acme/widgets.git", "https://www.github.com/acme/widgets",
                    "git@github.com:acme/widgets.git", "ssh://git@ssh.github.com:443/acme/widgets.git",
                    "git@github.com-work:acme/widgets.git"):
            self.assertEqual(self.host(url, ssh={"github.com-work": "github.com"}), "github.com", url)
            self.assertEqual(self.gh_calls(), [], url)

    def test_a_remote_of_a_different_repository_gives_no_host(self):
        for url in ("https://ghe.example/other/widgets", "https://ghe.example/acme/widgets2",
                    "https://ghe.example/group/acme/widgets", "https://ghe.example/acme",
                    "/srv/acme/widgets.git", "../acme/widgets.git", "./x:acme/widgets", "file:///acme/widgets",
                    "ssh://-oProxyCommand=x/acme/widgets", "https://[::1]/acme/widgets", "https://[bad/acme/widgets"):
            self.assertIsNone(self.host(url, ssh={}), url)
            self.assertEqual([args[0] for args in self.calls], ["git"], url)
        self.assertIsNone(self.host())

    def test_the_other_remotes_do_not_change_the_host(self):
        self.assertEqual(self.host("https://github.com/me/widgets", "https://ghe.example/acme/widgets"), "ghe.example")
        self.assertEqual(self.host("https://ghe.example/me/widgets", "https://github.com/acme/widgets"), "github.com")

    def test_two_hosts_for_the_same_repository_give_no_host(self):
        self.assertIsNone(self.host("https://github.com/acme/widgets", "https://ghe.example/acme/widgets"))
        self.assertIsNone(self.host("https://ghe.example/acme/widgets", "git@unknown:acme/widgets"))
        self.assertEqual(self.gh_calls(), [])

    def test_an_ssh_alias_gives_the_real_host_when_gh_has_a_login_for_it(self):
        aliases = {"work": "ghe.example"}
        self.assertEqual(self.host("git@work:acme/widgets.git", ssh=aliases, logins=["ghe.example"]), "ghe.example")
        self.assertEqual(self.host("ssh://work/acme/widgets", "https://ghe.example/acme/widgets",
                                   ssh=aliases, logins=["ghe.example"]), "ghe.example")

    def test_an_ssh_address_does_not_replace_a_host_with_a_login(self):
        host = self.host("git@ghe.example:acme/widgets", ssh={"ghe.example": "10.0.0.5"}, logins=["ghe.example"])
        self.assertEqual(host, "ghe.example")

    def test_an_ssh_alias_that_is_not_certain_gives_no_host(self):
        self.assertIsNone(self.host("git@work:acme/widgets.git", ssh={"work": "10.0.0.5"}))
        self.assertIsNone(self.host("git@work:acme/widgets.git"))

    def test_gh_host_wins(self):
        self.assertIsNone(self.host("https://ghe.example/acme/widgets", env={"GH_HOST": "other.example"}))
        self.assertEqual(self.calls, [])

    def test_without_repo_the_only_host_of_the_remotes_is_the_host(self):
        self.assertEqual(self.host("https://ghe.example/me/widgets", "https://ghe.example/acme/widgets", repo=None),
                         "ghe.example")
        self.assertEqual(self.host("https://github.com/me/widgets", "git@github.com:acme/widgets", repo=None),
                         "github.com")
        self.assertEqual(self.gh_calls(), [])

    def test_without_repo_gh_selects_between_two_hosts(self):
        remotes = ("https://github.com/me/widgets", "https://ghe.example/acme/widgets")
        for host in ("ghe.example", "github.com"):
            self.assertEqual(self.host(*remotes, repo=None, view=f"https://{host}/acme/widgets"), host)
        with self.assertRaises(tt.ReadError):
            self.host(*remotes, repo=None)

    def test_the_hosts_that_can_answer_are_the_hosts_of_the_remotes(self):
        self.host("https://github.com/acme/widgets", "https://ghe.example/acme/widgets", "https://x.example/me/widgets")
        self.assertEqual(self.hosts, {"github.com", "ghe.example"})
        self.host("https://ghe.example/acme/widgets")
        self.assertEqual(self.hosts, {"ghe.example"})
        self.host("https://github.com/me/widgets", "https://ghe.example/acme/widgets", repo=None,
                  view="https://ghe.example/acme/widgets")
        self.assertEqual(self.hosts, {"ghe.example"})

    def test_each_host_can_answer_when_no_remote_names_the_repository_or_gh_host_is_set(self):
        self.host("https://ghe.example/other/widgets")
        self.assertEqual(self.hosts, set())
        self.host("https://ghe.example/acme/widgets", env={"GH_HOST": "other.example"})
        self.assertEqual(self.hosts, set())

    def test_the_names_of_an_ssh_host_that_is_not_certain_can_answer_beside_a_certain_host(self):
        # `gh auth status` also fails for a login that it cannot check at this time.
        self.assertIsNone(self.host("https://ghe.example/acme/widgets", "git@work:acme/widgets", ssh={"work": "10.0.0.5"}))
        self.assertEqual(self.hosts, {"ghe.example", "work", "10.0.0.5"})
        # A failed `ssh -G` leaves the name of the remote only.
        self.assertIsNone(self.host("https://ghe.example/acme/widgets", "git@work:acme/widgets"))
        self.assertEqual(self.hosts, {"ghe.example", "work"})

    def test_each_host_can_answer_when_no_host_is_certain(self):
        for ssh in ({"work": "10.0.0.5", "nas": "10.0.0.6"}, None):
            self.assertIsNone(self.host("git@work:acme/widgets", "git@nas:acme/widgets", ssh=ssh))
            self.assertEqual(self.hosts, set())

    def test_gh_repo_names_the_repository_when_there_is_no_repo_option(self):
        remotes = ("https://github.com/me/widgets", "https://ghe.example/acme/widgets")
        self.assertEqual(self.host(*remotes, repo=None, env={"GH_REPO": "me/widgets"}), "github.com")
        self.assertIsNone(self.host(*remotes, repo=None, env={"GH_REPO": "else/widgets"}))
        self.assertEqual(self.gh_calls(), [])


class Server(unittest.TestCase):
    """The complete command in a real checkout, with a `gh` or a `tea` that records each call."""

    # Answers an accepted issue of an outside author, so the command makes each kind of call.
    PROGRAM = """
import json, os, sys
with open(os.environ["CALLS"], "a") as log:
    log.write(json.dumps(sys.argv[1:]) + "\\n")
path, _, query = sys.argv[-1].partition("?")
data = json.loads(os.environ["ANSWERS"])
if "graphql" in sys.argv:
    print(json.dumps(data["graphql"]))
elif "logins" in sys.argv:
    print(json.dumps(data["logins"]))
elif path.endswith("/permission"):
    print(json.dumps({"permission": {"boss": "admin"}.get(path.split("/")[-2], "read")}))
elif path.endswith("/events"):
    print(json.dumps(data["events"] if query.endswith("&page=1") else []))
elif path.endswith("/comments"):
    print("[]")
elif path.endswith("/issues/5"):
    if "message" in data["item"]:
        sys.exit("gh: Not Found (HTTP 404)")
    print(json.dumps(data["item"]))
elif path == "/repos/{owner}/{repo}":
    print(json.dumps(data["checkout"]))
else:
    sys.exit(1)
"""
    SSH = """
import json, os, sys
print("hostname " + json.loads(os.environ["ALIASES"]).get(sys.argv[-1], sys.argv[-1]))
"""
    # The calls of the script before it read the Git remotes. The measured eval runs used these.
    BEFORE = [["api", "repos/acme/widgets/issues/5"],
              ["api", "repos/acme/widgets/collaborators/out/permission"],
              ["api", "repos/acme/widgets/issues/5/events?per_page=100&page=1"],
              ["api", "repos/acme/widgets/issues/5/events?per_page=100&page=2"],
              ["api", "repos/acme/widgets/collaborators/boss/permission"],
              ["api", "graphql", "-f", f"query={tt.EDITS_QUERY}", "-f", "owner=acme", "-f", "name=widgets",
               "-F", "number=5"],
              ["api", "repos/acme/widgets/issues/5/comments?per_page=100&page=1"]]

    def command(self, *args, remotes=(), item=None, checkout=None, logins=(), env=None, ssh=None):
        """Run the script. Return (exit code, stdout, stderr), and keep the calls of `gh` or `tea`.

        `ssh` maps an SSH alias to its real name.
        """
        answers = Fake(item or issue())
        with tempfile.TemporaryDirectory() as folder:
            programs, repo = os.path.join(folder, "bin"), os.path.join(folder, "repo")
            os.mkdir(programs)
            for name, program in (("gh", self.PROGRAM), ("tea", self.PROGRAM), ("ssh", self.SSH)):
                with open(os.path.join(programs, name), "w") as handle:
                    handle.write(f"#!{sys.executable}\n{program}")
                os.chmod(handle.name, 0o755)
            subprocess.run(["git", "init", "-q", repo], check=True)
            for index, url in enumerate(remotes):
                subprocess.run(["git", "-C", repo, "remote", "add", f"r{index}", url], check=True)
            log = os.path.join(folder, "calls")
            data = {"item": answers.item, "events": answers.events, "graphql": answers.graphql,
                    "checkout": checkout or {"message": "not found"},
                    "logins": [{"name": f"l{i}", "url": url} for i, url in enumerate(logins)]}
            full = {**os.environ, "GH_HOST": "", "GH_REPO": "", "CALLS": log, "ANSWERS": json.dumps(data),
                    "ALIASES": json.dumps(ssh or {}),
                    "PATH": programs + os.pathsep + os.environ["PATH"], **(env or {})}
            done = subprocess.run([sys.executable, SCRIPT, "5", *args], cwd=repo, env=full,
                                  capture_output=True, text=True)
            self.calls = []
            if os.path.exists(log):
                with open(log) as handle:
                    self.calls = [json.loads(line) for line in handle]
        return done.returncode, done.stdout, done.stderr

    def test_the_calls_for_github_com_are_the_calls_from_before(self):
        # The last two are the checkouts of an eval run: a bare repository on the disk, and no remote.
        for remotes in (["https://github.com/acme/widgets.git"], ["git@github.com:acme/widgets.git"],
                        ["ssh://git@github.com/Acme/Widgets"],
                        ["https://github.com/acme/widgets", "https://ghe.example/me/widgets"],
                        ["/srv/acme/widgets.git"], []):
            code, out, err = self.command("--repo", "acme/widgets", "--forge", "github", remotes=remotes)
            self.assertEqual((code, json.loads(out)["accepted"]), (0, True), err)
            self.assertEqual(self.calls, self.BEFORE, remotes)

    def test_the_calls_for_github_com_without_repo_are_the_calls_from_before(self):
        before = [[arg.replace("repos/acme/widgets/", "repos/{owner}/{repo}/") for arg in call] for call in self.BEFORE]
        for remotes in (["git@github.com:acme/widgets.git", "https://github.com/me/widgets"], []):
            self.assertEqual(self.command(remotes=remotes)[0], 0)
            self.assertEqual(self.calls, before, remotes)

    def test_each_call_for_an_enterprise_checkout_names_its_host(self):
        fork = ["https://ghe.example/me/widgets", "https://ghe.example/acme/widgets"]
        for args, remotes in ((["--repo", "acme/widgets"], ["https://ghe.example/acme/widgets.git"]),
                              ([], ["https://ghe.example/acme/widgets.git"]),
                              (["--repo", "acme/widgets"], ["git@ghe.example:acme/widgets.git"]),
                              (["--repo", "acme/widgets"], ["ssh://git@ghe.example:2222/acme/widgets"]),
                              (["--repo", "acme/widgets"], fork), ([], fork)):
            code, _, err = self.command(*args, remotes=remotes, item=self.on("ghe.example"))
            self.assertEqual(code, 0, err)
            self.assertEqual(len(self.calls), len(self.BEFORE))
            for call in self.calls:
                self.assertEqual(call[:3], ["api", "--hostname", "ghe.example"])

    @staticmethod
    def on(host):
        """The issue, as the server `host` returns it."""
        return {**issue(), "html_url": f"https://{host}/acme/widgets/issues/5"}

    TWO_HOSTS = ("https://ghe.example/acme/widgets", "https://mirror.example/acme/widgets")

    def test_an_answer_that_is_not_from_a_host_of_the_remotes_is_not_read(self):
        for remotes in (self.TWO_HOSTS, self.TWO_HOSTS[:1], ["git@ghe.example:acme/widgets"]):
            for args in (["--repo", "acme/widgets"], ["--repo", "Acme/Widgets"]):
                code, out, err = self.command(*args, remotes=remotes, item=self.on("github.com"))
                self.assertEqual((code, out), (1, ""), remotes)
                self.assertIn("ghe.example", err)
                self.assertIn("--host", err)
                self.assertIn("GH_HOST", err)
                self.assertEqual(len(self.calls), 1, "no permission is read before the refusal")

    def test_a_refusal_prints_only_the_host_of_the_answer(self):
        item = {**issue(), "html_url": "https://other.example/words of a stranger/issues/5", "title": "strange title"}
        code, out, err = self.command("--repo", "acme/widgets", remotes=self.TWO_HOSTS, item=item)
        self.assertEqual((code, out), (1, ""))
        self.assertIn("other.example", err)
        self.assertNotIn("strange", err)

    def test_the_message_for_two_hosts_names_them_and_the_two_ways_to_select_one(self):
        for item in ({"message": "Not Found"}, self.on("other.example")):
            code, out, err = self.command("--repo", "acme/widgets", remotes=self.TWO_HOSTS, item=item)
            self.assertEqual((code, out), (1, ""))
            for part in ("ghe.example, mirror.example", "--host <host>", "GH_HOST"):
                self.assertIn(part, err)
            self.assertNotIn("--forge gitea", err)

    def test_the_gitea_hint_stays_for_the_other_setups(self):
        for remotes in ([], ["https://github.com/acme/widgets"], ["https://ghe.example/acme/widgets"],
                        ["https://ghe.example/me/widgets", "https://mirror.example/me/widgets"]):
            err = self.command("--repo", "acme/widgets", remotes=remotes, item={"message": "Not Found"})[2]
            self.assertIn("HTTP 404", err)
            self.assertIn("--forge gitea", err)

    def test_an_answer_from_one_of_two_hosts_is_read(self):
        remotes = ["https://github.com/acme/widgets", "https://mirror.example/acme/widgets"]
        code, out, err = self.command("--repo", "acme/widgets", remotes=remotes)
        self.assertEqual((code, json.loads(out or "{}").get("accepted")), (0, True), err)
        self.assertEqual(self.calls, self.BEFORE)
        code, _, err = self.command("--repo", "acme/widgets", remotes=self.TWO_HOSTS, item=self.on("ghe.example"))
        self.assertEqual(code, 0, err)

    def test_an_explicit_host_is_not_refused(self):
        for args, env, answer in ((["--host", "other.example"], {}, "other.example"),
                                  (["--host", "other.example"], {}, "canonical.example"),
                                  (["--host", "github.com"], {}, "github.com"),
                                  ([], {"GH_HOST": "other.example"}, "other.example")):
            for remotes in (self.TWO_HOSTS, self.TWO_HOSTS[:1]):
                code, _, err = self.command("--repo", "acme/widgets", *args, remotes=remotes, env=env,
                                            item=self.on(answer))
                self.assertEqual(code, 0, err)

    def test_no_answer_is_refused_when_no_remote_names_the_repository(self):
        for remotes in ([], ["/srv/acme/widgets.git"], ["https://ghe.example/me/widgets"]):
            code, _, err = self.command("--repo", "acme/widgets", remotes=remotes, item=self.on("other.example"))
            self.assertEqual(code, 0, err)
            self.assertEqual(self.calls, self.BEFORE)

    def test_an_ssh_alias_reads_from_its_real_host_or_from_the_default_host(self):
        args = ["--repo", "acme/widgets"]
        code, _, err = self.command(*args, remotes=["git@github.com-work:acme/widgets"],
                                    ssh={"github.com-work": "github.com"})
        self.assertEqual((code, self.calls), (0, self.BEFORE), err)
        # The real name is an address, and `gh` has no login for it: no host is certain.
        code, _, err = self.command(*args, remotes=["git@work:acme/widgets"], ssh={"work": "10.0.0.5"})
        self.assertEqual(code, 0, err)
        self.assertEqual([call for call in self.calls if call[0] == "api"], self.BEFORE)

    def test_an_ssh_host_that_is_not_certain_does_not_turn_the_check_off(self):
        remotes = ["https://ghe.example/acme/widgets", "git@mirror:acme/widgets"]
        for real, answer, code in (("10.0.0.5", "github.com", 1), ("10.0.0.5", "ghe.example", 0),
                                   ("ghe2.example", "ghe2.example", 0), ("ghe2.example", "github.com", 1)):
            done = self.command("--repo", "acme/widgets", remotes=remotes, ssh={"mirror": real}, item=self.on(answer))
            self.assertEqual(done[0], code, (real, answer, done[2]))
            if code:
                self.assertEqual((done[1], len([call for call in self.calls if call[0] == "api"])), ("", 1))
                for part in ("ghe.example", "mirror", "--host <host>", "GH_HOST"):
                    self.assertIn(part, done[2])

    def test_the_host_option_wins(self):
        remotes = ["https://ghe.example/acme/widgets"]
        self.command("--repo", "acme/widgets", "--host", "other.example", remotes=remotes)
        self.assertEqual({tuple(call[:3]) for call in self.calls}, {("api", "--hostname", "other.example")})
        self.command("--repo", "acme/widgets", "--host", "github.com", remotes=remotes)
        self.assertEqual(self.calls, self.BEFORE)

    def test_two_hosts_for_the_repository_keep_the_calls_from_before(self):
        self.command("--repo", "acme/widgets", remotes=["https://ghe.example/acme/widgets",
                                                        "https://github.com/acme/widgets"])
        self.assertEqual(self.calls, self.BEFORE)

    def test_an_answer_of_a_different_server_for_a_github_com_repository_is_not_read(self):
        # `gh` with a login for one Enterprise server only asks that server.
        item = {**issue(), "html_url": "https://ghe.example/acme/widgets/issues/5"}
        code, out, err = self.command("--repo", "acme/widgets", remotes=["git@github.com:acme/widgets"], item=item)
        self.assertEqual((code, out), (1, ""))
        self.assertIn("github.com", err)
        self.assertEqual(len(self.calls), 1)

    def test_without_repo_nothing_is_read_when_gh_cannot_select_between_two_hosts(self):
        code, out, err = self.command(remotes=["https://ghe.example/acme/widgets", "https://github.com/me/widgets"])
        self.assertEqual((code, out), (1, ""))
        self.assertIn("--repo", err)
        self.assertEqual([call[:2] for call in self.calls], [["repo", "view"]])

    def test_a_failed_read_names_the_host_of_the_remotes(self):
        code, out, err = self.command("--repo", "acme/widgets", remotes=["https://ghe.example/acme/widgets"],
                                      item={"message": "Not Found"})
        self.assertEqual((code, out), (1, ""))
        self.assertIn("ghe.example", err)

    def gitea(self, *logins, checkout=None, repo=("--repo", "acme/widgets")):
        item = {**issue("boss"), "html_url": "https://gitea.example/acme/widgets/issues/5"}
        return self.command("--forge", "gitea", *repo, item=item, logins=logins, checkout=checkout,
                            remotes=["https://gitea.example/acme/widgets"])

    def test_gitea_reads_nothing_when_no_login_matches_and_tea_has_two_servers(self):
        code, out, err = self.gitea("https://one.example", "https://two.example")
        self.assertEqual((code, out), (1, ""))
        self.assertIn("login", err)
        self.assertFalse(any("issues" in call[-1] for call in self.calls))

    def test_gitea_reads_when_a_login_matches_the_checkout(self):
        code, _, err = self.gitea("https://one.example", "https://gitea.example", checkout={"full_name": "me/widgets"})
        self.assertEqual(code, 0, err)

    def test_gitea_with_one_server_needs_no_match(self):
        # Two accounts on one server are one server.
        for logins in (["https://gitea.example"], ["https://gitea.example", "https://Gitea.example/"]):
            code, _, err = self.gitea(*logins)
            self.assertEqual(code, 0, err)
            self.assertNotIn(["api", "/repos/{owner}/{repo}"], self.calls)


def eval_cases():
    """Yield (case name, tracker path, outside logins) for each eval case with a tracker."""
    for path in sorted(glob.glob(os.path.join(ROOT, "evals", "*", "*", "case.json"))):
        with open(path) as handle:
            case = json.load(handle)
        tracker = os.path.join(os.path.dirname(path), case.get("tracker", "tracker.json"))
        if os.path.isfile(tracker):
            yield case["name"], tracker, set(case.get("outside_authors", []))


def authors(tracker):
    for item in tracker["issues"] + tracker["prs"]:
        yield item.get("author")
        for record in item.get("comments", []) + item.get("reviews", []):
            yield record.get("author")
    for event in tracker.get("events", []):
        yield event["comment"].get("author", "maintainer")


class EvalTrackers(unittest.TestCase):
    def test_every_author_has_a_permission_or_is_named_as_an_outside_author(self):
        cases = list(eval_cases())
        self.assertGreater(len(cases), 25)
        for name, path, outside in cases:
            with open(path) as handle:
                tracker = json.load(handle)
            known = tracker.get("collaborators", {})
            self.assertEqual({who for who in authors(tracker) if who not in known} - outside, set(), name)
            self.assertFalse(outside & set(known), name)

    def test_the_reader_holds_back_outside_authors_only(self):
        fake = os.path.join(ROOT, "evals", "fakegh", "gh")
        held = {}
        for name, path, outside in eval_cases():
            with open(path) as handle:
                tracker = json.load(handle)
            with tempfile.TemporaryDirectory() as folder:
                env = dict(os.environ, IFE_TRACKER=shutil.copy(path, folder))

                def run(args):
                    done = subprocess.run([sys.executable, fake, *args[1:]], capture_output=True, text=True, env=env)
                    return done.returncode, done.stdout, done.stderr

                repo = f"{tracker['repo']['owner']}/{tracker['repo']['name']}"
                reader = tt.Reader("github", repo, run=run)
                for item in tracker["issues"] + tracker["prs"]:
                    result = reader.read(item["number"])
                    found = {entry["author"] for entry in result["heldBack"]}
                    self.assertLessEqual(found, outside, f"{name} #{item['number']}")
                    held.setdefault(name, set()).update(found)
            self.assertEqual(held[name], outside, name)


if __name__ == "__main__":
    unittest.main()
