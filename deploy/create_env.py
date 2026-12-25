"""Create the secrets that the service needs, in the file deploy/.env.

Run with: python3 deploy/create_env.py

Keep a copy of that file in a safe place. Without the master key, no leak can be traced anymore.
"""

import base64
import os
import secrets
from pathlib import Path

ENV_FILE = Path(__file__).parent / ".env"


def main() -> None:
    lines = [
        f"MASTER_KEY={base64.b64encode(secrets.token_bytes(32)).decode()}",
        *(
            f"{name}_PASSWORD={secrets.token_urlsafe(24)}"
            for name in ("DATABASE", "QUEUE", "STORAGE", "GRAFANA", "BACKUP")
        ),
    ]
    try:
        # Only the owner may read it, and an existing file is never overwritten.
        descriptor = os.open(ENV_FILE, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        print(f"{ENV_FILE} already exists, so nothing was changed.")
        return
    with os.fdopen(descriptor, "w") as file:
        file.write("\n".join(lines) + "\n")
    print(f"Created {ENV_FILE}. Keep a copy in a safe place.")


if __name__ == "__main__":
    main()
