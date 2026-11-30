import collect_weather_2024_2025 as api
from bronze_manifest import input_folder, weather


if __name__ == "__main__":
    raise SystemExit(weather(api, input_folder(api)))
