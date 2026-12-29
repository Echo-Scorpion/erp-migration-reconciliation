# Reconcile one part at one cutoff

**Question.** Did a conversion preserve the location, lot and timing of the stock? An equal plant-wide count can conceal a moved lot, a wrong destination, or a discrepancy that a later transfer cancels.

## Input contract

Read `input.json` from the selected directory. A packet describes a single `part`. Keep all identifiers, including `0007`, as text. A `cutoff` and every event `at` are UTC timestamps with second precision and a trailing Z. The cutoff is inclusive.

- `units` is the part-specific conversion to individual pieces. Multiply a movement's positive whole `qty` by the declared positive integer factor. A mapping of BOX to 12 is specific to this example. Never supply a missing conversion from a default.
- `opening` supplies common initial counts by `lot` and `location` in `ea`. `observed` supplies independently exported target closing counts at the cutoff. Both are complete in the fixtures. Absent balance keys represent zero. Reject duplicated balance keys. The string `TRANSIT` is a distinct location.
- `source` is the reference journal. `target` is the imported journal. An empty list is known empty history. A null target means no target history was provided.
- An event has a stable `event` ID, timestamp, lot, source location `from`, destination `to`, quantity and unit. A null endpoint is outside the inventory boundary. A receipt adds, an issue subtracts, and a transfer does both in one step. A reversal is represented by one explicit inverse movement. Never subtract the original a second time.

## Procedure

1. Select each side through the cutoff. Sort by `(at, event)`. Reject duplicate event IDs on the same side. Normalize each side to signed piece movements keyed by `(lot, location)`. Preserve directions, IDs and timestamps. Exclude later arrivals from this run.
2. Replay from the same opening state separately. Find the first unequal normalized event in ordered histories, including a missing or additional event. If the ordered IDs differ, report the earlier key of the competing events. If one history ends first, use the next event from the other side. Equal piece movements in different units agree.
3. For each balance key in the union, compare expected source close, replayed target close when available, and observed target close. Include a row if any available quantity differs. Sort by lot, then location. Include missing balances as zero. A missing *journal* has unknown replay, represented by null.
4. Count all locations, including transit, toward the part total. Treat any shortfall in one location and surplus in another as separate findings. Preserve the first divergent event even if later changes restore equality.

## Result and interpretation

| Field | Meaning |
| --- | --- |
| `status` | `match` if all three views and event histories agree. `review` on any difference with target history. `snapshot_only` whenever the target journal is unavailable. |
| `part` | The exact input ID. |
| `expected_total_ea`, `observed_total_ea` | Reference close and observed close across all lots and locations. |
| `first_divergence` | First differing event ID. Use null for matching journals or unavailable history. A stale closing export alone cannot identify a bad event. |
| `differences` | Ordered objects with `lot`, `location`, `expected_ea`, `replayed_ea` and `observed_ea`. |

An unknown conversion yields only `status = invalid`, `code = unknown_unit`, `side` and `event`. If more than one is missing, inspect the source first, then the target in event order. Reject additional invalid shapes with an actionable diagnostic.

## Examples worth explaining

Two boxes of 12 enter A. Six move to B. If the target sends six to C, both totals equal 24, but B lacks six and C has six extra. A final receipt cancellation can leave both journals at zero and the stored balance at 24. With no target journal, report observed discrepancies and leave the cause open. An exact-cutoff transit dispatch counts even when the receipt is a day later.

Keep the comparison pure and expose a separate report renderer. A match proves agreement for this packet only. People responsible for the migration decide whether to proceed. Valuation, opening-balance disputes, unaligned IDs and live cutover are outside this contract. The separate [batch order checks](docs/operations.md) cover work in progress under a declared set of orders.

## Command-line contract and verification

Read the single directory argument in [the example command](README.md#first-milestone). It may be an absolute path containing spaces. Use only the files in that directory. Preserve the inputs. The directory name has no domain meaning. Emit exactly one UTF-8 JSON object on stdout. Send human diagnostics to stderr. Expected business findings and documented invalid packets produce their specified JSON with exit code zero. Unknown file, shape or runtime failures outside this profile should return a nonzero exit and a useful diagnostic.

`python verify.py` checks readability, including paired files, CSV shape and duplicate JSON keys. `python verify.py --run python app.py` runs the implementation separately on fresh copies of all 8 input sets. Object key order is immaterial. Field presence, values, JSON types and array order must agree. The harness checks input preservation. The 30-second per-example allowance applies only to this tiny acceptance suite.

The [cutoff regression test](tests/test_contract.py) adds a transfer one second after the cutoff and checks that neither replay consumes it. At the cutoff itself the transfer counts exactly once.

The [examples](examples/) and [expected answers](expected/) cover selected cases. They do not establish full correctness or business approval. Document the assumptions behind any extension.
