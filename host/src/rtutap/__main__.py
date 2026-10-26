"""Entrypoint when running `python -m rtutap`."""

import sys
from rtutap.cli import main

if __name__ == "__main__":
    sys.exit(main())

