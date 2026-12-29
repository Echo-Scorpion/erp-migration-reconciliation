# Contributing

Start with [the wrong-bin packet](examples/01-wrong-bin/input.json) and its [expected decision](expected/01-wrong-bin.json). Run `python app.py examples/01-wrong-bin` from the source directory with Python 3.13 or 3.14. A useful change often begins with one new fictional movement and a prediction of what it should change.

## Report a problem

For a normal bug, include the command, Python version, smallest synthetic input, expected decision and observed result. Explain how you worked out the expectation. For a feature, describe a decision the current evidence cannot support. Follow the [community guidelines](CODE_OF_CONDUCT.md). Use [private reporting](SECURITY.md) for security issues.

Never attach a customer export, captured run, database, checkpoint, private mapping, review note or unredacted diagnostic. A bundle contains copies of all inputs. Recreate the relevant condition with invented identifiers, dates and quantities.

## Make a change

1. Read the [packet contract](SPEC.md) or [batch guide](docs/exports.md). Add a small regression test with an independently calculated result and a nearby case that should still work.
2. Keep stock decisions separate from file reading and presentation. Preserve identifiers and original row references. Check the missing-history case before attributing an event. Changes to batch calculations should exercise both replay engines.
3. Update the usage example and relevant guides for an interface change. Keep the eight compatibility answers stable. If adding files, check the public paths in the repository's `.gitignore`, the [source manifest](MANIFEST.in) and its [validation rules](qa/release.py). Add only the files you inspected.
4. Run the relevant tests and state what you ran. These commands are a useful starting point.

```sh
python verify.py --run python app.py
python -m unittest tests.test_contract
python -m unittest discover -s tests -v
```

[Verification and packaging](docs/verification.md) covers lint, generated cases and isolated installation. In the pull request, describe the previous and new decisions and any effect on stored bundles or checkpoints. Note any checks you skipped.

Submit only material you have permission to contribute under [Apache-2.0](LICENSE). Identify any new third-party material, its origin and applicable terms in [provenance](THIRD_PARTY.md).
