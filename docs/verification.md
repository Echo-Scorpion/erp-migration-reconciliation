# Verify the source and build the CLI

Run these commands from a clean source directory with CPython 3.13 or 3.14, SQLite support and a writable temporary directory. The examples, runtime and unit tests need only the Python standard library. The build additionally needs pip, venv and setuptools.

## Reproduce the packet decisions

```sh
python verify.py
python verify.py --run python app.py
python -m unittest discover -s tests -v
python -m qa.conformance
python -m qa.heldout
```

The first command only checks file structure and readability. The second runs the CLI on fresh copies of all eight inputs, checks JSON types, fields and array order, and verifies input preservation. Expect `8/8 implementation cases matched.`

| Packet | Expected decision | Why |
| --- | --- | --- |
| [01 Wrong bin](../examples/01-wrong-bin/input.json) | [review](../expected/01-wrong-bin.json) | M2 moves six to C instead of B |
| [02 Unit loss](../examples/02-unit-loss/input.json) | [review](../expected/02-unit-loss.json) | M1 imports two pieces for two boxes of twelve |
| [03 Stale count](../examples/03-stale-balance/input.json) | [review](../expected/03-stale-balance.json) | Both journals close at zero, the count still says 24 |
| [04 In transit](../examples/04-in-transit/input.json) | [match](../expected/04-in-transit.json) | Dispatch counts at cutoff, the later receipt waits |
| [05 No history](../examples/05-no-target-history/input.json) | [snapshot_only](../expected/05-no-target-history.json) | Bin differences are visible, the event is unknown |
| [06 Unknown unit](../examples/06-unknown-unit/input.json) | [invalid](../expected/06-unknown-unit.json) | Target M1 lacks a CASE conversion |
| [07 Reversed error](../examples/07-error-reversed/input.json) | [review](../expected/07-error-reversed.json) | M2 differs even though the final counts agree |
| [08 Lot swap](../examples/08-lot-swap/input.json) | [review](../expected/08-lot-swap.json) | M1 changes the lot in the same bin |

Three of the five review cases have matching totals. The [tests](../tests/) also check cutoff boundaries, missing evidence, interrupted writes, order identity and whole-issue allocations against exhaustive small cases.

## Cross-check the engines

The reference engine replays movements in memory. SQLite indexes the exports and compares grouped effects and event identities. They share readers and conversion logic, so agreement can miss a shared mapping error. Supply independent closing controls and approved factors.

- [Generated cases](../qa/cases.py) use 16 families with expected states derived separately from the application. [Conformance](../qa/conformance.py) compares both engines, decisions and original contributor references on 256 packets by default.
- [Six-history checks](../qa/heldout.py) combine three part IDs, three unit factors, six histories, three closing counts and two input orders. The 324 combinations include a multiline identifier, events tied at cutoff, an empty journal and an unavailable journal.
- For a different deterministic sample, run `python -m qa.conformance --variants 20 --seed 1179`. To transform the original answers by relabelling, time shifts, scaling and shuffling, run `python -m qa.conformance --owner-answers --variants 40 --seed 1711`.

Run `python -m qa.rehearsal work/training` with a new output directory. Open `work/training/index.html`. Expect `review, review, match, match, match, match, incomplete`. The rehearsal checks two retests, interrupted and uninterrupted captures, a nightly update, a backdated reversal and two order cases. The [fictional receipt reader](../qa/receipt_reader.py) must show six pieces before and after a process restart.

## Build and verify both distributions

Create a dedicated environment with `python -m venv .venv`. Activate it using `.\.venv\Scripts\Activate.ps1` in PowerShell or `. .venv/bin/activate` in a POSIX shell. Use an unused output directory for each build.

```sh
python -m pip install --only-binary=:all: --require-hashes -r requirements-dev.txt
python -m ruff check app.py erp_reconcile qa tests
python -m ruff format --check app.py erp_reconcile qa tests
python -m qa.release --output dist --exercise work/installed-rehearsal
```

Only tool installation needs a package index. [The lock file](../requirements-dev.txt) covers x86-64 Linux and Windows and both current Mac architectures. Omit `--exercise` to skip retaining the generated training bundle.

[The builder](../qa/release.py) copies the explicit [manifest](../MANIFEST.in) into a fresh temporary directory. It checks the source archive against those inputs, rebuilds a wheel from that archive and compares runtime bytes, license files and license metadata. Each wheel is installed without an index or dependencies in its own environment. Both installations must reproduce the eight decisions, the rehearsal and the late replay. The output contains the wheel, source archive and `SHA256SUMS`. These checks compare content. Archive timestamps can vary.

To install the verified 0.1.3 wheel in a dedicated environment, run the following from the source directory.

```sh
python -m pip install --no-index --no-deps dist/erp_reconcile-0.1.3-py3-none-any.whl
erp-reconcile --help
erp-reconcile-v1 examples/01-wrong-bin
erp-reconcile compare samples/workflow
```

The wheel provides the runtime and two command entry points. The source archive also provides the examples, tests, guides and build tools. Keep the exact wheel with its evidence chain when reviewing older results.

## Hosted checks and scale

[Reconciliation checks](https://github.com/Echo-Scorpion/erp-migration-reconciliation/actions/workflows/checks.yml) runs on public pushes to `main`, pull requests and manual dispatch. It pairs Ubuntu 24.04 with Python 3.13 and Windows with Python 3.14. Each job checks formatting, the CLI example, packet compatibility, all unit tests, generated cases and both installs. Private jobs skip before allocating a runner. The workflow never publishes a package.

For a separate synthetic measurement on a suitable Windows or Linux host, use a new output file and leave space for the exports, index, evidence and temporary sorts.

```sh
python -m qa.scale --rows 10000 --parts 8 --engine both --chunk 2500 --repeat 2 --interrupt --priority inherit --output work/small.json
python -m qa.scale --rows 1000000 --parts 32 --lots 4 --engine sqlite --chunk 25000 --repeat 2 --interrupt --priority inherit --output work/large.json
```

[The workload](../qa/workload.py) plants two equal-total errors. It checks balances, first events, row coordinates and contributor counts. The restart must skip committed work and reproduce the evidence. Capture timing includes freezing, parsing, replay, persistence, rendering and integrity checks. Generation, process startup and external scoring are separate. File caches can be warm. Keep machine details and raw measurement files private.

Worker limits on a larger computer cannot establish the reference target of one million movements per side in 600 seconds and 2,000,000,000 bytes of peak process memory on four cores and 8 GB of RAM. Hosted correctness tests establish neither that result nor human investigation time.
