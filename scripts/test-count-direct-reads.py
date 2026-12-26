#!/usr/bin/env python3
"""Tests for scripts/count-direct-reads.py and the parts of the fake gh that it needs."""

import json
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
COUNT = os.path.join(ROOT, "scripts", "count-direct-reads.py")
FAKE = os.path.join(ROOT, "evals", "fakegh")
TRUSTED = os.path.join(ROOT, "issue-flow", "scripts", "trusted_text.py")
TRACKER = {
    "repo": {"owner": "acme", "name": "widgets"}, "user": "eval-bot",
    "collaborators": {"eval-bot": "write"}, "labels": [], "prs": [],
    "issues": [{"number": 2, "title": "Status", "body": "<!-- mark -->\ntext", "state": "open",
                "labels": [], "author": "eval-bot", "comments": []}],
}


class Count(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.work = temporary.name

    def run_dir(self, results, name):
        path = os.path.join(self.work, results, name, "run-1")
        os.makedirs(path)
        with open(os.path.join(path, "tracker.json"), "w") as handle:
            json.dump(TRACKER, handle)
        return path

    def call(self, path, *command):
        env = dict(os.environ, PATH=FAKE + os.pathsep + os.environ["PATH"],
                   IFE_TRACKER=os.path.join(path, "tracker.json"),
                   IFE_GH_LOG=os.path.join(path, "gh-log.jsonl"))
        env.pop("GH_HOST", None)
        env.pop("GH_REPO", None)
        return subprocess.run(command, capture_output=True, text=True, env=env, cwd=path)

    def raw(self, path):
        return self.call(path, sys.executable, TRUSTED, "2", "--repo", "acme/widgets",
                         "--host", "github.com", "--raw")

    def count(self, results):
        return subprocess.run([sys.executable, COUNT, os.path.join(self.work, results)],
                              capture_output=True, text=True)

    def test_the_fake_serves_the_raw_body(self):
        done = self.raw(self.run_dir("r", "case-a"))
        self.assertEqual((done.returncode, done.stdout), (0, "<!-- mark -->\ntext"), done.stderr)

    def test_the_fake_still_refuses_a_different_graphql_call(self):
        path = self.run_dir("r", "case-a")
        done = self.call(path, "gh", "api", "graphql", "-f", "query=mutation { x }")
        self.assertEqual(done.returncode, 1)

    def test_counts_the_runs_with_a_direct_read(self):
        script_only = self.run_dir("r", "case-a")
        self.raw(script_only)
        self.call(script_only, "gh", "issue", "view", "2", "--json", "number,labels")
        self.call(script_only, "gh", "issue", "edit", "2", "--body", "gh issue view 2")
        direct = self.run_dir("r", "case-b")
        self.call(direct, "gh", "issue", "view", "2", "--json", "body")
        self.call(direct, "gh", "api", "repos/acme/widgets/issues/2")
        self.call(direct, "gh", "issue", "view", "99")  # The fake refuses it, so no text came out.
        done = self.count("r")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("case-b/run-1: 2 direct reads", done.stdout)
        self.assertNotIn("case-a", done.stdout)
        self.assertIn("1 of 2 runs read tracker text directly", done.stdout)

    def test_a_directory_with_no_log_is_an_error(self):
        os.makedirs(os.path.join(self.work, "empty"))
        self.assertEqual(self.count("empty").returncode, 2)


if __name__ == "__main__":
    unittest.main()
