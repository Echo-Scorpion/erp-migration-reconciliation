# Frozen stock exports

Compare a dedicated directory with `python -m erp_reconcile compare samples/cutover`. Run `capture` when an investigation needs to be reopened. The [cutover](../samples/cutover/) and [two-warehouse workflow](../samples/workflow/) are complete fictional examples.

## Establish what can be proved

Ask separate owners to supply the reference journal, the imported journal and the actual target closing count at one inclusive UTC cutoff. Retain the original files and independently approved conversion rules. Document the extraction scope, opening point, time zone and control totals upstream. A file count or a matching pair of exports cannot establish that a matching omission never occurred.

For a transfer crossing a warehouse boundary, keep both endpoints and the in-transit location in scope. Use stable, fully qualified location codes such as `South/Stores`. An empty endpoint means the other party is outside the stock boundary. Keep leading zeroes, letter case, punctuation and meaningful whitespace. Never load identifiers through numeric spreadsheet columns.

The directory contains only these regular files. The CLI never needs a database password or an ERP connection.

| File | Purpose |
|---|---|
| `manifest.json` | Version, scope, inclusive cutoff, identity maps, conversion policy and feed declarations |
| `authority.json` | Separate approval reference and exact unit factors, with optional independent closing controls and historical revisions |
| `opening.csv` | Complete opening balances common to both replays |
| `source.csv` | Complete reference movement journal |
| `target.csv` | Target journal. Omit and declare `null` if unavailable |
| `observed.csv` | Independently read target count at cutoff |
| `operations.json` | Optional business documents and observations for [order checks](operations.md) |

Use UTF-8, with an optional BOM. JSON rejects duplicate keys, floating-point syntax, non-finite numbers and extra fields. CSV files require a header even when empty. Header order may differ. Values containing commas, line breaks or double quotes use standard CSV quoting. The optional `note` column can contain multiple lines. Never add diagnostic logs or output files to the input folder.

Part IDs can include embedded LF or CRLF between nonblank lines. Preserve the exact line ending in every role, including the JSON declaration. A change of line ending within an identifier changes the identifier. A quoted multiline field still occupies one logical record. Other identifiers require single-line text.

## Manifest and mapping

Read [a complete manifest](../samples/cutover/manifest.json). The format is `stock-exports/1`. Use an explicit `scope` and `mapping_revision`. The cutoff and every selected event timestamp use `YYYY-MM-DDTHH:MM:SSZ`. A row at cutoff is included. Rows dated later are counted and excluded before unit mapping.

Each `parts` key is a canonical text ID. Declare a nonempty set of approved `lots` and `locations`. An otherwise unobserved part is still in scope. Specify `scale` from 0 through 12 and a nonempty `units` dictionary. A unit factor expresses base units per input unit. Supply positive integers, decimal strings or ratios such as `"3/2"`. If declared, EA always means one base unit. There are no default pack sizes.

Every feed declaration under `files` gives the number of logical data records, excluding the header, and an explicit `complete` boolean. Optional fields are a text `export_id`, a lower-case hexadecimal `sha256` digest, a matching `cutoff` and `maps`. For example, a target can carry a different part identifier.

```json
{
  "rows": 1,
  "complete": true,
  "export_id": "T-044",
  "maps": {
    "part": {"7": "0007"},
    "location": {"RACK-A": "A", "RACK-B": "B", "RACK-C": "C"}
  }
}
```

Supported maps are `part`, `lot`, `location`, `event` and `unit`. A map applies to the whole feed. Every nonempty value of a mapped field must have an explicit translation. Unmapped dimensions use exact identity. Many-to-one aliases are refused. A mapping approval is an upstream responsibility. The toolkit records its revision and fingerprints the actual rules. Omit a feed's map when the original codes are already canonical.

## CSV layouts

| Record | Required columns |
|---|---|
| Opening and observed | `part,lot,location,ea` |
| Journal layout A | `event,part,lot,from,to,qty,unit,at` |
| Journal layout B | `sku,document,posted_utc,batch,from_bin,to_bin,quantity,uom` |

A journal can additionally include `unit_revision` for each row. A dispensed box of six stays six after the current factor becomes twelve. Define historical factors under `authority.json` → `revisions` → revision ID → part ID. See [approved revisions](../samples/workflow/authority.json) and [the G1 receipt](../samples/workflow/source.csv). A missing historical revision cannot silently fall back to a current factor. Without a revision column the reader uses the manifest's current factors. The current authority must cover all parts with equivalent rational values.

Use exact decimal text without exponents. Movements must be positive, with at least one endpoint. Reverse by recording an explicit inverse movement with its own stable ID. The order is UTC timestamp and then event ID. Duplicate selected IDs within a part and side are invalid. Each snapshot permits just one row per part, lot and location. Unlisted keys in a **complete** snapshot are zero. Negative stock is preserved. It can require an operational investigation even if both systems agree.

An independent `expected_close` in `authority.json` can give one or more parts' complete closing balances. Each listed part has an array of `lot`, `location` and decimal-text `ea` records. An omitted key for a listed part means zero. A part without a supplied control receives no independent closing assertion. The report names covered parts. If both journals use the same mistaken factor or route, a separately derived closing control or order can expose the shared error.

## Quantities and interpretation

The fixed [legacy contract](../SPEC.md) uses integer pieces. The separate `reconciliation/1` batch report uses integer **ticks** for each part, including fields ending in `_ea` and nested order quantities. Divide by `10 ** scale` for the display quantity. For example, at scale 2, `0.5 BOX` at 12 per box is `600` ticks or `6.00 EA`. A non-integral tick is invalid. A row or closing key outside ±9,223,372,036,854,775,807 ticks is invalid. Python integers also preserve large intermediate totals. Client code should use an integer-preserving JSON reader.

A missing unit authority makes coverage incomplete. Conflicting factors, undeclared locations, duplicate keys, unsupported headers or precision loss invalidate the calculation. An untrusted source, opening or observed feed suppresses stock decisions. An unavailable or partial target journal suppresses target replay and every causal event while retaining supported closing differences. An explicitly complete empty journal participates in comparison.

When a full stock decision is unavailable, `available_checks` can retain a comparison of complete journals or a supported pair of balance views. An unknown opening suppresses both replayed balances. Two complete journals can still identify their first unequal movement. An unavailable reference can leave a target-to-observed discrepancy with no supported divergent event. Unknown quantities remain null.

Each complete independent closing control remains usable when at least one corresponding balance view is available. The partial report names `control_view` in priority order of source replay (`expected`), target replay (`replayed`), then actual stock (`observed`). For each control discrepancy, `authority_ea` is the independent quantity and `expected_ea` is the selected view's quantity. Available pairs of stock views are still compared separately. A missing stock feed cannot erase a contradiction from the independent order documents.

Counts distinguish records read, included, transformed, excluded after cutoff and rejected. A transformed row uses a non-EA unit, a changed mapped identifier or a nonzero scale. It is also included. A stopped count ends at the first rejected record. Header errors can stop before any data record. Later rows remain unassessed. Fix the export externally and freeze a new copy.

## Extending the adapter

For a new ERP, start with a read-only export to one of these layouts. Preserve stable identifiers, the original record identity and the independently obtained close. If a new layout is necessary, add its column binding to `erp_reconcile/exports.py`, document its field contract and test multiline records, duplicates, unknown conversions and missing feeds. An adapter cannot populate the observed close from either replay. A new storage engine must match both the public report and original references under the independent cases. A material policy or persisted schema change requires a version change and fresh checkpoints.
