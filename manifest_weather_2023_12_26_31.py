import collect_weather_2023_12_26_31 as api
from bronze_manifest import input_folder, weather


if __name__ == "__main__":
    raise SystemExit(weather(api, input_folder(api)))
