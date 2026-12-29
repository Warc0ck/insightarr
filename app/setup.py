"""Interactive first-run configuration and local administration."""

import argparse
import getpass
import json
import socket
import sys
import warnings

import httpx

from .admin import SOCKET
from .store import ROOT


def ask_password(prompt):
    password = getpass.getpass(prompt)
    if not 12 <= len(password) <= 256:
        sys.exit("Use 12 to 256 characters.")
    if password != getpass.getpass("Confirm password: "):
        sys.exit("Passwords do not match.")
    return password


def local(command, password=None):
    with socket.socket(socket.AF_UNIX) as sock:
        sock.settimeout(90)
        sock.connect(str(SOCKET))
        sock.sendall(json.dumps({"command": command, "password": password}).encode() + b"\n")
        with sock.makefile("rb") as stream:
            reply = json.loads(stream.readline(8192))
        if not reply["ok"]:
            sys.exit(reply["message"])
        print(reply["message"])


def main():
    parser = argparse.ArgumentParser(prog="python -m app.setup",
        description="Create the first administrator, or run a local maintenance command.")
    subs = parser.add_subparsers(dest="command")
    for name, description in (
        ("reset-password", "Reset a local administrator password and end that account's sessions"),
        ("disable-oidc", "Disable external authentication and revoke external sessions"),
        ("logout-all", "Immediately sign out all sessions"),
        ("status", "Show application status and database counts"),
        ("backup", "Create and check a local SQLite snapshot"),
        ("verify", "Check database integrity and saved settings"),
    ):
        sub=subs.add_parser(name, help=description)
        if name=="reset-password":
            sub.add_argument("--username",help="Local administrator username (default: first active administrator)")
    args=parser.parse_args()
    command=args.command
    if command and command != "reset-password":
        local(command)
        return
    if not sys.stdin.isatty() or not sys.stderr.isatty():
        sys.exit("Use a private interactive terminal with docker exec -it.")
    warnings.simplefilter("error", getpass.GetPassWarning)
    if command == "reset-password":
        print("Insightarr Password Recovery\nThis will invalidate sessions for the selected administrator.")
        if input("Continue? [y/N]: ").strip().lower() not in ("y", "yes"):
            sys.exit("Cancelled. No changes.")
        local(command+(":"+args.username if args.username else ""), ask_password("New password (12–256 characters): "))
        return
    with httpx.Client(
        base_url="http://127.0.0.1:18374", timeout=15, trust_env=False,
        follow_redirects=False, headers={"X-Insightarr": "1"}
    ) as client:
        state = client.get("/api/setup")
        state.raise_for_status()
        if state.json().get("setup") is not True:
            sys.exit("An administrator already exists. Sign in through the browser.")
        code = (ROOT / "setup-code").read_text().strip()
        password = ask_password("New administrator password (12–256 characters): ")
        mode = "demo" if state.json().get("demoOnly") else input(
            "Operating mode [monitoring (recommended) / scheduling / demo]: ").strip().lower()
        if mode not in ("monitoring","scheduling","demo"):
            sys.exit("Choose monitoring, scheduling or demo.")
        result = client.post("/api/auth", json={"mode": mode, "create": True, "code": code, "password": password})
        if result.status_code != 200:
            sys.exit({
                400: "Check the password length and setup code format.",
                401: "The current setup code was rejected.",
                409: "An administrator already exists.",
                429: "Wait a minute and try again.",
            }.get(result.status_code, "Setup failed. Check container health."))
        client.post("/api/logout")
        print("Administrator created. Refresh Insightarr and sign in.")


if __name__ == "__main__":
    try:
        main()
    except (KeyboardInterrupt, EOFError, getpass.GetPassWarning):
        sys.exit("Setup cancelled. Use a private interactive terminal.")
    except (OSError, httpx.HTTPError, ValueError, KeyError):
        sys.exit("Cannot read setup state. Check container health and the configuration volume.")
