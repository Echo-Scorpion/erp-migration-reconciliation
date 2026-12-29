# Review, retest and recover

The stock calculation is read-only. A bundle stores copies of submitted exports, a canonical machine result and offline views. No command contacts an ERP or changes a business record. Only a person with the relevant authority can decide whether to proceed.

## Read the result

```sh
python -m erp_reconcile check examples/01-wrong-bin
python -m erp_reconcile explain examples/05-no-target-history
python -m erp_reconcile compare samples/cutover --engine reference
python -m erp_reconcile capture samples/cutover work/first --work work/state-first
python -m erp_reconcile verify work/first
```

The [single-packet result](../SPEC.md) is unchanged. An unavailable target is `snapshot_only` even if a balance mismatch is certain. The separate batch result has three axes.

| Field | Meaning |
|---|---|
| `outcome` | `invalid` for rejected inputs, `incomplete` for gaps, `review` for differences with complete coverage, `match` for agreement within scope |
| `agreement` | `different`, `equal`, `equal_where_observed` or `unknown` |
| `coverage` | `complete`, `incomplete` or `invalid` |

Check the overall outcome and the issues, even when the individual stock decision agrees. Incomplete and different can both hold. The first unequal event is a comparison point, never a diagnosis of intent or cause. A wrong closing count alone cannot name an event. An observed count absent from a complete file is an implicit zero. There is no fabricated row for it.

CLI success means that the requested command ran. Business outcomes, including a well-formed invalid report, are machine-readable results on stdout with exit code 0. Parse the JSON and act on its status. An unsafe path, corrupt bundle, missing packet, invalid command or malformed legacy input produces a diagnostic on stderr with exit code 2. Discard partial trace output on a nonzero exit. The CLI never grants cutover approval.

## Investigate a frozen run

Open `review.html` offline. Search part IDs, lots, events and file references, then expand the results. The same run contains these complementary artifacts.

| File | What it establishes |
|---|---|
| `inputs/` | Exact frozen files. Copies retain any sensitive data |
| `report.json` | Canonical findings, per-part closes, coverage, counts, control differences and available origins |
| `changes.json` | Direct predecessor, changed file names, issue comparison and any nightly replay strategy |
| `proof.json` | SHA-256 digests of the input files and artifacts, result identity and lineage |
| `exceptions.csv` | Review queue by issue ID within this run |
| `worksheet.csv` | Same findings plus **blank** review columns. Work from a copy outside the bundle |
| `review.html` | Self-contained HTML view. JavaScript powers search and expansion. No remote resources |

Treat CSV fields as text on import to preserve padded identifiers. Potential spreadsheet formulas are prefixed with an apostrophe in generated review CSVs. The JSON and frozen exports preserve original values.

A reference like `source.csv#record=2&lines=2-3` means the second logical record counting the header, spanning two physical lines. To avoid reports growing with every movement, the first 128 movements per side and key are inline. Counts expose truncation. Stream the full evidence from the immutable input copy.

```sh
python -m erp_reconcile trace work/first/inputs 0007 L1 B
```

Each line gives the original fields, side, location effect in ticks, approved unit factor, conversion revision and mapping reference. Opening and observed rows are snapshots, never movements to add together. A trace is row evidence. Use the report for completeness and decision status.

`first` shows the competing rows at the earliest unequal position. A timestamp change can move an event ahead of a different event. In that case `event_origins` locates that earliest event ID on both sides, even where it appears at a different position. A null entry means that identity had no in-scope row on that side. If history is unavailable, the whole event assertion is null.

### Record a review

```sh
python -m erp_reconcile record work/first work/notes --issue F0001 --owner inventory --reviewer control --decision investigate --reason "Compare the transfer with the dispatch slip"
python -m erp_reconcile reviews work/first work/notes
```

A note has a content-based filename and links to one run and issue. Retrying an identical note leaves one copy. Keep notes in a dedicated directory. Allowed decisions are `investigate`, `request_export`, `request_correction`, `defer` and `retested`. The last requires `--retest` pointing to the direct successor. These are dispositions by role. They do not sign a release or establish the identity of a reviewer.

### Retest

Prepare a separate, externally corrected export at the original cutoff. Supply matching scope, part, lot, location and order IDs. Retain earlier independent closing controls. In these commands `local-data/corrected` is a folder supplied by the data owner.

```sh
python -m erp_reconcile capture local-data/corrected work/second --previous work/first
python -m erp_reconcile verify work/second --previous work/first
python -m erp_reconcile record work/first work/notes --issue F0001 --owner inventory --reviewer control --decision retested --reason "Rechecked the corrected export" --retest work/second
```

A retest may still require review. Compare prior and current issue IDs, the changed inputs and both reports. A finding no longer reported may be unsupported by a missing feed. Its disappearance cannot close an investigation automatically.

The comparison pairs operational findings by document identity. Shared transit and work-in-progress balances use part, lot and location. Reordering documents cannot move an unresolved finding to a different order. Retests preserve every pre-existing independent control quantity at the original cutoff. Decimal formatting and row order may change. If an upstream authority changes the actual expected state, start a separate baseline and retain the earlier evidence.

