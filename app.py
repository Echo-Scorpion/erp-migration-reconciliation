"""Legacy single-packet entry point. See SPEC.md."""

from erp_reconcile.cli import check

if __name__ == "__main__":
    raise SystemExit(check())
