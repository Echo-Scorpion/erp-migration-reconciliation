# Reconcile orders and physical stock

The [two-warehouse example](../samples/workflow/) contains a separate [document export](../samples/workflow/operations.json) and [stock journal](../samples/workflow/source.csv). Use them as a template.

```sh
python -m erp_reconcile capture samples/workflow work/warehouse
python -m erp_reconcile trace work/warehouse/inputs 0007 L2 South/WIP
python -m erp_reconcile verify work/warehouse
```

Open `work/warehouse/review.html`. The reference stock, imported stock and independently observed balance agree. The business checks answer different questions.

| Record | Independently expected state at 10:00 UTC |
|---|---|
| PO-1/1 | 100 ordered, 80 received, 75 accepted, 5 on hold, 20 outstanding |
| PO-2/1 | One historical box of six. The reply was lost. One durable effect and six pieces appear before and after restart |
| TX-1 | Six dispatched, four received at South, two in transit. A later receipt is excluded |
| WO-1 | Four staged, two consumed, one scrap and one remaining in work in progress. One FG unit completed, one remains planned |

The close has 84 component pieces and one finished unit. The component total includes stock on hold, scrap and material in transit. Availability needs the separate status information. Adding component and finished-unit totals would obscure the transformation.

## Document contract

An independent owner supplies the work tickets, order quantities, posting identifiers and separate observed metrics. In `manifest.json` set `operations_required` to true and list all expected document IDs in `operations_ids`. The file uses `format` equal to `operations/1`, a text `revision`, the same `scope` and `cutoff`, an explicit `complete` boolean and four arrays named `transfers`, `purchases`, `production` and `recoveries`. Supply empty arrays for unused kinds. Omit the entire file for a stock-only comparison.

A supplied file is always checked. An expected missing file, missing ID list, missing declared document or incomplete export limits coverage. Undeclared and duplicate documents are invalid. A stock decision of `match` can coexist with a business discrepancy. Check the overall report before using an individual result.

A leg has a stable event ID and effective UTC second. The document states what should have happened. The adapter looks up each in-scope leg independently on the source and target and verifies time, lot, direction and normalized quantity. A single part/event pair can belong to only one posting leg. Other records such as output genealogy refer to that leg. Missing target history removes the target assertion. A missing event in a complete history is a finding. The checks cover the declared orders and their referenced legs. An export owner must establish that the order population itself is complete.

An event scheduled after the cutoff must be absent from each complete in-scope journal. Early recognition is a finding even when other movements cancel it before close. If opening or observed balances are missing, complete journal legs and independent document observations still support their own checks. An aggregate comparison for a dedicated transit or work-in-progress bin needs a complete document population and observed stock.

Each `observed` object holds independently exported decimal-text metrics, in the applicable part's base unit. Missing or null metric values flag a gap. For the entire observation use a null value if no reading is available. JSON report quantities use [scaled integer ticks](exports.md). Document paths use zero-based JSON pointers. Findings also identify the relevant CSV records.

## Warehouses

A transfer identifies `part`, `lot`, `from`, `transit` and `to`. Use three distinct locations. The dispatch and each receipt provide `event`, `at` and `ea`. The two legs move stock first into transit and then to the destination. The independent order metrics are `shipped`, `received` and `in_transit`. Receipts before dispatch and excess deliveries require review.

For this profile the transit location for a given part and lot belongs to the declared transfers. The sum of pending amounts must agree with the independent count. Start from a point before these dispatches or provide the whole earlier history. Unrelated opening transit is outside this profile. Keep shipments due after the cutoff in the input so the exclusion is visible.

## Purchasing and uncertain replies

Each order line identifies `part`, `ordered_ea` and the explicit boolean `returns_reopen`. A receipt has `request`, `reply`, `event`, `at`, `location`, `lot`, `qty`, `unit`, `unit_revision` and `condition`. The initial state is `accepted`, `quarantine` or `rejected`. Arrival, inspection and operational clearance can occur at different times.

`changes` contains inspection and return movements. Each names the original `receipt` event plus its own `event`, `at`, `from`, `to`, `qty`, `unit` and `action`. Release or reject quarantined stock with `release` or `reject`. Use `return` with a null destination for a return from a held, accepted or rejected balance. Each change consumes only the remaining quantity of that receipt at its named location and uses the original approved unit revision. Ordering follows timestamp and event ID.

| Metric | Definition |
|---|---|
| `received` | Gross arrivals through cutoff |
| `accepted`, `quarantine`, `rejected` | Receipt quantities by inspection state after transitions and returns |
| `returned` | Gross returned quantity |
| `outstanding` | Ordered minus received, plus returned only when the policy reopens the line, floored at zero |
| `undelivered` | Calculated separately as ordered minus gross receipts, floored at zero |

Accepted quantity describes receipt disposition. Downstream picking, consumption and reservations need their own evidence. The order limit is checked after each receipt in timestamp and event-ID order. An earlier return can reopen capacity for a replacement if authorized. A later return cannot hide an over-receipt.

