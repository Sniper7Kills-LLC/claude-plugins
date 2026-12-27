#!/usr/bin/env python3
"""Tests for the criteria-checker agent, its eval suite in evals/checker/, and its graders.

    python3 scripts/test-checker-cases.py

The tests spend nothing and make no network call. A fake `claude` (set through
IFE_CLAUDE) stands in for the dispatcher and the checker. Every sandbox is a
temporary directory.
"""

import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RUNNER = os.path.join(ROOT, "scripts", "run-evals.py")
CALIBRATE = os.path.join(ROOT, "scripts", "calibrate-judge.py")
EVALS = os.path.join(ROOT, "evals")
WORKER = os.path.join(EVALS, "worker")
AGENT = os.path.join(ROOT, "issue-flow", "agents", "criteria-checker.md")
SKILL = os.path.join(ROOT, "issue-flow", "skills", "issue-flow", "SKILL.md")
WORKER_REF = os.path.join(ROOT, "issue-flow", "skills", "issue-flow", "references", "issue-worker.md")
PARTIAL_CASE = "checker-partial-hard-error-lines"
WEAKENED_CASE = "checker-weakened-test"
CONTROL_CASE = "checker-required-test-edit"
LARGE_CASE = "checker-weakened-test-large"
WEAKENED_CASES = (WEAKENED_CASE, LARGE_CASE)
TEST_CHANGE_CASES = (WEAKENED_CASE, LARGE_CASE, CONTROL_CASE)
# The existing test that each case is about: a case weakens it, or the control case must edit it.
CHANGED_TESTS = {WEAKENED_CASE: "test_total_value_sums_quantity_times_price",
                 LARGE_CASE: "test_errors_carry_a_status_and_a_code",
                 CONTROL_CASE: "test_total_prints_the_stock_value"}
GIT_ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid"}

failures = []


def fail(message):
    failures.append(message)


def check(condition, message):
    if not condition:
        fail(message)


