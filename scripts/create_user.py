"""Create a login, or reset a password. The first user should be an admin.

    python scripts/create_user.py alice --admin       # asks for the password twice
    python scripts/create_user.py bob                 # a responder
    python scripts/create_user.py alice --reset       # set a new password (logs alice out everywhere)
    python scripts/create_user.py --list

In Docker:  docker compose exec copilot python scripts/create_user.py alice --admin
For scripts: echo "$PASSWORD" | python scripts/create_user.py ci-bot --password-stdin
"""
import argparse
import getpass
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import auth  # noqa: E402
from app.db.session import init_db  # noqa: E402


def read_password(from_stdin: bool) -> str:
    if from_stdin:
        return sys.stdin.readline().rstrip("\n")
    first = getpass.getpass("Password (10+ characters): ")
    if first != getpass.getpass("Repeat password: "):
        sys.exit("Passwords don't match.")
    return first


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("username", nargs="?")
    ap.add_argument("--admin", action="store_true", help="give the user the admin role")
    ap.add_argument("--reset", action="store_true", help="set a new password for an existing user")
    ap.add_argument("--list", action="store_true", help="list users")
    ap.add_argument("--password-stdin", action="store_true", help="read the password from stdin")
    args = ap.parse_args()

    init_db()
    if args.list:
        for u in auth.list_users():
            print(f"{u['username']:<20} {u['role']:<10} last login: {u['last_login'] or 'never'}")
        return
    if not args.username:
        ap.error("username is required")

    password = read_password(args.password_stdin)
    try:
        if args.reset:
            auth.set_password(args.username, password)
            print(f"Password changed for {args.username}; their sessions were ended.")
        else:
            u = auth.create_user(args.username, password, "admin" if args.admin else "responder")
            print(f"Created {u['role']} '{u['username']}'.")
    except ValueError as exc:
        sys.exit(str(exc))


if __name__ == "__main__":
    main()
