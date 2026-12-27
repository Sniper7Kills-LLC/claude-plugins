#!/usr/bin/env python3
"""Make the plugin directory of one self-review variant from its committed patch.

    python3 scripts/eval-variant.py lenses|plain-1|plain-2 --out <new directory>

It copies issue-flow/ to <out>/issue-flow and applies evals/review/variants/<variant>.patch
there. The last line of the output is the plugin directory, for `run-evals.py --plugin-dir`.
The exit code is 0, or 2 for an unknown variant, an existing <out> or a patch that does not apply.
"""

import argparse
import os
import shutil
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VARIANTS = os.path.join(ROOT, "evals", "review", "variants")


def main(argv=None):
    names = sorted(name[: -len(".patch")] for name in os.listdir(VARIANTS) if name.endswith(".patch"))
    parser = argparse.ArgumentParser(description="Make the plugin directory of a self-review variant.")
    parser.add_argument("variant", choices=names)
    parser.add_argument("--out", required=True, help="a directory that does not exist yet")
    args = parser.parse_args(argv)

    out = os.path.realpath(args.out)
    if os.path.exists(out):
        print(f"error: {out} already exists", file=sys.stderr)
        return 2
    plugin = os.path.join(out, "issue-flow")
    shutil.copytree(os.path.join(ROOT, "issue-flow"), plugin, ignore=shutil.ignore_patterns("__pycache__"))
    # The ceiling stops git from finding a repository above <out>. Inside one, `git apply`
    # skips every path of the patch and still exits 0.
    applied = subprocess.run(["git", "apply", "--allow-empty", os.path.join(VARIANTS, args.variant + ".patch")],
                             cwd=out, capture_output=True, text=True,
                             env=dict(os.environ, GIT_CEILING_DIRECTORIES=os.path.dirname(out)))
    if applied.returncode != 0:
        shutil.rmtree(out)
        print(f"error: {args.variant}.patch does not apply: {applied.stderr.strip()}", file=sys.stderr)
        return 2
    print(plugin)
    return 0


if __name__ == "__main__":
    sys.exit(main())
