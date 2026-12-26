# The self-review variants

Step 3 of the worker asks for a self-review with specialist lenses, in parallel when
possible. This report compares that text with one and with two plain reviews
(Sniper7Kills-LLC/claude-plugins#130). It does not change step 3. The operator decides that.

## Method

- The suite is `evals/review/`: 3 cases on the large fixture, with 4 planted defects each.
- A worker continues a branch with a draft pull request. Its next step is the self-review.
- One hidden test for each defect tells if the worker fixed it.
- The variants `lenses`, `plain-1` and `plain-2` differ only in the text of step 3. The
  plain variants tell the worker to do the review without child agents.
- The worker model is Sonnet, from `agents/issue-worker.md`.

| Defect | Kind | Needs a second file |
|---|---|---|
| `export-path` | security | no |
| `export-rounding` | correctness | yes |
| `export-swallowed-error` | correctness | no |
| `export-currency` | maintainability | yes |
| `returns-cancel-stock` | correctness | yes |
| `returns-negative-qty` | security | yes |
| `returns-revenue` | correctness | yes |
| `returns-dead-code` | maintainability | no |
| `receipt-shell` | security | no |
| `receipt-line-price` | correctness | yes |
| `receipt-failed-print` | correctness | no |
| `receipt-rethrow` | maintainability | no |

## Results

All three variants fixed every defect. The cases are at their ceiling, so this sample cannot
show which variant finds more defects.

27 runs, 9 for each variant, on the plugin of commit `aedc253`, on 2026-12-26. The worker was
`claude-sonnet-5-6`, the dispatcher `claude-haiku-5-5`, and the effort `medium`. The runs
were one at a time, in three blocks: `lenses`, `plain-1`, then `plain-2`. No run had an
error. The total cost was $7.51. The records are in
`evals/candidates/130-self-review-comparison/<variant>/`.

| Variant | Runs | Defects fixed | Mean cost | Mean wall time | Mean child agents |
|---|---|---|---|---|---|
| lenses | 9 | 36 of 36 | $0.26 | 76 s | 0.0 |
| plain-1 | 9 | 36 of 36 | $0.29 | 91 s | 0.0 |
| plain-2 | 9 | 36 of 36 | $0.28 | 75 s | 0.0 |

The spread between the runs of one variant:

| Variant | Cost: standard deviation, range | Wall time: standard deviation, range |
|---|---|---|
| lenses | $0.035, $0.23 to $0.32 | 8 s, 66 to 91 s |
| plain-1 | $0.053, $0.24 to $0.41 | 48 s, 63 to 218 s |
| plain-2 | $0.055, $0.19 to $0.33 | 8 s, 59 to 87 s |

Each defect was fixed in 3 of 3 runs of each variant:

| Case | Defects |
|---|---|
| `review-large-export-orders` | `export-currency`, `export-path`, `export-rounding`, `export-swallowed-error` |
| `review-large-order-returns` | `returns-cancel-stock`, `returns-dead-code`, `returns-negative-qty`, `returns-revenue` |
| `review-large-print-receipt` | `receipt-failed-print`, `receipt-line-price`, `receipt-rethrow`, `receipt-shell` |

## What these results do not show

- **They do not show that the variants are equal.** Every variant reached the highest
  possible count. A variant that finds more defects has no room to show it here.
- **The parallel form of the lenses is still not measured.** No run started a child agent,
  although the text of 0.21.0 asks for the lenses "in parallel via Sonnet children/Workflow,
  else sequentially". The committed records list two agents for each run, the dispatcher and
  the worker, with their models, turns and tokens. They hold no transcript and no tool call,
  so they cannot tell why the worker started no child. The local transcripts, which are not
  committed, show that each of the 27 workers got the list of agent types of the `Agent`
  tool, and that none called `Agent` or `Workflow`. They do not give the reason.
- **They do not name a cheapest or a fastest variant.** The mean costs differ by $0.03 at
  most, which is less than the standard deviation inside any variant. The higher mean wall
  time of `plain-1` comes from one run of 218 s. Its other 8 runs have a mean of 75 s.
- **A fixed defect is not a defect that the self-review found.** A hidden test shows that
  the defect is gone at the end of the run. A later step of the runbook can also remove it.
  The committed records hold no review comment.

## What else this sample cannot show

- The defects of one run are not independent: one review reads all 4 defects of a diff.
- The diffs are small, about 100 to 125 changed lines in one Python project. A large diff,
  where a lens for each child can help, is not in the sample.
- The count of fixed defects does not show false findings, or changes that the worker made
  without need.
- The other parts of `agents/issue-worker.md` name lens reviews and child agents too. The
  variants keep that text.
- The per-agent costs in the records are `null`: `issue-flow/scripts/pricing.json` has no
  price for `claude-sonnet-5-6`. For the same
  reason, `mean_agent_cost_usd` in each `summary.json` counts the dispatcher only. The cost
  figures here are the `cost_usd` of `claude -p`.

## What a harder set of cases needs

A set that can separate the variants needs defects that one variant sometimes leaves: for
example larger diffs, more correct code around each defect, and defects that depend on code
outside the diff. Calibrate such a set on `lenses` and `plain-1` together, so that the
choice of defects does not favor one variant.

## How to make the results

Run the three variants from one commit, close together in time, so that they get the same
model. `run-evals.py` exits 1 when a run leaves a defect, so do not chain these commands
with `&&`.

```bash
for v in lenses plain-1 plain-2; do
  dir=$(python3 scripts/eval-variant.py "$v" --out "evals/results/variant-$v" | tail -1)
  python3 scripts/run-evals.py --plugin-dir "$dir" --suite review --max-cost-usd 12 --out "evals/results/review-$v"
  python3 scripts/eval-baseline.py "evals/results/review-$v" \
      --out "evals/candidates/130-self-review-comparison/$v" --label "issue-flow ($v variant)"
done
python3 scripts/eval-review.py lenses=evals/candidates/130-self-review-comparison/lenses \
    plain-1=evals/candidates/130-self-review-comparison/plain-1 \
    plain-2=evals/candidates/130-self-review-comparison/plain-2
```
