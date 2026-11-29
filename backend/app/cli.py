"""Admin commands. From backend/ (or `make user` with the Docker stack):

    uv run python -m app.cli create-user --email admin@example.com --role admin
    echo "$PASSWORD" | uv run python -m app.cli create-user --email ... --password-stdin

The password is asked for (hidden) or read from stdin, never taken as an argument (it would
end up in the shell history and the process list).
"""

import argparse
import getpass
import sys
from collections.abc import Sequence

from app.db.enums import UserRole
from app.db.session import SessionFactory, session_scope
from app.services.users import create_user


def _read_password(from_stdin: bool) -> str:
    if from_stdin:
        return sys.stdin.readline().rstrip("\r\n")
    first = getpass.getpass("Password: ")
    if first != getpass.getpass("Repeat password: "):
        raise ValueError("The passwords don't match")
    return first


def main(argv: Sequence[str] | None = None, factory: SessionFactory | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.cli")
    commands = parser.add_subparsers(dest="command", required=True)
    create = commands.add_parser("create-user", help="add a user who can log in")
    create.add_argument("--email", required=True)
    create.add_argument("--role", choices=[r.value for r in UserRole], default="viewer")
    create.add_argument("--password-stdin", action="store_true")
    args = parser.parse_args(argv)

    try:
        password = _read_password(args.password_stdin)
        with session_scope(factory) as session:
            user = create_user(session, args.email, password, UserRole(args.role))
            user_id, role = user.id, user.role
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(f"created {role.value} {user_id}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
