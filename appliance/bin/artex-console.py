#!/usr/bin/env python3
"""ARTEX appliance console on tty1 and serial ttyS0."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "lib"))

from artexlib import console_app  # noqa: E402

if __name__ == "__main__":
    console_app.main()
