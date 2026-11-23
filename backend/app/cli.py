"""Admin commands (run in backend/, against DATABASE_URL from backend/.env):

uv run python -m app.cli make-admin anna@example.com     # may open /admin/review
uv run python -m app.cli remove-admin anna@example.com

The user must have registered first. They see the change at their next page load.
"""

import argparse
import asyncio
import sys

from sqlalchemy import func, select

from app.core.db import engine, session_maker
from app.models import User


async def set_superuser(email: str, value: bool) -> bool:
    """False if no user has this email."""
    try:
        async with session_maker() as session:
            user = await session.scalar(select(User).where(func.lower(User.email) == email.strip().lower()))
            if user is None:
                return False
            user.is_superuser = value
            await session.commit()
            return True
    finally:
        await engine.dispose()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.cli", description="Hovnani Assistant admin commands")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("make-admin", help="let a user open the review page").add_argument("email")
    commands.add_parser("remove-admin", help="take admin rights away").add_argument("email")
    args = parser.parse_args(argv)

    make = args.command == "make-admin"
    if not asyncio.run(set_superuser(args.email, make)):
        print(f"No user with email {args.email}. They must register first.", file=sys.stderr)
        return 1
    print(f"{args.email} is {'now an admin' if make else 'no longer an admin'}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
