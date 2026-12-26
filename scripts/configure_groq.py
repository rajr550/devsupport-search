"""Enable or disable the optional Groq free-tier integration on this Docker installation."""

import argparse
import getpass
import json
import os
import re
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PRIVATE = Path(os.environ.get("LOCALAPPDATA", Path.home() / ".config")) / "DevSupport"
FILE = PRIVATE / "groq.key"


def configure(action):
    args = ["docker", "compose", "-f", "deploy/compose.yml"]
    env = os.environ.copy()
    env["TRACE_LOCAL"] = "1"
    if action != "disable":
        if action == "enable":
            if not sys.stdin.isatty():
                raise SystemExit("Use an interactive terminal so the key stays hidden.")
            print("Only use a Groq Free organization. Confirm Zero Data Retention is enabled.")
            if (
                input("Type FREE to confirm both settings and enable remote Ask requests: ")
                != "FREE"
            ):
                raise SystemExit("No changes made.")
            token = getpass.getpass("Paste the Groq API key (hidden) and press Enter: ").strip()
            if not re.fullmatch(r"gsk_[A-Za-z0-9_-]{20,}", token):
                raise SystemExit("That is not a Groq API key. Nothing changed.")
            PRIVATE.mkdir(mode=0o700, parents=True, exist_ok=True)
            tmp = FILE.with_suffix(".pending.key")
            with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as f:
                f.write(token)
            tmp.replace(FILE)
        if not FILE.is_file():
            raise SystemExit("First run this script with enable.")
        env["DEVSUPPORT_GROQ_FILE"] = str(FILE)
        args.extend(["-f", "deploy/groq.yml"])
    subprocess.run(
        [*args, "up", "-d", "--no-deps", "--no-build", "--force-recreate", "api"],
        cwd=ROOT,
        env=env,
        check=True,
    )
    for _ in range(60):
        time.sleep(2)
        try:
            with urllib.request.urlopen("http://127.0.0.1:8080/readyz", timeout=3) as r:
                active = json.load(r)["generation_configured"]
        except (OSError, KeyError, ValueError):
            continue
        if active != (action != "disable"):
            raise SystemExit("The API could not load the requested configuration.")
        print(
            "Groq configured. Test Ask in the app. No provider call was made by setup."
            if active
            else "Groq disabled. The private file is retained for reuse."
        )
        return
    raise SystemExit("Readiness timed out. Check Docker and the local indexes.")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("action", choices=["enable", "reuse", "disable"], default="enable", nargs="?")
    configure(p.parse_args().action)
