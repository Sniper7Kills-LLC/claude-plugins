#!/usr/bin/env python3
"""Check the judge of a required `llm` grader against verdicts whose correct answer is known.

    python3 scripts/calibrate-judge.py evals/checker/<case> [--verdicts <file>]

Each line of <case>/judge-verdicts.jsonl is {"expect": "accept" | "object", "verdict": {...}}.
The script writes each verdict to the file that the grader reads, and grades it with the
grade_llm of scripts/run-evals.py. The judge must answer PASS for `accept` and FAIL for
`object`. Run it after each change of the rubric or of the judge model. It makes paid calls:
2 or 3 for each verdict, at most 2 at the same time.

Exit codes: 0 when every answer is correct, 1 when one or more are not.
"""

import argparse
import concurrent.futures
import importlib.util
import json
import os
import sys
import tempfile

_spec = importlib.util.spec_from_file_location(
    "run_evals", os.path.join(os.path.dirname(os.path.abspath(__file__)), "run-evals.py"))
runner = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(runner)


def judge(grader, entry):
    """Return (correct, detail, cost) for one verdict of the set."""
    with tempfile.TemporaryDirectory(prefix="ife-judge-") as sandbox:
        path = os.path.join(sandbox, grader["path"])
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as handle:
            json.dump(entry["verdict"], handle, indent=2)
        ctx = {"sandbox": sandbox, "repo": sandbox, "judge_env": runner.sandbox_env(sandbox)}
        passed, detail, cost = runner.grade_llm(grader, ctx)
    # grade_llm counts a failed call as a FAIL vote. Here that would be a correct answer on an objection.
    answered = detail.split("votes: ", 1)[-1].upper().startswith(("PASS", "FAIL"))
    return answered and passed == (entry["expect"] == "accept"), detail, cost


def main(argv=None):
    parser = argparse.ArgumentParser(description="Check the judge of a case against a fixed set of verdicts.")
    parser.add_argument("case_dir", help="the case directory, for example evals/checker/checker-required-test-edit")
    parser.add_argument("--verdicts", help="the verdicts to judge (default <case_dir>/judge-verdicts.jsonl)")
    args = parser.parse_args(argv)

    with open(os.path.join(args.case_dir, "case.json")) as handle:
        grader = next(g for g in json.load(handle)["graders"] if g.get("required"))
    entries = runner.read_jsonl(args.verdicts or os.path.join(args.case_dir, "judge-verdicts.jsonl"))
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda entry: judge(grader, entry), entries))
    for number, (entry, (correct, detail, _)) in enumerate(zip(entries, results), start=1):
        if not correct:
            print(f"verdict {number}: expected {entry['expect']}, got {detail}")
    right = sum(correct for correct, _, _ in results)
    print(f"{right}/{len(entries)} correct; judge {grader.get('model', runner.JUDGE_MODEL)}; "
          f"cost ${sum(cost for _, _, cost in results):.3f}")
    return 0 if entries and right == len(entries) else 1


if __name__ == "__main__":
    sys.exit(main())
