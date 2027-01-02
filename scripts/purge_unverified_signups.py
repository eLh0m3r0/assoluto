"""Delete signups whose e-mail was never confirmed, with their empty portals.

    python -m scripts.purge_unverified_signups --since 2026-08-23               # dry run
    python -m scripts.purge_unverified_signups --since 2026-08-23 --confirm 42  # delete 42

Only signups older than 14 days that nobody ever used. This cannot be
undone. See docs/OPERATOR_PLAYBOOK.md section 13.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from datetime import date

from sqlalchemy.ext.asyncio import create_async_engine

from app.config import get_settings
from app.platform.signup_cleanup import (
    CleanupRefused,
    CleanupResult,
    Signup,
    purge_unverified_signups,
)


async def _run(since: date, confirm: int | None) -> CleanupResult:
    engine = create_async_engine(get_settings().database_owner_url, future=True)
    try:
        return await purge_unverified_signups(engine, since=since, confirm=confirm)
    finally:
        await engine.dispose()


def _line(signup: Signup) -> str:
    # The domain is enough to recognise a signup; the address is a stranger's.
    portals = ", ".join(signup.slugs) or "no portal"
    return f"  {signup.created_at:%Y-%m-%d}  {portals}  (…@{signup.email_domain})"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Purge unverified signups (dry run default).")
    parser.add_argument("--since", type=date.fromisoformat, required=True, metavar="YYYY-MM-DD")
    parser.add_argument(
        "--confirm", type=int, default=None, metavar="N", help="delete; N = count from the dry run"
    )
    args = parser.parse_args(argv)
    try:
        result = asyncio.run(_run(args.since, args.confirm))
    except CleanupRefused as exc:
        print(f"Refused, nothing deleted: {exc}. Run it again without --confirm.", file=sys.stderr)
        return 2

    print(f"{'Deleted' if result.deleted else 'Dry run, would delete'}: {len(result.signups)}")
    for signup in result.signups:
        print(_line(signup))
    if result.skipped:
        print(f"Left alone, something was used there: {len(result.skipped)}")
        for signup in result.skipped:
            print(_line(signup))
    return 0


if __name__ == "__main__":
    sys.exit(main())
