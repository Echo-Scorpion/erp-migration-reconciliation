# ERP Migration & Reconciliation Toolkit

[![Reconciliation checks](https://github.com/Echo-Scorpion/erp-migration-reconciliation/actions/workflows/checks.yml/badge.svg?branch=main)](https://github.com/Echo-Scorpion/erp-migration-reconciliation/actions/workflows/checks.yml)

**Both systems count 24 pieces. Why is the picking bin empty?**

A transfer of six pieces went from A to B in the source journal and from A to C in the import. A totals check passes. This toolkit shows the first differing event, the affected lot and bins, and the rows that support the finding.

ERP implementers and inventory teams can replay frozen journals from a common opening balance, compare them with an independently exported closing count, and repeat the check after a correction. Everything runs offline.

<a id="first-milestone"></a>

## Find the missing six

Use **Python 3.13 or 3.14** with SQLite support. Download and unpack the source or clone this repository. From its root, run the following command. No installation or third-party runtime packages are required. On Windows, `py -3.13` can replace `python`.

```sh
python app.py examples/01-wrong-bin
```

The [fictional packet](examples/01-wrong-bin/input.json) produces this single line of JSON ([formatted answer](expected/01-wrong-bin.json)).

```json
{"differences":[{"expected_ea":6,"location":"B","lot":"L1","observed_ea":0,"replayed_ea":0},{"expected_ea":0,"location":"C","lot":"L1","observed_ea":6,"replayed_ea":6}],"expected_total_ea":24,"first_divergence":"M2","observed_total_ea":24,"part":"0007","status":"review"}
```

| Part 0007 · lot L1 | Source replay | Target replay | Observed count |
| --- | ---: | ---: | ---: |
| A | 18 | 18 | 18 |
| **B** | **6** | **0** | **0** |
| **C** | **0** | **6** | **6** |
| Total | 24 | 24 | 24 |

The first disagreement is `M2`. Check its destination against the dispatch record. The command exits successfully when it produces a decision, including `review`. Read `status` before acting.

## Inspect the original rows

The [CSV version](samples/cutover/) starts with 24 pieces already in A. It uses two journal layouts, a multiline source note and a target quantity written as `006`. Choose a fresh output folder.

```sh
python -m erp_reconcile capture samples/cutover work/first
python -m erp_reconcile verify work/first
python -m erp_reconcile trace work/first/inputs 0007 L1 C
```

Open `work/first/review.html` offline and expand **Part 0007**. One journal finding and two balance findings point to the source and target records. Verification recalculates the report in memory. The trace prints JSON Lines for bin C, including the imported transfer and the closing count.

<details>
<summary>See the expanded review for this example</summary>

![Offline stock review showing M2 from A to B versus A to C, six pieces missing in B and six extra in C, with the source record on lines 2–3.](docs/wrong-bin.png)

</details>

**Keep operational data outside this repository.** A captured bundle contains exact copies of every submitted export. Keep review notes, mappings and checkpoints private too.

## Use the Python API

```python
import json
from pathlib import Path
from erp_reconcile import compare_exports, explain, inventory_v1, reconcile

packet = json.loads(Path("examples/08-lot-swap/input.json").read_bytes())
decision = reconcile(packet, policy=inventory_v1)
assert decision.first_divergence == "M1"
assert explain(packet)["decision"] == decision.to_dict()
report = compare_exports("samples/workflow", engine="sqlite")
assert report["outcome"] == "match"
```

`reconcile` accepts one decoded packet. `explain` adds original row references. `compare_exports` reads a directory and reports agreement and coverage separately. Batch quantities are integer ticks at each part's declared scale. Check the overall `outcome` even if a single part matches.

| Task | Guide |
| --- | --- |
| Read a packet or compare the eight cases | [JSON contract](SPEC.md) · [Inputs](examples/) · [Expected decisions](expected/) |
| Map exports and preserve units and identifiers | [CSV, mappings and conversion rules](docs/exports.md) |
| Investigate, retest, resume or run at a later cutoff | [CLI, Python API and evidence files](docs/evidence.md) |
| Follow a partial shipment, lost receipt reply or production order | [Two-warehouse walkthrough](docs/operations.md) |
| Resolve an error or unexpected decision | [Troubleshooting](docs/troubleshooting.md) |
| Install the CLI, test or build both package formats | [Verification and packaging](docs/verification.md) |

To follow seven examples, run `python -m qa.rehearsal work/training` with a new destination and open `work/training/index.html`. The exercise includes a corrected journal with a stale count, a restart and a backdated reversal.

## What the result can establish

**Version 0.1.3 is an early-stage tool for review.** All bundled cases are synthetic. Production adoption, human investigation speed and the million-movement target on a four-core, 8 GB machine remain unverified.

- A [closing snapshot without target history](examples/05-no-target-history/input.json) leaves `first_divergence` and target replay unknown. A [later reversal](examples/07-error-reversed/input.json) can restore balances while an earlier event still differs.
- Agreement depends on the declared scope, common opening, aligned identifiers and approved conversion factors. Shared omissions can go undetected. Missing production links can remain unresolved, particularly when the whole-issue search reaches its limit.
- The toolkit does not value stock, connect to a live ERP, post or retry transactions, repair records or authorize cutover. A match supports a human review.
- Keep each evidence chain with the version that produced it. To compare versions, capture the same frozen exports into a new directory.

## Participate

See [Contributing](CONTRIBUTING.md), the [Code of Conduct](CODE_OF_CONDUCT.md) and [private security reporting](SECURITY.md). The project is licensed under [Apache-2.0](LICENSE). See [NOTICE](NOTICE) and [provenance](THIRD_PARTY.md).