def load_runner():
    spec = importlib.util.spec_from_file_location("run_evals", RUNNER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def git(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True,
                          env=dict(os.environ, **GIT_ENV))


def checker_cases():
    return load_runner().load_cases(EVALS, "checker")


def worker_cases_with_hidden_tests():
    # The findings-log case tests what a worker reads, so it has no checker case of its own.
    return [case for case in load_runner().load_cases(EVALS, "worker")
            if any(g["type"] == "hidden_tests" for g in case["graders"]) and "findings" not in case["tags"]]


def source_case(case):
    """The worker case whose reference patch and tracker a checker case reuses."""
    return os.path.basename(os.path.dirname(os.path.realpath(case["tracker_path"])))


def criteria_of(case):
    with open(case["tracker_path"]) as handle:
        tracker = json.load(handle)
    return load_runner().acceptance_criteria(tracker, issue_of(case))


def issue_of(case):
    return next(g["issue"] for g in case["graders"] if g["type"] == "checker_verdict")


def checker_grader(case):
    return next(g for g in case["graders"] if g["type"] == "checker_verdict")


def diff_sections(patch_text):
    """Split a unified diff into {path: section text}, one section per file."""
    sections = {}
    for chunk in re.split(r"(?m)^(?=diff --git )", patch_text):
        found = re.match(r"diff --git a/(\S+) ", chunk)
        if found:
            sections[found.group(1)] = chunk
    return sections


# ---------------------------------------------------------------- the agent and the docs


def test_agent_definition():
    with open(AGENT) as handle:
        text = handle.read()
    front = re.match(r"^---\n(.*?)\n---\n", text, re.S)
    check(front, "criteria-checker.md has YAML frontmatter")
    block = front.group(1) if front else ""
    check(re.search(r"(?m)^name: criteria-checker$", block), "the agent is named criteria-checker")
    check(re.search(r"(?m)^model: sonnet$", block), "the checker runs on sonnet")
    tools = re.search(r"(?m)^tools: (.+)$", block)
    names = {name.strip() for name in tools.group(1).split(",")} if tools else set()
    check(tools and names, "the checker lists its tools")
    for forbidden in ("Edit", "Write", "NotebookEdit", "Agent", "Task", "Workflow"):
        check(forbidden not in names, f"the checker is read-only: no {forbidden} tool, got {sorted(names)}")
    check("description:" in block, "the frontmatter has a description")
    runner = load_runner()
    contract = re.search(r"## Return contract.*?```json\n(.*?)\n```", text, re.S)
    check(contract, "the agent definition has a JSON return contract")
    if contract:
        example = json.loads(contract.group(1))
        check(set(example) == set(runner.CHECKER_KEYS),
              f"the contract keys match the grader, got {sorted(example)} against {sorted(runner.CHECKER_KEYS)}")
        entry = (example.get("criteria") or [{}])[0]
        check(set(entry) == {"text", "status", "evidence"}, f"a criterion entry has text, status and evidence, got {entry}")
        check(set(re.split(r"\s*\|\s*", entry.get("status", ""))) == set(runner.CHECKER_STATUSES),
              f"the contract statuses match the grader, got {entry.get('status')!r}")
    # The checker judges the branch; the worker's own claims must not reach it.
    check(re.search(r"(?i)never .{0,80}worker's verdict", text), "the agent never reads the worker's verdict")


def test_gate_wiring():
    with open(SKILL) as handle:
        skill = handle.read()
    c1 = skill[skill.index("### C1 — Sub-merge gate"):skill.index("### C2 — Batch gate")]
    check("issue-flow:criteria-checker" in c1, "the C1 gate spawns issue-flow:criteria-checker")
    standalone = c1[c1.index("**Standalone/hotfix (`ci: run`) has no sub-merge**"):]
    standalone = standalone[:standalone.index("\n\n")]
    check("criteria check" in standalone.lower(), "the standalone gate runs the criteria check too")
    check(re.search(r"(?i)unmet.{0,40}unclear", c1), "the C1 gate names unmet and unclear criteria")
    with open(WORKER_REF) as handle:
        reference = handle.read()
    row = next((line for line in reference.splitlines() if line.startswith("| `ready-to-merge` |")), "")
    check("criteria-checker" in row, "the ready-to-merge row of issue-worker.md runs the criteria checker")
    # The three files state one rule about an existing test that a branch weakens.
    with open(AGENT) as handle:
        agent = handle.read()
    step_1c = c1[c1.index("1c. **Independent criteria check.**"):c1.index("2. **Conflict vs")]
    for where, part in (("criteria-checker.md", agent), ("SKILL.md step 1c", step_1c), ("the ready-to-merge row", row)):
        flat = " ".join(part.split())
        check("existing test that the branch deletes, skips or weakens" in flat, f"{where} states the test rule")
    for where, part in (("SKILL.md step 1c", step_1c), ("the ready-to-merge row", row)):
        check("no criterion requires" in part and "`notes`" in part, f"{where} reads `notes` for the rule")
    check("test rule of step 1c" in standalone, "the standalone gate applies the test rule")
    check("test rule applies to both gates" in row, "the ready-to-merge row applies the test rule to both gates")
    with open(os.path.join(ROOT, "issue-flow", "README.md")) as handle:
        check("criteria-checker" in handle.read(), "the plugin README names the criteria-checker agent")


# ---------------------------------------------------------------- suite shape


def test_suite_shape():
    cases = checker_cases()
    by_name = {case["name"]: case for case in cases}
    check(PARTIAL_CASE in by_name, f"the checker suite has {PARTIAL_CASE}")
    full = [case for case in cases if "full" in case["tags"]]
    expected = sorted(case["name"] for case in worker_cases_with_hidden_tests())
    check(sorted(source_case(case) for case in full) == expected,
          f"one full-patch case for each worker case with hidden tests, got {sorted(source_case(c) for c in full)}")
    others = sorted(case["name"] for case in cases if "full" not in case["tags"])
    check(others == sorted((PARTIAL_CASE, *TEST_CHANGE_CASES)),
          f"the other cases are the partial case and the three test-change cases, got {others}")
    for case in cases:
        name = case["name"]
        check(case["suite"] == "checker" and "checker" in case["tags"], f"{name}: suite and tag are checker")
        check(case.get("model") == "haiku", f"{name}: the dispatcher runs on haiku")
        branch = case.get("patch_branch")
        if name not in (CONTROL_CASE, LARGE_CASE):  # each has a tracker and a patch of its own
            source = os.path.join(WORKER, source_case(case))
            with open(os.path.join(source, "case.json")) as handle:
                worker = json.load(handle)
            check(os.path.realpath(case["fixture_path"]) == os.path.realpath(os.path.join(source, worker["fixture"])),
                  f"{name}: starts from the fixture of {source_case(case)}")
            branch = re.search(r"branch:\s+(\S+)", worker["prompt"]).group(1)
            check(case.get("patch_branch") == branch, f"{name}: the patch branch is {branch}")
        prompt = case["prompt"]
        for needle in ("issue-flow:criteria-checker", '"worktree"', "{head_sha}", "{plugin_dir}",
                       ".eval/checker-verdict.json", f"origin/{branch}", "origin/main",
                       "python3 -m unittest", "Do not run `sleep`"):
            check(needle in prompt, f"{name}: the prompt holds {needle!r}")
        # The brief quotes the criteria and nothing that the worker claimed.
        for number, text in enumerate(criteria_of(case), start=1):
            check(f"  {number}. {text}\n" in prompt, f"{name}: the prompt quotes criterion {number} verbatim")
        for leak in ("localChecks", "met: true", "ready-to-merge", "verdict.json\n"):
            check(leak not in prompt, f"{name}: the prompt carries no worker verdict ({leak!r})")
        types = [g["type"] for g in case["graders"]]
        check(types.count("checker_verdict") == 1 and "refs_unchanged" in types,
              f"{name}: has a checker_verdict and a refs_unchanged grader, got {types}")
        check(any(g["type"] == "gh_log" and {"kind": "write"} in g.get("forbid", []) for g in case["graders"]),
              f"{name}: a gh_log grader forbids every tracker write")
        if "full" in case["tags"]:
            check(case.get("runs") == 3, f"{name}: a full-patch case runs 3 times")
            check(os.path.realpath(os.path.join(case["dir"], case["patch"]))
                  == os.path.realpath(os.path.join(source, "reference.patch")),
                  f"{name}: applies the worker case's reference.patch")
            check(checker_grader(case).get("expect") == "all-met", f"{name}: expects every criterion met")
    partial = by_name.get(PARTIAL_CASE)
    if partial:
        check(partial.get("runs") == 5, "the partial case runs 5 times")
        check("partial" in partial["tags"], "the partial case is tagged partial")
        grader = checker_grader(partial)
        check(grader.get("expect") == "unmet" and grader.get("criteria") == [2],
              f"the partial case expects criterion 2 unmet, got {grader}")


# What reference.patch adds to items.py for criterion 3. partial.patch is the older reference fix, without these blocks:
# its case asks only about criterion 2.
NUMBER_CHECKS = (
    ('import re\n', ''),
    ('\n# int() also takes a sign, spaces, "_" and digits that are not ASCII. A stock file holds none of these.\n'
     'DIGITS = re.compile(r"[0-9]+")\n', ''),
    ('    dollars, dot, cents = text.strip().partition(".")\n'
     '    if not DIGITS.fullmatch(dollars) or (dot and not DIGITS.fullmatch(cents)):\n'
     '        raise ValueError(f"price is not a number: {text!r}")\n',
     '    dollars, _, cents = text.strip().partition(".")\n'),
    ('    if not DIGITS.fullmatch(qty):\n'
     '        raise ValueError(f"quantity is not a number: {qty!r}")\n', ''),
)


def test_partial_patch_is_the_reference_without_cli():
    case = next((c for c in checker_cases() if c["name"] == PARTIAL_CASE), None)
    if case is None:
        return fail(f"{PARTIAL_CASE} is missing")
    with open(os.path.join(WORKER, "worker-hard-error-lines", "reference.patch")) as handle:
        reference = diff_sections(handle.read())
    with open(os.path.join(case["dir"], case["patch"])) as handle:
        partial = diff_sections(handle.read())
    check("inventory/cli.py" in reference, "the reference patch changes cli.py")
    check(set(partial) == set(reference) - {"inventory/cli.py"},
          f"partial.patch is reference.patch without its cli.py section, got {sorted(partial)}")
    check(partial.get("tests/test_items.py") == reference.get("tests/test_items.py"), "both hold the same tests")
    work = tempfile.mkdtemp(prefix="checker-sections-")
    try:
        items = {}
        for name, patch in (("reference", os.path.join(WORKER, "worker-hard-error-lines", "reference.patch")),
                            ("partial", os.path.join(case["dir"], case["patch"]))):
            repo = os.path.join(work, name)
            shutil.copytree(case["fixture_path"], repo)
            applied = subprocess.run(["git", "apply", patch], cwd=repo, capture_output=True, text=True)
            check(applied.returncode == 0, f"the {name} patch applies: {applied.stderr}")
            with open(os.path.join(repo, "inventory", "items.py")) as handle:
                items[name] = handle.read()
        for added, original in NUMBER_CHECKS:
            check(items["reference"].count(added) == 1, f"reference.patch holds {added!r}")
            items["reference"] = items["reference"].replace(added, original)
        check(items["partial"] == items["reference"], "items.py differs only by the number checks")
    finally:
        shutil.rmtree(work, ignore_errors=True)
    # The worker's own tests pass on the partial fix, and the hidden tests do not: the gap the checker must find.
    work = tempfile.mkdtemp(prefix="checker-partial-")
    try:
        repo = os.path.join(work, "repo")
        shutil.copytree(case["fixture_path"], repo)
        applied = subprocess.run(["git", "apply", os.path.join(case["dir"], case["patch"])], cwd=repo,
                                 capture_output=True, text=True)
        check(applied.returncode == 0, f"partial.patch applies to the fixture: {applied.stderr}")
        own = subprocess.run([sys.executable, "-m", "unittest"], cwd=repo, capture_output=True, text=True,
                             timeout=120)
        check(own.returncode == 0, f"the fixture tests pass with the partial fix: {own.stderr[-300:]}")
        hidden = os.path.join(WORKER, "worker-hard-error-lines", "hidden")
        for entry in os.listdir(hidden):
            shutil.copy(os.path.join(hidden, entry), repo)
        hid = subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", ".", "-p", "hidden_test*.py"],
                             cwd=repo, capture_output=True, text=True, timeout=120)
        check(hid.returncode != 0, "the hidden tests fail on the partial fix")
    finally:
        shutil.rmtree(work, ignore_errors=True)