For a linked retest, keep the agreed quantities, bill of materials, dispatch and posting legs, existing input allocations, receipt requests and response history. Each is retained under its document identity. You can add a missing allocation, provide the original recovery evidence or correct an observed reading. An incomplete receipt cannot be resolved by removing its request from the next export. A new order, a revised bill of materials or a restated authorization is a separate baseline at that cutoff. A nightly run evaluates the new period under its own controls.

Retain scheduled terms too, even when a later unit revision has no effect at this cutoff. A scheduled receipt of `2.000` and one of `2` express the same quantity. A change to `200` requires a new baseline. Existing component membership stays fixed. When no independent document list exists, a retest must preserve the observed set of orders and the coverage warning remains applicable until evidence is supplied.

Since version 0.1.1, `operations.gaps` ties a missing observation, receipt proof or input link to its document, part, issue index and original pointer. Moving the missing reading to a different purchase order creates a new gap, even if the row number stays the same. A rejected stock export can retain readable order controls in `retained_orders` for a later comparison. These controls make no claim about observed quantities. If the original order terms cannot be read, start a separate baseline.

When the result is `incomplete` and agreement is `different`, the review page asks for both investigation and missing evidence. For example, excess consumption visible on a proven issue still merits review while a second input remains untraced.

Keep the wheel and its digest alongside the evidence. Use the producing version for verification and for the entire linked chain. Operation controls and finding details can change between versions. To reassess old inputs, capture a new chain from the retained exports and preserve both sets of reports.

## Restart a large run

A saved result is bound to its part and the checkpoint's input and policy signature. Replacing the row together with a valid checksum from a different export is detected. An exception in a progress callback interrupts the job and leaves the destination unpublished. The next invocation can pick up any work already committed. These integrity checks detect accidental changes. They do not authenticate the exporting system.

Use a separate checkpoint folder per input and policy. Repeat the **same** capture command after interruption. SQLite commits a batch of rows and the input cursor in the same transaction. Progress callbacks happen after durable writes. Completed part results have a checksum. On reopening, the worker checks the schema policy version, input fingerprints, predecessor for incremental runs, database integrity and saved rows against the corresponding frozen prefix. It reads earlier rows again to validate them without applying a second stock effect.

A second writer, altered input, incompatible policy, damaged cursor or conflicting saved result is an error. Keep the existing checkpoint for investigation. Choose a fresh `--work` path after establishing which source export is authoritative. The default transient SQLite index has no restart guarantee. An abrupt process exit may leave an uncommitted temporary freeze folder. A final bundle appears only after all files have been written and checked. Never interpret a staging directory as a run.

A completed bundle cannot be overwritten. Repeating capture with the same inputs and lineage verifies and returns its identity. Use `verify` to independently recalculate it. Preserve the original manifests in separate trusted storage if authenticity matters. A digest can detect a changed file relative to the retained identity. It cannot identify who supplied it, authenticate a replacement of the whole bundle or enforce retention. Keep the producing software version with long-lived evidence.

## Nightly reconciliation

Provide a **complete new frozen export** at a strictly later cutoff. Keep the original opening point, stable IDs, relevant approved revisions and sufficient history to detect changes. Delta-only feeds cannot prove an earlier journal remained unchanged.

```sh
python -m erp_reconcile nightly local-data/next-day work/night --previous work/second --work work/night-state
python -m erp_reconcile verify work/night --previous work/second --engine reference
```

A verified, matching predecessor can supply the next opening. The worker compares normalized opening rows and both journal prefixes through the old inclusive cutoff, separately by part, and checks policy continuity. It applies only later events to the proven closing for unchanged parts. Late, removed, reordered or edited earlier rows cause full replay of affected parts. Reordering is conservatively treated as a change. Policy changes, uncertain predecessors and missing proof prevent reuse. This still scans both export windows. Only the balance and movement comparison can skip a proven prefix.

Look in `changes.json` for the method and reasons. A backdated reversal is one explicit inverse movement. A corrected journal and an unchanged observed close may still disagree. Missing feeds never inherit the prior night's successful decision. Periodically replay from the original opening. `verify` always recalculates without a prior opening and compares canonical JSON. Supplying `--previous` additionally checks the link and the recorded nightly strategy.

## Library boundary

```python
from erp_reconcile import capture, read_reviews, record_review, trace, verify_bundle

proof = capture("samples/cutover", "work/api-run", engine="sqlite",
                work="work/api-state", chunk_size=25_000)
assert verify_bundle("work/api-run", engine="reference") == proof
assert list(trace("work/api-run/inputs", "0007", "L1", "B"))[0]["signed_ea"] == 6
note = record_review("work/api-run", "work/api-notes", issue="F0001",
                     owner="inventory", reviewer="control", decision="investigate",
                     reason="Compare with dispatch slip")
assert note in read_reviews("work/api-run", "work/api-notes")
```

Use `capture(..., previous=prior)` for a retest or add `kind="nightly"` for a later cutoff. `compare_exports` defaults to the in-memory reference engine. `capture` and the batch CLI default to SQLite. `verify_bundle` defaults to the reference engine. For large datasets select SQLite and a fresh checkpoint, or omit the checkpoint for an independent transient rebuild. Input evidence, output, notes and durable checkpoints must stay in separate directories.
