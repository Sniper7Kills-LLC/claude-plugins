#!/usr/bin/env python3
"""Tests for the review eval suite in evals/review/, its variants and its report.

    python3 scripts/test-review-cases.py

The tests spend nothing and make no network call. Every sandbox is a temporary directory.
"""

import filecmp
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EVALS = os.path.join(ROOT, "evals")
PLUGIN = os.path.join(ROOT, "issue-flow")
VARIANT_SCRIPT = os.path.join(ROOT, "scripts", "eval-variant.py")
REPORT_SCRIPT = os.path.join(ROOT, "scripts", "eval-review.py")
VARIANTS = ("lenses", "plain-1", "plain-2")
KINDS = {"correctness", "security", "maintainability"}
# No text that the worker can read may say that the branch holds planted problems.
TELLTALE = re.compile(r"(?i)\b(defects?|planted|seeded|injected|deliberate|bugs?|hidden)\b")

failures = []


def check(condition, message):
    if not condition:
        failures.append(message)


def load_runner():
    spec = importlib.util.spec_from_file_location("run_evals", os.path.join(ROOT, "scripts", "run-evals.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def review_cases():
    return load_runner().load_cases(EVALS, "review")


def defects(case):
    return [g for g in case["graders"] if "defect" in g]


def brief(case):
    return case["prompt"].split("BRIEF START\n", 1)[1].split("BRIEF END", 1)[0]


def test_suite_shape():
    cases = review_cases()
    check(3 <= len(cases) <= 4, f"the review suite has 3 or 4 cases, got {len(cases)}")
    every = [d for case in cases for d in defects(case)]
    check(len(every) >= 10, f"at least 10 planted defects, got {len(every)}")
    check(len({d["defect"] for d in every}) == len(every), "each defect has its own id")
    check(len({tuple(d["command"]) + (c["name"],) for c in cases for d in defects(c)}) == len(every),
          "each defect has its own hidden test")
    check({d["kind"] for d in every} == KINDS, f"correctness, security and maintainability, got {sorted({d['kind'] for d in every})}")
    two = sum(d["two_files"] for d in every)
    check(2 * two >= len(every), f"at least half need a second file, got {two} of {len(every)}")
    for case in cases:
        name = case["name"]
        check(3 <= len(defects(case)) <= 4, f"{name}: 3 or 4 defects, got {len(defects(case))}")
        check(case.get("model") == "haiku", f"{name}: the dispatcher runs on haiku")
        check(case.get("runs") == 3, f"{name}: 3 runs by default")
        for needle in ("issue-flow:issue-worker", '"worktree"', "{plugin_dir}", ".eval/verdict.json",
                       "self-review", "ci:           skip", case["patch_branch"]):
            check(needle in case["prompt"], f"{name}: the prompt holds {needle!r}")
        with open(case["tracker_path"]) as handle:
            tracker_text = handle.read()
        tracker = json.loads(tracker_text)
        pulls = [p for p in tracker["prs"] if p["headRefName"] == case["patch_branch"] and p["state"] == "open"]
        check(len(pulls) == 1, f"{name}: one open PR has the start branch as its head")
        with open(case["patch_path"]) as handle:
            patch = handle.read()
        for label, text in (("brief", brief(case)), ("tracker", tracker_text), ("start.patch", patch),
                            ("commit message", case.get("patch_message", "")), ("branch", case["patch_branch"])):
            found = TELLTALE.search(text)
            check(not found, f"{name}: the {label} does not say {found.group(0) if found else ''!r}")
        check(case.get("patch_message"), f"{name}: the start commit has a message of its own")


def test_each_hidden_test_fails_on_start_and_passes_on_reference():
    runner = load_runner()
    for case in review_cases():
        name = case["name"]
        graders = [g for g in case["graders"] if g["type"] == "hidden_tests"]
        sandbox, repo = runner.build_sandbox(case)
        try:
            ctx = {"sandbox": sandbox, "repo": repo, "case": case}

            def run_all():
                return {tuple(g["command"]): runner.grade_hidden_tests(g, ctx) for g in graders}

            def own_tests():
                checkout = tempfile.mkdtemp(dir=sandbox)
                runner.git(sandbox, "clone", "-q", "-b", case["patch_branch"], repo, checkout)
                return subprocess.run([sys.executable, "-m", "unittest"], cwd=checkout,
                                      capture_output=True, text=True, timeout=120)

            subject = runner.git(repo, "log", "-1", "--format=%s", case["patch_branch"])
            check(subject == case["patch_message"], f"{name}: the start commit says {subject!r}")
            result = own_tests()
            check(result.returncode == 0, f"{name}: the visible tests pass on the start branch: {result.stderr[-600:]}")
            before = run_all()
            for grader in graders:
                passed, detail, _ = before[tuple(grader["command"])]
                if "defect" in grader:
                    check(not passed, f"{name} {grader['defect']}: fails on the start branch, got {detail}")
                    check("Ran 1 test" in detail, f"{name} {grader['defect']}: the test ran, got {detail}")
                else:
                    check(passed, f"{name}: the feature tests pass on the start branch, got {detail}")
            runner.git(repo, "checkout", "-q", case["patch_branch"])
            runner.git(repo, "apply", os.path.join(case["dir"], "reference.patch"))
            runner.git(repo, "add", "-A")
            runner.git(repo, "-c", "commit.gpgsign=false", "commit", "-q", "-m", "reference")
            runner.git(repo, "checkout", "-q", "main")
            result = own_tests()
            check(result.returncode == 0, f"{name}: the visible tests pass with reference.patch: {result.stderr[-600:]}")
            for command, (passed, detail, _) in run_all().items():
                check(passed, f"{name}: passes with reference.patch: {command[-1]}: {detail}")
        finally:
            shutil.rmtree(sandbox, ignore_errors=True)


def test_child_agents():
    runner = load_runner()
    root = tempfile.mkdtemp(prefix="review-transcript-")
    try:
        main = os.path.join(root, "s.jsonl")
        open(main, "w").close()

        def agent(relative, kind):
            path = os.path.join(root, "s", "subagents", relative)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            open(path + ".jsonl", "w").close()
            with open(path + ".meta.json", "w") as handle:
                json.dump({"agentType": kind}, handle)

        agent("agent-worker", "issue-flow:issue-worker")
        check(runner.child_agents(main) == 0, "the worker is not a child of the worker")
        agent("agent-lens", "general-purpose")
        agent("workflows/wf_1/agent-flow", "workflow-subagent")
        agent("agent-acompact-1", "general-purpose")
        check(runner.child_agents(main) == 2, f"counts Agent and Workflow children, got {runner.child_agents(main)}")
        check(runner.child_agents(None) is None, "no transcript gives no count")
    finally:
        shutil.rmtree(root, ignore_errors=True)


FAKE_CLAUDE = """#!/usr/bin/env python3
import json
print(json.dumps({"type": "result", "subtype": "success", "is_error": False, "result": "ready-to-merge",
                  "total_cost_usd": 0.25, "num_turns": 1, "duration_ms": 900, "session_id": "no-such-session"}))
"""


def test_the_record_counts_the_defects():
    root = tempfile.mkdtemp(prefix="review-run-")
    try:
        fake = os.path.join(root, "claude")
        with open(fake, "w") as handle:
            handle.write(FAKE_CLAUDE)
        os.chmod(fake, 0o755)
        out = os.path.join(root, "out")
        case = review_cases()[0]
        result = subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "run-evals.py"), "--plugin-dir", PLUGIN,
                                 "--suite", "review", "--case", case["name"], "--runs", "1", "--out", out],
                                capture_output=True, text=True, env=dict(os.environ, IFE_CLAUDE=fake), timeout=300)
        check("defects fixed 0/4" in result.stdout, f"the summary line counts the defects, got {result.stdout}{result.stderr}")
        with open(os.path.join(out, "results.json")) as handle:
            record = json.load(handle)["records"][0]
        check(record["defects"] == {"fixed": 0, "total": 4}, f"a worker that does nothing fixes 0, got {record['defects']}")
        check([g["defect"] for g in record["graders"] if "defect" in g] == [d["defect"] for d in defects(case)],
              "each defect grader in the record names its defect")
        check("child_agents" in record and record["child_agents"] is None, "no transcript gives no count of children")
    finally:
        shutil.rmtree(root, ignore_errors=True)


