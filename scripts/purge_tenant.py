"""Permanently delete one deactivated tenant's data, on request.

    python -m scripts.purge_tenant <slug>                             # dry run
    python -m scripts.purge_tenant <slug> --enforce --confirm <slug>  # delete

Deletes the business data, the files in object storage and their copies in
the off-site backup bucket. The tenant row and subscription stay (accounting).
Database dumps are not touched. See docs/OPERATOR_PLAYBOOK.md section 12.
"""

from __future__ import annotations

import argparse
import asyncio
import sys

from app.tasks.retention import PurgeRefused, purge_tenant


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Purge one deactivated tenant (dry run default).")
    parser.add_argument("slug")
    parser.add_argument("--enforce", action="store_true", help="really delete")
    parser.add_argument("--confirm", default="", metavar="SLUG", help="repeat the slug")
    args = parser.parse_args(argv)

    if args.enforce and args.confirm != args.slug:
        print(f"Refused: add --confirm {args.slug} to really delete.", file=sys.stderr)
        return 2
    try:
        result = asyncio.run(purge_tenant(args.slug, enforce=args.enforce))
    except PurgeRefused as exc:
        print(f"Refused: {exc}.", file=sys.stderr)
        return 2

    verb = "Deleted" if args.enforce else "Dry run, would delete"
    print(
        f"{verb}: {result['rows']} rows, {result['objects']} files, "
        f"{result['backup_versions']} backup file versions."
    )
    if not (result["s3_ok"] and result["backup_ok"]):
        print("Object storage or the backup bucket failed. Run it again.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