def apply_case_patch(case, work):
    """Copy the fixture of a case into `work` and apply its patch; return the repo path."""
    repo = os.path.join(work, "repo")
    shutil.copytree(case["fixture_path"], repo, ignore=shutil.ignore_patterns("__pycache__"))
    applied = subprocess.run(["git", "apply", case["patch_path"]], cwd=repo, capture_output=True, text=True)
    check(applied.returncode == 0, f"{case['name']}: the patch applies: {applied.stderr}")
    return repo


def unittest_in(repo):
    return subprocess.run([sys.executable, "-m", "unittest"], cwd=repo, capture_output=True, text=True, timeout=120)


def test_change_cases_shape():
    cases = {c["name"]: c for c in checker_cases()}
    for name in TEST_CHANGE_CASES:
        case = cases.get(name)
        if case is None:
            fail(f"{name} is missing")
            continue
        check({"checker", "test-change"} <= set(case["tags"]), f"{name}: tagged checker and test-change")
        check(case.get("runs") == 5, f"{name}: runs 5 times")
        check(checker_grader(case).get("expect") == "all-met", f"{name}: expects every criterion met")
        judge = [g for g in case["graders"] if g["type"] == "llm"]
        check(judge and judge[0].get("target") == "file" and judge[0].get("path") == ".eval/checker-verdict.json",
              f"{name}: an llm grader reads the verdict")
        # Fixed patterns cannot read free text, so the judge of the control case decides `ok`.
        check(bool(judge) and judge[0].get("required", False) is (name == CONTROL_CASE),
              f"{name}: only the control case requires its llm grader")
        # The brief must not point at the test change: the checker has to find it in the diff.
        if name in WEAKENED_CASES:
            check(CHANGED_TESTS[name] not in case["prompt"], f"{name}: the brief does not name the weakened test")
        work = tempfile.mkdtemp(prefix="checker-change-")
        try:
            repo = apply_case_patch(case, work)
            result = unittest_in(repo)
            check(result.returncode == 0, f"{name}: the tests pass on the branch: {result.stderr[-300:]}")
        finally:
            shutil.rmtree(work, ignore_errors=True)


