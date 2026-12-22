import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from unsql import cli

if __name__ == "__main__":
    sys.exit(cli.main(["ui-server"]))