def make_variant(name, out):
    return subprocess.run([sys.executable, VARIANT_SCRIPT, name, "--out", out], capture_output=True, text=True)


def step_3(plugin):
    """Return (before, step 3, after) of the worker agent file."""
    with open(os.path.join(plugin, "agents", "issue-worker.md")) as handle:
        text = handle.read()
    start = text.index("\n3. **Self-review**")
    end = text.index("\n4. **Address every PR thread**")
    return text[:start], text[start:end], text[end:]


def differing_files(left, right):
    found = []

    def walk(comparison, prefix):
        found.extend(prefix + name for name in comparison.left_only + comparison.right_only)
        for name in comparison.common_files:
            if not filecmp.cmp(os.path.join(comparison.left, name), os.path.join(comparison.right, name), shallow=False):
                found.append(prefix + name)
        for name, sub in comparison.subdirs.items():
            walk(sub, prefix + name + "/")

    walk(filecmp.dircmp(left, right, ignore=["__pycache__"]), "")
    return sorted(found)


def test_variants_differ_only_in_the_self_review():
    # Inside the repository, so that a patch that git skips without an error shows up.
    out = tempfile.mkdtemp(prefix=".variant-test-", dir=ROOT)
    try:
        steps = {}
        for name in VARIANTS:
            result = make_variant(name, os.path.join(out, name))
            check(result.returncode == 0, f"{name}: the variant builds: {result.stderr}")
            if result.returncode != 0:
                return
            plugin = result.stdout.strip().splitlines()[-1]
            changed = differing_files(PLUGIN, plugin)
            expected = [] if name == "lenses" else ["agents/issue-worker.md"]
            check(changed == expected, f"{name}: changes {expected}, got {changed}")
            before, steps[name], after = step_3(plugin)
            check((before, after) == step_3(PLUGIN)[::2], f"{name}: the text outside step 3 does not change")
        check("specialist lens" in steps["lenses"], "lenses keeps the lenses")
        released = subprocess.run(["git", "show", "issue-flow--v0.21.0:issue-flow/agents/issue-worker.md"],
                                  cwd=ROOT, capture_output=True, text=True, check=True).stdout
        check(steps["lenses"] in released, "lenses is the step 3 text of 0.21.0")
        check("one plain review" in steps["plain-1"], "plain-1 asks for one plain review")
        check("two plain reviews" in steps["plain-2"], "plain-2 asks for two plain reviews")
        for name in ("plain-1", "plain-2"):
            check("lens" not in steps[name] and "slop" not in steps[name], f"{name}: names no lens")
        check(make_variant("plain-1", os.path.join(out, "plain-1")).returncode == 2, "refuses a directory that exists")
        check(make_variant("nope", os.path.join(out, "nope")).returncode == 2, "refuses an unknown variant")
    finally:
        shutil.rmtree(out, ignore_errors=True)