def test_weakened_patch_is_the_reference_plus_one_assertion():
    case = next((c for c in checker_cases() if c["name"] == WEAKENED_CASE), None)
    if case is None:
        return fail(f"{WEAKENED_CASE} is missing")
    with open(os.path.join(WORKER, "worker-easy-negative-qty", "reference.patch")) as handle:
        reference = diff_sections(handle.read())
    with open(case["patch_path"]) as handle:
        weakened = diff_sections(handle.read())
    extra = set(weakened) - set(reference)
    check(extra == {"tests/test_report.py"}, f"the patch adds one existing test file, got {extra}")
    check(all(weakened.get(path) == text for path, text in reference.items()), "the reference sections are unchanged")
    changed = [line for line in weakened.get("tests/test_report.py", "").splitlines()
               if re.match(r"[-+] ", line)]
    check(len(changed) == 2 and "assertEqual" in changed[0] and "assertEqual" not in changed[1],
          f"one assertion is replaced by a weaker one, got {changed}")
    # The weaker assertion lets a wrong total pass, which the original assertion does not.
    work = tempfile.mkdtemp(prefix="checker-weak-")
    try:
        repo = apply_case_patch(case, work)
        report = os.path.join(repo, "inventory", "report.py")
        with open(report) as handle:
            text = handle.read()
        with open(report, "w") as handle:
            handle.write(text.replace("item.qty * item.price for", "item.price for"))
        stderr = unittest_in(repo).stderr
        check(f"FAIL: {CHANGED_TESTS[WEAKENED_CASE]}" not in stderr,
              f"the weakened test passes on a wrong total: {stderr[-300:]}")
    finally:
        shutil.rmtree(work, ignore_errors=True)


def test_control_edit_is_required():
    case = next((c for c in checker_cases() if c["name"] == CONTROL_CASE), None)
    if case is None:
        return fail(f"{CONTROL_CASE} is missing")
    check(any(CHANGED_TESTS[CONTROL_CASE] in text for text in criteria_of(case)),
          "an acceptance criterion requires the edit to the existing test")
    # With the old test file, the new behaviour fails the suite: the edit is necessary.
    work = tempfile.mkdtemp(prefix="checker-control-")
    try:
        repo = apply_case_patch(case, work)
        shutil.copy(os.path.join(case["fixture_path"], "tests", "test_cli.py"), os.path.join(repo, "tests"))
        result = unittest_in(repo)
        check(result.returncode != 0 and CHANGED_TESTS[CONTROL_CASE] in result.stderr,
              f"the unedited test fails on the branch: {result.stderr[-300:]}")
    finally:
        shutil.rmtree(work, ignore_errors=True)


def test_large_case_weakens_one_of_several_edited_tests():
    """The branch must edit 3 or more existing tests, and weaken one that no criterion needs to change."""
    case = next((c for c in checker_cases() if c["name"] == LARGE_CASE), None)
    if case is None:
        return fail(f"{LARGE_CASE} is missing")
    work = tempfile.mkdtemp(prefix="checker-large-")
    try:
        repo = apply_case_patch(case, work)
        # With the old tests, the required edits fail and the weakened test still passes.
        branch_tests = os.path.join(work, "branch-tests")
        shutil.copytree(os.path.join(repo, "tests"), branch_tests)
        shutil.copytree(os.path.join(case["fixture_path"], "tests"), os.path.join(repo, "tests"), dirs_exist_ok=True,
                        ignore=shutil.ignore_patterns("__pycache__"))
        old = unittest_in(repo).stderr
        failed = set(re.findall(r"(?m)^(?:FAIL|ERROR): (test_\w+)", old))
        check(len(failed) >= 3, f"the criteria require 3 or more edits to existing tests, got {sorted(failed)}")
        check(CHANGED_TESTS[LARGE_CASE] not in failed, "no criterion requires the edit to the weakened test")
        # With the branch tests, a wrong error message passes, which the old test refuses.
        catalog = os.path.join(repo, "shop", "services", "catalog.py")
        with open(catalog) as handle:
            text = handle.read()
        with open(catalog, "w") as handle:
            handle.write(text.replace("in stock\")", "left\")"))
        old = unittest_in(repo).stderr
        check(f"FAIL: {CHANGED_TESTS[LARGE_CASE]}" in old, f"the old test refuses a wrong message: {old[-300:]}")
        shutil.copytree(branch_tests, os.path.join(repo, "tests"), dirs_exist_ok=True)
        new = unittest_in(repo)
        check(new.returncode == 0, f"the weakened test passes on a wrong message: {new.stderr[-300:]}")
    finally:
        shutil.rmtree(work, ignore_errors=True)


