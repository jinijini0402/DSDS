"""Collect all private facility damage pages."""
import sys
from pathlib import Path

FOLDER = Path(__file__).resolve().parent
sys.path.insert(0, str(FOLDER.parents[3]))
from bronze_collectors import damage, run


if __name__ == "__main__":
    run(damage, FOLDER, "private")
