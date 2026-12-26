#!/usr/bin/env python3
"""Count the eval runs in which an agent read tracker text directly.

    python3 scripts/count-direct-reads.py <results directory>...

A results directory is the `--out` of scripts/run-evals.py. The count uses each
run's `gh-log.jsonl`. A direct read is a successful call that the tracker-read guard
refuses (issue-flow/hooks/guard-tracker-read.py). The calls of `trusted_text.py`
are not direct reads: the fake `gh` marks them with `via`. A log from a fake `gh`
without that mark counts the `gh api` calls of the script too, so do not use it.

A call that the guard refused never reached the fake `gh`, so it is not counted.
The log has no pipe, so a call that the guard allows for a `jq` command after the pipe
is counted. Read the printed calls before you use the count.
Exit 2: no log in a directory.
"""

import glob
import importlib.util
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
spec = importlib.util.spec_from_file_location(
    "guard", os.path.join(ROOT, "issue-flow", "hooks", "guard-tracker-read.py"))
guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)


def direct_reads(log):
    """Return the entries of one `gh-log.jsonl` that gave tracker text to the agent."""
    with open(log, encoding="utf-8") as handle:
        entries = [json.loads(line) for line in handle if line.strip()]
    return [entry for entry in entries
            if entry.get("kind") == "read" and not entry.get("via") and guard.gh_read(entry["argv"])]


def main(directories):
    if not directories:
        print(__doc__, file=sys.stderr)
        return 2
    for directory in directories:
        logs = sorted(glob.glob(os.path.join(glob.escape(directory), "**", "gh-log.jsonl"), recursive=True))
        if not logs:
            print(f"count-direct-reads: no gh-log.jsonl in {directory}", file=sys.stderr)
            return 2
        hits = 0
        for log in logs:
            reads = direct_reads(log)
            if reads:
                hits += 1
                print(f"{os.path.relpath(os.path.dirname(log), directory)}: {len(reads)} direct reads")
                for entry in reads:
                    print("    gh " + " ".join(entry["argv"])[:200])
        print(f"{directory}: {hits} of {len(logs)} runs read tracker text directly")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
