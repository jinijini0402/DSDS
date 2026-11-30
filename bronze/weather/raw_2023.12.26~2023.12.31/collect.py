"""Collect nationwide hourly AWS observations in KST."""
import sys
from datetime import datetime
from pathlib import Path

FOLDER = Path(__file__).resolve().parent
sys.path.insert(0, str(FOLDER.parents[2]))
from bronze_collectors import run, weather


if __name__ == "__main__":
    run(weather, FOLDER, datetime(2023, 12, 26), datetime(2023, 12, 31, 23))
