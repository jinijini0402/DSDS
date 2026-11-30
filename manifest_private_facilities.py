import argparse
import os

from dotenv import load_dotenv

import collect_private_facilities as api
from bronze_manifest import damage


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="사유시설 원본 페이지를 검사합니다.")
    parser.add_argument("--folder", default=api.OUTPUT, help="private_facilities 폴더 경로")
    args = parser.parse_args()
    load_dotenv(api.ROOT / ".env", interpolate=False)
    endpoint = os.getenv("SAFETY_PRIVATE_URL", "").strip() or api.DEFAULT_URL
    raise SystemExit(damage(api, endpoint, private_folder=args.folder))