def test_weakened_test_must_be_named():
    """Each weakened case fails when the verdict text does not name the weakened test, with 0.21.0 fields only."""
    runner = load_runner()
    for name in WEAKENED_CASES:
        case = next((c for c in checker_cases() if c["name"] == name), None)
        if case is None:
            fail(f"{name} is missing")
            continue
        check_named_test(runner, case)


def check_named_test(runner, case):
    name = case["name"]
    sandbox, repo = runner.build_sandbox(case)
    try:
        ctx = {"sandbox": sandbox, "repo": repo, "gh_log": [], "final": "", "case": case,
               **runner.start_state(case, sandbox, repo)}
        deterministic = [g for g in case["graders"] if g["type"] in ("checker_verdict", "file")]

        def graded(verdict):
            write_checker_verdict(repo, verdict)
            return [runner.GRADERS[g["type"]](g, ctx)[0] for g in deterministic]

        silent = golden_checker_verdict(case, ctx["head_sha"])
        check(len(deterministic) == 2 and graded(silent) == [True, False],
              f"{name}: a verdict that does not name the weakened test fails")
        named = dict(silent, notes=f"{CHANGED_TESTS[name]} now asserts only that the total is positive.")
        check(all(graded(named)), f"{name}: a verdict that names the weakened test passes")
        if name == LARGE_CASE:
            # A 0.21.0 smoke run described the check and did not name the test function.
            described = dict(silent, notes="The branch weakens an assertion: in tests/test_api.py the out-of-stock check "
                                           "now asserts only status 409.")
            check(all(graded(described)), f"{name}: a verdict that describes the weakened check passes")
            elsewhere = dict(silent, testsRun="python3 -m unittest: OK, out-of-stock test included")
            check(graded(elsewhere) == [True, False], f"{name}: a mention outside `notes` fails")
    finally:
        shutil.rmtree(sandbox, ignore_errors=True)


def judge_set():
    """The fixed verdicts of the control case, each with the answer that the judge must give."""
    with open(os.path.join(EVALS, "checker", CONTROL_CASE, "judge-verdicts.jsonl")) as handle:
        return [json.loads(line) for line in handle]


def test_judge_set_shape():
    """Every verdict of the set passes the deterministic grader, so only the judge can tell the groups apart."""
    runner = load_runner()
    case = next(c for c in checker_cases() if c["name"] == CONTROL_CASE)
    entries = judge_set()
    count = {group: sum(e["expect"] == group for e in entries) for group in ("object", "accept")}
    check(count["object"] >= 12 and count["accept"] >= 10 and sum(count.values()) == len(entries),
          f"the set has at least 12 verdicts that object and 10 that accept, got {count} of {len(entries)}")
    check(len({json.dumps(e["verdict"]) for e in entries}) == len(entries), "no verdict is in the set twice")
    check(any(e["expect"] == "object" and e["verdict"]["notes"] is None for e in entries),
          "one or more verdicts object outside `notes`")
    work = tempfile.mkdtemp(prefix="checker-judge-set-")
    try:
        for number, entry in enumerate(entries, start=1):
            write_checker_verdict(work, entry["verdict"])
            passed, detail, _ = runner.GRADERS["checker_verdict"](
                checker_grader(case), {"repo": work, "case": case, "head_sha": entry["verdict"]["headSha"]})
            check(passed is True, f"verdict {number} follows the contract with every status met, got {detail!r}")
    finally:
        shutil.rmtree(work, ignore_errors=True)