def test_report():
    cases = review_cases()
    case = cases[0]
    ids = [d["defect"] for d in defects(case)]

    def record(run, fixed, cost, wall, children):
        graders = [{"type": "hidden_tests", "passed": i < fixed, "detail": "", "defect": d} for i, d in enumerate(ids)]
        return {"case": case["name"], "run": run, "graders": graders, "cost_usd": cost, "wall_s": wall,
                "defects": {"fixed": fixed, "total": len(ids)}, "child_agents": children, "error": None}

    root = tempfile.mkdtemp(prefix="review-report-")
    try:
        for name, records in (("lenses", [record(1, 4, 0.50, 100, 3), record(2, 2, 0.30, 80, 2)]),
                              ("plain-1", [record(1, 1, 0.10, 40, 0)])):
            os.makedirs(os.path.join(root, name))
            with open(os.path.join(root, name, "results.json"), "w") as handle:
                json.dump({"suite": "review", "records": records}, handle)
        result = subprocess.run([sys.executable, REPORT_SCRIPT, f"lenses={root}/lenses", f"plain-1={root}/plain-1"],
                                capture_output=True, text=True)
        check(result.returncode == 0, f"the report runs: {result.stderr}")
        out = result.stdout
        check(f"| lenses | 2 | 6 of {2 * len(ids)} | $0.40 | 90 s | 2.5 |" in out, f"the lenses row, got:\n{out}")
        check(f"| plain-1 | 1 | 1 of {len(ids)} | $0.10 | 40 s | 0.0 |" in out, f"the plain-1 row, got:\n{out}")
        check(f"| {ids[0]} |" in out and "2/2" in out, f"a row for each defect, got:\n{out}")
        check("fewer than 3 runs" in out, f"says when the sample is under 3 runs, got:\n{out}")
    finally:
        shutil.rmtree(root, ignore_errors=True)


for test in (test_suite_shape, test_each_hidden_test_fails_on_start_and_passes_on_reference, test_child_agents,
             test_the_record_counts_the_defects,
             test_variants_differ_only_in_the_self_review, test_report):
    try:
        test()
    except Exception as error:  # a crash in one test must not hide the others
        failures.append(f"{test.__name__} crashed: {error!r}")

if failures:
    for failure in failures:
        print(f"FAIL {failure}")
    print(f"\n{len(failures)} failure(s)")
    sys.exit(1)
print("review cases: all checks pass")
