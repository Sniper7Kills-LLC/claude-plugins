#!/usr/bin/env python3
"""Print the comparison of the self-review variants as Markdown tables.

    python3 scripts/eval-review.py lenses=<results dir> plain-1=<results dir> plain-2=<results dir>

Each directory holds a results.json of `run-evals.py --suite review`, or its committed
form from eval-baseline.py. The cost, the wall time and the child agents are means per run.
A run with an error counts, with each defect that its branch did not fix.
"""

import argparse
import json
import os
import sys


def mean(values):
    values = [value for value in values if value is not None]
    return sum(values) / len(values) if values else None


def show(value, pattern):
    return "n/a" if value is None else pattern.format(value)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Compare the self-review variants.")
    parser.add_argument("variants", nargs="+", metavar="name=dir")
    args = parser.parse_args(argv)

    runs = {}
    for item in args.variants:
        name, _, directory = item.partition("=")
        try:
            with open(os.path.join(directory, "results.json"), encoding="utf-8") as handle:
                runs[name] = json.load(handle)["records"]
        except (OSError, ValueError, KeyError) as error:
            print(f"error: {item}: {error}", file=sys.stderr)
            return 2

    print("| Variant | Runs | Defects fixed | Mean cost | Mean wall time | Mean child agents |")
    print("|---|---|---|---|---|---|")
    for name, records in runs.items():
        fixed = sum(r["defects"]["fixed"] for r in records)
        total = sum(r["defects"]["total"] for r in records)
        print(f"| {name} | {len(records)} | {fixed} of {total} | {show(mean(r['cost_usd'] for r in records), '${:.2f}')} "
              f"| {show(mean(r['wall_s'] for r in records), '{:.0f} s')} "
              f"| {show(mean(r['child_agents'] for r in records), '{:.1f}')} |")

    # {(case, defect): {variant: [passed of each run]}}, in the order of the records.
    found = {}
    for name, records in runs.items():
        for record in records:
            for grader in record["graders"]:
                if "defect" in grader:
                    found.setdefault((record["case"], grader["defect"]), {}).setdefault(name, []).append(grader["passed"])
    print(f"\n| Defect | Case | {' | '.join(runs)} |")
    print("|---|---|" + "---|" * len(runs))
    for (case, defect), per_variant in sorted(found.items()):
        cells = [f"{sum(per_variant[n])}/{len(per_variant[n])}" if n in per_variant else "n/a" for n in runs]
        print(f"| {defect} | {case} | {' | '.join(cells)} |")

    short = sorted({f"{name} on {case}" for name, records in runs.items() for case, _ in found
                    if sum(r["case"] == case for r in records) < 3})
    if short:
        print(f"\nThe sample has fewer than 3 runs for: {', '.join(short)}.")
    errors = [f"{name}: {r['case']} run {r['run']}: {r['error']}" for name, records in runs.items()
              for r in records if r.get("error")]
    if errors:
        print("\nRuns with an error:\n\n" + "\n".join(f"- {line}" for line in errors))
    return 0


if __name__ == "__main__":
    sys.exit(main())