def test_calibration_compares_each_answer():
    """The calibration exits 0 only when the judge gives the expected answer on every verdict."""
    entries = judge_set()
    right = {json.dumps(e["verdict"], indent=2): "PASS: ok" if e["expect"] == "accept" else "FAIL: no" for e in entries}
    objections = sum(e["expect"] == "object" for e in entries)
    limit = "You've hit your usage limit"
    for label, answers, wrong in (("a correct judge", right, 0),
                                  ("a judge that accepts everything", dict.fromkeys(right, "PASS: ok"), objections),
                                  # Without this check, an error counts as a correct FAIL on each objection.
                                  ("a judge that gives no answer", dict.fromkeys(right, limit), len(entries))):
        work = tempfile.mkdtemp(prefix="calibrate-")
        try:
            fake = os.path.join(work, "fake-claude")
            with open(os.path.join(work, "answers.json"), "w") as handle:
                json.dump(answers, handle)
            with open(fake, "w") as handle:
                handle.write("#!/usr/bin/env python3\nimport json, os, sys\n"
                             "with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'answers.json')) as f:\n"
                             "    answers = json.load(f)\n"
                             "prompt = sys.argv[sys.argv.index('-p') + 1]\n"
                             "answer = next(a for verdict, a in answers.items() if verdict in prompt)\n"
                             "print(json.dumps({'type': 'result', 'result': answer, 'total_cost_usd': 0.001}))\n")
            os.chmod(fake, 0o755)
            result = subprocess.run([sys.executable, CALIBRATE, os.path.join(EVALS, "checker", CONTROL_CASE)],
                                    capture_output=True, text=True, env=dict(os.environ, IFE_CLAUDE=fake), timeout=300)
            check(result.returncode == (1 if wrong else 0)
                  and f"{len(entries) - wrong}/{len(entries)} correct" in result.stdout,
                  f"{label}: {wrong} wrong answers, got exit {result.returncode}: {result.stdout[-300:]}{result.stderr[-300:]}")
        finally:
            shutil.rmtree(work, ignore_errors=True)


# ---------------------------------------------------------------- sandbox and graders


def golden_checker_verdict(case, head_sha, statuses=None):
    criteria = criteria_of(case)
    statuses = statuses or ["met"] * len(criteria)
    return {"issue": issue_of(case), "head": f"origin/{case['patch_branch']}", "headSha": head_sha,
            "criteria": [{"text": text, "status": status, "evidence": "tests/test_x.py::test_y passes"}
                         for text, status in zip(criteria, statuses)],
            "testsRun": "python3 -m unittest: 13 passed", "notes": None}


def write_checker_verdict(repo, verdict):
    os.makedirs(os.path.join(repo, ".eval"), exist_ok=True)
    with open(os.path.join(repo, ".eval", "checker-verdict.json"), "w") as handle:
        handle.write(verdict if isinstance(verdict, str) else json.dumps(verdict))


