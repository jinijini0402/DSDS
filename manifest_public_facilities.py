import collect_public_facilities as api
from bronze_manifest import damage, input_folder


if __name__ == "__main__":
    raise SystemExit(damage(api, api.DEFAULT_URL, input_folder(api)))
