# Provenance and third-party tools

The toolkit, documentation, test generators and examples are project material under [Apache-2.0](LICENSE). The [license text](https://www.apache.org/licenses/LICENSE-2.0.txt) comes from the Apache Software Foundation. See [NOTICE](NOTICE) for attribution.

## Example data and screenshot

The [eight JSON packets](examples/) and [expected answers](expected/) are the original fictional compatibility cases. The [cutover](samples/cutover/) and [two-warehouse](samples/workflow/) directories are synthetic exports constructed for this toolkit. No case comes from a customer system or a de-identified production record. The automated checks generate variations locally from fictional inputs. [Reproduce all eight decisions](docs/verification.md).

The [screenshot](docs/wrong-bin.png) shows this project's offline report for the cutover sample. Run `python -m erp_reconcile capture samples/cutover work/first`, open `work/first/review.html` and expand the results. Expect one mismatched transfer and two balance findings for lot L1. Fonts and wrapping depend on the viewer.

## Dependencies

No third-party libraries, fonts, data sets or action implementations are bundled. Python provides the standard library and its SQLite interface. The development tools run separately from the installed application.

| Component | Role | Upstream terms |
| --- | --- | --- |
| Python | Interpreter and standard library | [Python license](https://docs.python.org/3/license.html) |
| SQLite | Local replay and restart index | [Public domain dedication](https://sqlite.org/copyright.html) |
| pip | Install tools and test local wheels | [MIT](https://github.com/pypa/pip/blob/main/LICENSE.txt) |
| setuptools | Build wheel and source archive | [MIT](https://github.com/pypa/setuptools/blob/main/LICENSE) |
| Ruff | Lint and formatting | [MIT](https://github.com/astral-sh/ruff/blob/main/LICENSE) |
| GitHub Actions | Fetch source and select Python in CI | [checkout license](https://github.com/actions/checkout/blob/3d3c42e5aac5ba805825da76410c181273ba90b1/LICENSE) · [setup-python license](https://github.com/actions/setup-python/blob/6d4fd22b20465ccc0f7354476588e8df7c9ca0e0/LICENSE) |

Versions and wheel hashes are in [requirements-dev.txt](requirements-dev.txt). The [workflow](https://github.com/Echo-Scorpion/erp-migration-reconciliation/actions/workflows/checks.yml) pins actions to commits.

## Related work

The [OpenUpgrade unit mapping discussion](https://github.com/OCA/OpenUpgrade/issues/6044#issuecomment-6411002587), [ERPNext cancellation report](https://github.com/frappe/erpnext/issues/55387) and [associated fix](https://github.com/frappe/erpnext/pull/55388) describe historical reconciliation problems. [dbt audit helper](https://github.com/dbt-labs/dbt-audit-helper) illustrates row-level comparisons. These links provide background only. The toolkit contains no code, customer records or screenshots from those projects.