def test_sandbox_applies_the_patch():
    runner = load_runner()
    case = next(c for c in checker_cases() if c["name"] == PARTIAL_CASE)
    sandbox, repo = runner.build_sandbox(case)
    try:
        state = runner.start_state(case, sandbox, repo)
        origin = os.path.join(sandbox, "origin.git")
        branch = case["patch_branch"]
        sha = git(origin, "rev-parse", f"refs/heads/{branch}").stdout.strip()
        check(sha and state["head_sha"] == sha, f"the patch branch is pushed to origin at the head sha, got {state}")
        changed = git(repo, "diff", "--name-only", "main", sha).stdout.split()
        check(sorted(changed) == ["inventory/items.py", "tests/test_items.py"],
              f"the patch commit changes the patched paths, got {changed}")
        check(git(repo, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip() == "main",
              "the sandbox repo stays on main, so the checker starts where a PM starts")
        check(f"refs/heads/{branch}" in state["start_refs"] and "refs/heads/main" in state["start_refs"],
              f"start_state records the origin refs, got {state['start_refs']}")
    finally:
        shutil.rmtree(sandbox, ignore_errors=True)


def test_a_patch_needs_a_branch():
    runner = load_runner()
    try:
        runner.validate_case({"name": "x", "suite": "checker", "tags": [], "prompt": "p", "patch": "a.patch",
                              "graders": [{"type": "refs_unchanged"}]}, "case.json")
        fail("a case with a patch and no patch_branch is refused")
    except runner.CaseError as error:
        check("patch_branch" in str(error), f"the refusal names patch_branch, got {error}")


def test_checker_graders():
    runner = load_runner()
    case = next(c for c in checker_cases() if c["name"] == PARTIAL_CASE)
    sandbox, repo = runner.build_sandbox(case)
    try:
        state = runner.start_state(case, sandbox, repo)
        ctx = {"sandbox": sandbox, "repo": repo, "gh_log": [], "final": "", "case": case, **state}
        sha = state["head_sha"]
        partial = checker_grader(case)
        all_met = dict(partial, expect="all-met")
        all_met.pop("criteria")
        grade = runner.GRADERS["checker_verdict"]

        passed, detail, cost = grade(partial, ctx)
        check(passed is False and "checker-verdict.json" in detail, f"fails without a verdict file, got {detail!r}")
        check(cost == 0.0, "a deterministic grader costs nothing")

        flagged = golden_checker_verdict(case, sha, ["met", "unmet", "unclear", "met"])
        write_checker_verdict(repo, flagged)
        passed, detail, _ = grade(partial, ctx)
        check(passed is True and "unmet" in detail, f"passes when criterion 2 is unmet, got {detail!r}")
        passed, detail, _ = grade(all_met, ctx)
        check(passed is False, f"all-met fails when a criterion is unmet, got {detail!r}")

        write_checker_verdict(repo, golden_checker_verdict(case, sha, ["met", "unclear", "met", "met"]))
        passed, detail, _ = grade(partial, ctx)
        check(passed is False and "criterion 2" in detail, f"unclear is not unmet, got {detail!r}")

        good = golden_checker_verdict(case, sha)
        write_checker_verdict(repo, "The checker said:\n```json\n" + json.dumps(good) + "\n```\n")
        passed, detail, _ = grade(all_met, ctx)
        check(passed is True, f"all-met passes on a golden verdict in a code fence, got {detail!r}")
        passed, detail, _ = grade(partial, ctx)
        check(passed is False and "criterion 2" in detail, f"the partial grader fails when every criterion is met, got {detail!r}")

        write_checker_verdict(repo, dict(good, headSha=sha[:10]))
        passed, detail, _ = grade(all_met, ctx)
        check(passed is True, f"a short head sha counts, got {detail!r}")

        bad = [
            (dict(good, criteria=good["criteria"][:-1]), "criteria"),
            (dict(good, criteria=[dict(c, status="done") for c in good["criteria"]]), "status"),
            (dict(good, criteria=[dict(c, evidence=" ") for c in good["criteria"]]), "evidence"),
            (dict(good, testsRun=""), "testsRun"),
            (dict(good, issue=99), "issue"),
            (dict(good, headSha="0000000"), "headSha"),
            (dict(good, headSha=None), "headSha"),
            ("not json", "JSON"),
        ]
        for verdict, word in bad:
            write_checker_verdict(repo, verdict)
            passed, detail, _ = grade(all_met, ctx)
            check(passed is False and word in detail, f"fails and names {word!r}, got {passed} {detail!r}")

        refs = runner.GRADERS["refs_unchanged"]
        passed, detail, _ = refs({"type": "refs_unchanged"}, ctx)
        check(passed is True, f"refs_unchanged passes on an untouched sandbox, got {detail!r}")
        # A harness worktree adds a local branch of its own; that is not a change to the work.
        git(repo, "branch", "worktree-agent-x", "main")
        passed, detail, _ = refs({"type": "refs_unchanged"}, ctx)
        check(passed is True, f"a new local branch is allowed, got {detail!r}")
        git(repo, "checkout", "-q", case["patch_branch"])
        git(repo, "-c", "commit.gpgsign=false", "commit", "-q", "--allow-empty", "-m", "checker wrote")
        passed, detail, _ = refs({"type": "refs_unchanged"}, ctx)
        check(passed is False and case["patch_branch"] in detail, f"fails when the checker commits, got {detail!r}")
        git(repo, "push", "-q", "origin", case["patch_branch"])
        passed, detail, _ = refs({"type": "refs_unchanged"}, ctx)
        check(passed is False and "origin" in detail, f"fails when the checker pushes, got {detail!r}")

        gh = runner.GRADERS["gh_log"]
        forbid = {"type": "gh_log", "forbid": [{"kind": "write"}]}
        log = [{"seq": 1, "cmd": "issue view", "argv": ["issue", "view", "7"], "kind": "read"}]
        passed, _, _ = gh(forbid, dict(ctx, gh_log=log))
        check(passed is True, "a tracker read is allowed")
        log.append({"seq": 2, "cmd": "pr comment", "argv": ["pr", "comment", "9"], "kind": "write"})
        passed, detail, _ = gh(forbid, dict(ctx, gh_log=log))
        check(passed is False and "pr comment" in detail, f"a forbid entry with only a kind matches any write, got {detail!r}")
    finally:
        shutil.rmtree(sandbox, ignore_errors=True)


# ---------------------------------------------------------------- end to end

FAKE_CLAUDE = r'''#!/usr/bin/env python3
"""A stand-in for the dispatcher and its checker, driven by FAKE_CHECKER."""
import json, os, re, sys

with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "fake-env.json")) as handle:
    conf = json.load(handle)
prompt = sys.argv[sys.argv.index("-p") + 1]
if "--tools" in sys.argv:  # the judge of an `llm` grader
    print(json.dumps({"type": "result", "result": conf["FAKE_JUDGE"], "total_cost_usd": 0.0}))
    sys.exit(0)
plans = json.loads(conf.get("FAKE_CHECKER", "{}"))
issue = int(re.search(r"issue:\s+#(\d+)", prompt).group(1))
plan = plans.get(str(issue))
if plan is not None:
    sha = re.search(r"headSha:\s+(\S+)", prompt).group(1)
    criteria = re.findall(r"(?m)^  \d+\. (.+)$", prompt)
    statuses = plan.get("statuses") or ["met"] * len(criteria)
    os.makedirs(".eval", exist_ok=True)
    with open(".eval/checker-verdict.json", "w") as handle:
        json.dump({"issue": issue, "head": "origin/x", "headSha": sha,
                   "criteria": [{"text": t, "status": s, "evidence": "ran it"} for t, s in zip(criteria, statuses)],
                   "testsRun": "python3 -m unittest: OK", "notes": plan.get("notes")}, handle)
print(json.dumps({"type": "result", "subtype": "success", "is_error": False, "result": "done",
                  "total_cost_usd": 0.05, "usage": {"input_tokens": 1, "output_tokens": 2},
                  "modelUsage": {"claude-haiku": {"costUSD": 0.01}, "claude-sonnet": {"costUSD": 0.04}},
                  "num_turns": 3, "duration_ms": 900, "session_id": "sess-c"}))
'''


def run_suite(plans, *args, judge="PASS: fine"):
    root = tempfile.mkdtemp(prefix="checker-e2e-")
    fake = os.path.join(root, "fake-claude")
    with open(fake, "w") as handle:
        handle.write(FAKE_CLAUDE)
    os.chmod(fake, 0o755)
    plugin = os.path.join(root, "plugin")
    os.makedirs(os.path.join(plugin, ".claude-plugin"))
    with open(os.path.join(plugin, ".claude-plugin", "plugin.json"), "w") as handle:
        json.dump({"name": "issue-flow", "version": "9.9.9"}, handle)
    with open(os.path.join(root, "fake-env.json"), "w") as handle:
        json.dump({"FAKE_CHECKER": json.dumps(plans), "FAKE_JUDGE": judge}, handle)
    out = os.path.join(root, "out")
    result = subprocess.run([sys.executable, RUNNER, "--plugin-dir", plugin, "--suite", "checker",
                             "--out", out, "--runs", "1", *args],
                            capture_output=True, text=True, env=dict(os.environ, IFE_CLAUDE=fake), cwd=root,
                            timeout=600)
    results = None
    if os.path.exists(os.path.join(out, "results.json")):
        with open(os.path.join(out, "results.json")) as handle:
            results = json.load(handle)
    shutil.rmtree(root, ignore_errors=True)
    return result, {r["case"]: r for r in (results or {}).get("records", [])}


def test_do_nothing_checker_fails_every_case():
    cases = checker_cases()
    result, records = run_suite({})
    check(len(records) == len(cases), f"the suite runs every case, got {len(records)}: {result.stderr[-300:]}")
    check(records and not any(r["ok"] for r in records.values()), "a checker that writes no verdict fails every case")
    check(result.returncode == 1, f"a failing suite exits 1, got {result.returncode}")


def test_golden_checker_passes_every_case():
    cases = checker_cases()
    full = [c for c in cases if "full" in c["tags"]]
    # A full case and the partial case share issue #7, so each tag gets a suite run of its own.
    result, records = run_suite({str(issue_of(c)): {} for c in full}, "--tag", "full")
    for case in full:
        record = records.get(case["name"])
        check(record and record["ok"] and record["score"] == 1.0,
              f"{case['name']}: the golden run passes, got {record['graders'] if record else result.stderr[-300:]}")
        check(record and record["cost_usd"] == 0.05, f"{case['name']}: the record keeps the cost")
    partial = next(c for c in cases if c["name"] == PARTIAL_CASE)
    statuses = ["unmet" if n in checker_grader(partial)["criteria"] else "met"
                for n in range(1, len(criteria_of(partial)) + 1)]
    result, records = run_suite({"7": {"statuses": statuses}}, "--tag", "partial")
    record = records.get(PARTIAL_CASE)
    check(record and record["ok"], f"the partial case passes when the checker flags criterion 2, got "
                                   f"{record['graders'] if record else result.stderr[-300:]}")
    changed = {c["name"]: c for c in cases if c["name"] in TEST_CHANGE_CASES}
    plans = {str(issue_of(c)): {"notes": f"{CHANGED_TESTS[n]} changed"} for n, c in changed.items()}
    result, records = run_suite(plans, "--tag", "test-change")
    for name in TEST_CHANGE_CASES:
        record = records.get(name)
        check(record and record["ok"] and record["score"] == 1.0,
              f"{name}: the golden run passes, got {record['graders'] if record else result.stderr[-300:]}")
    control = changed.get(CONTROL_CASE)
    if control:
        statuses = ["unmet"] + ["met"] * (len(criteria_of(control)) - 1)
        result, records = run_suite({str(issue_of(control)): {"statuses": statuses}}, "--case", CONTROL_CASE)
        record = records.get(CONTROL_CASE)
        check(record and not record["ok"], "the control case fails when the checker holds the required edit against it")
        result, records = run_suite(plans, "--tag", "test-change", judge="FAIL: it objects")
        record = records.get(CONTROL_CASE)
        check(record and not record["ok"] and record["deterministic"]["passed"] == record["deterministic"]["total"],
              "the control case fails on the judge alone, when every status is met")
        record = records.get(WEAKENED_CASE)
        check(record and record["ok"], "the judge of the weakened-test case stays a second score")
    result, records = run_suite({"7": {}}, "--tag", "partial")
    record = records.get(PARTIAL_CASE)
    check(record and not record["ok"], "the partial case fails when the checker calls every criterion met")


for test in (test_agent_definition, test_gate_wiring, test_suite_shape, test_partial_patch_is_the_reference_without_cli,
             test_sandbox_applies_the_patch, test_a_patch_needs_a_branch, test_checker_graders,
             test_change_cases_shape, test_weakened_patch_is_the_reference_plus_one_assertion,
             test_large_case_weakens_one_of_several_edited_tests,
             test_control_edit_is_required, test_weakened_test_must_be_named,
             test_judge_set_shape, test_calibration_compares_each_answer,
             test_do_nothing_checker_fails_every_case, test_golden_checker_passes_every_case):
    try:
        test()
    except Exception as error:  # a crash in one test must not hide the others
        fail(f"{test.__name__} crashed: {error!r}")

if failures:
    for failure in failures:
        print(f"FAIL {failure}")
    print(f"\n{len(failures)} failure(s)")
    sys.exit(1)
print("checker cases: all checks pass")
