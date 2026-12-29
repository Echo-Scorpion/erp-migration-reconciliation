# Troubleshooting

Start with `python app.py examples/01-wrong-bin` from the folder containing `app.py`. Expect `review`, event `M2` and two differences. If that works, check the command and input format before changing any export.

| Symptom | What to check |
| --- | --- |
| Missing `app.py`, `qa` or `examples` | Run from the unpacked source. A wheel contains only the runtime and installed commands. Use `python -m erp_reconcile --help` with the same Python that installed it. |
| Missing `sqlite3` | Use a Python 3.13 or 3.14 installation with the standard SQLite extension. Check with `python -c "import sqlite3; print(sqlite3.sqlite_version)"`. |
| `Missing manifest.json` or `Unexpected export` | `check` reads a directory with `input.json`. `compare` and `capture` read a dedicated [export directory](exports.md). Keep outputs and checkpoints separate. |
| `unknown_unit` or loss of precision | Check the part, approved factor, historical revision and scale. Request corrected inputs upstream. Never guess a pack size or round a rejected value. |
| Exit code 0 with differences | Parse `status` for one packet or `outcome` for a batch. A finding is a valid result. On exit 2, read stderr and discard partial trace output. |
| `snapshot_only` or a null first event | Request the complete target journal. Closing counts alone cannot identify a movement. Matching journals with a stale observed count can also leave the event null. |
| Matching stock with `incomplete` or `review` | Inspect coverage, independent closing controls and the declared [order checks](operations.md). An absent receipt reply does not authorize a retry. |
| A part code or quantity looks different | Preserve leading zeroes and exact text. Batch values use integer ticks. Divide by ten to the power of the part's scale. Use `trace` on the frozen inputs for original fields. |
| Existing output or rejected checkpoint | Keep the prior evidence. Resume the same inputs with the same software and `--work` folder. For corrected exports use a new destination and fresh checkpoint. [Recovery steps](evidence.md#restart-a-large-run) explain the checks. |
| A build refuses `dist` | Choose an unused path, for example `python -m qa.release --output dist/next`. Keep existing distributions with their runs. |

For a reproducible bug, prepare a small fictional case and follow [Contributing](../CONTRIBUTING.md). Use [private reporting](../SECURITY.md) for security concerns.
