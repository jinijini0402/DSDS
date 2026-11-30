import os

from dotenv import load_dotenv

import collect_private_facilities as api
from bronze_manifest import damage, input_folder


if __name__ == "__main__":
    load_dotenv(api.ROOT / ".env", interpolate=False)
    endpoint = os.getenv("SAFETY_PRIVATE_URL", "").strip() or api.DEFAULT_URL
    raise SystemExit(damage(api, endpoint, input_folder(api)))
