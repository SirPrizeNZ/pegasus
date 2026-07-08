from __future__ import annotations

import subprocess


def read_clipboard() -> str:
    completed = subprocess.run(
        ["pbpaste"],
        check=False,
        capture_output=True,
        # Do NOT use text=True — it defers to the system locale which may not be UTF-8.
        # Read raw bytes and decode explicitly so Unicode (×, ², emoji, etc.) survives.
    )
    if completed.returncode != 0:
        return ""
    return completed.stdout.decode("utf-8", errors="replace")