For `reply` equal to `lost`, preserve the original request ID. A recovery record for that request has the event, read-model revision, integer count of durable `commits`, and decimal `before_restart` and `after_restart` readings for **that receipt**. Unknown readings or commit counts may be null. A normal reply is `received`. Reusing one request as two receipts is invalid.

The independent [receipt reader](../qa/receipt_reader.py) performs the fictional G1 exercise in two separate processes against the same temporary projection. The second process reopens the projection read-only and requires the prior row before rechecking the export. The retained quantity must remain six. This is a local interoperability example. It makes no assertion about an unobserved ERP. A conflicting event ID blocks attribution of another receipt's quantities to this one. An incomplete population of orders, unavailable history, missing counts or missing proof keeps a lost acknowledgement uncertain. No outcome here authorizes a retry, repair or posting.

## Production and genealogy

A production order has an `output_part`, `bom_revision`, `planned_ea`, `materials`, `outputs` and observed `produced` and `remaining`. Each material has its own `part`, exact positive `per_output` ratio, dedicated `wip` location, three arrays of legs, and matching observed totals.

- `staged` moves stock from the specified location into work in progress.
- `consumed` issues stock from work in progress.
- `scrap` moves stock into the stated scrap location, still within physical inventory.

Each leg specifies `event`, `at`, `lot` and `ea`. Staged and scrap legs also have `location`. For each lot the declared staging must cover prior issues and scrap. The residual across orders in a dedicated WIP bin must equal the separately counted amount. This profile assumes no unrepresented opening WIP. Metrics are `staged`, `consumed`, `scrap` and `wip`.

Each output receipt specifies `event`, `at`, `lot`, `location`, `ea` and an `inputs` array of component part and consumption event pairs. One consumption event is allocated to one output. Split postings upstream when one issue covers multiple outputs. A repeated allocation is invalid. An unlinked issue or missing input is a genealogy gap. The engine compares each material quantity against the output amount times its own bill-of-materials ratio using exact rational arithmetic. It never adds unlike units. A quantity disagreement, output before consumption, negative WIP or overproduction is a finding.

If two pieces are documented against a requirement for three and an issue is untraced, record a genealogy gap. The shortage is unproven. If only one was required, the same two pieces already establish excess consumption. Preserve both the contradiction and the gap.

An allocation claims the combination of part and issue ID across the entire export. This includes missing issues and scheduled outputs. A future ticket contributes no quantity today. A current output linked to a documented future issue has both a timing discrepancy and an unresolved input. An issue reserved for a future output cannot also fill a current shortfall.

Use only components listed on the order. Supplying a different part is an invalid export. All work tickets register their posting identities before the checker evaluates allocations. An input that refers to staging, scrap, a purchase receipt or a different order's issue contradicts the ticket even if the output is scheduled for tomorrow. The finding identifies both document rows and any available journal entries. For example, an input of `0007` and `ST1` in the sample refers to staging. Only `USE1` proves consumption.

When a referenced issue ticket is absent, a complete journal can still demonstrate an incompatible route or a posting after the current output. The journal alone cannot supply the missing allocation. The checker leaves a current input unproven and reports any known contradiction separately. A future input with no current posting or conflicting ticket contributes no evidence at this cutoff.

For example, suppose two outputs each require another 0.6 EA. Earlier unallocated issues of 0.2 and 1 EA total 1.2 EA. Neither output can receive exactly 0.6 EA without splitting a posting. The work order has a quantity discrepancy, with both missing links still open. With issues of 0.6 and 0.6 EA the quantities could work, but the links still need evidence.

An output can lack every link for one material. The checker includes that entire requirement in the calculation when the document population is complete and the independently observed consumed amount confirms the issued total. Two requirements of 1 EA cannot be filled by separate postings of 0.9 and 1.1 EA. The report identifies the work order, both output rows, the issued amounts and the confirming observation. It cannot establish who received which posting. Without the confirmation or with incomplete tickets, the missing allocation stays unresolved. An explicitly referenced issue with an unknown quantity also leaves an apparent shortfall open.

For each component the checker tests the number and combined quantity of available earlier issues through each output. For small ambiguous cases it also checks combinations of whole issues using exact quantities and posting order. This search stops after a work budget of 65,536 vector elements, charged for each possible allocation. An exhausted search leaves the gap open. The checker never guesses links or uses a possible allocation as proof. Large or incomplete histories may therefore leave an additional discrepancy undetermined.

## Integrating another system

Maintain source identifiers across export and readback. Keep import diagnostics, operational recovery, calculations and the decision to release in separate hands. An upstream diagnostic can supply raw values and line coordinates. A read model can supply independent snapshots at documented revisions. Neither needs this toolkit as a runtime dependency. A new business policy should declare its own observations, units, time boundary and tests for incomplete proof. It can reuse the document-to-leg checks without altering the canonical stock comparison.
