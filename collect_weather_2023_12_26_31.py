"""전국 AWS 정시 원자료 전체 수집 (KST)."""
import json
import os
import re
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, build_opener

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent
WEATHER = "https://apihub.kma.go.kr/api/typ01/url/awsh.php"
OUTPUT = ROOT / "bronze/weather/raw_2023.12.26~2023.12.31"
START = datetime(2023, 12, 26)
END = datetime(2023, 12, 31, 23)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def fetch(url, params):
    try:
        with build_opener(NoRedirect()).open(url + "?" + urlencode(params), timeout=60) as response:
            return response.read()
    except HTTPError as exc:
        raise ValueError(f"HTTP {exc.code}. 이용 승인, 키, 호출 한도를 확인하세요.") from None
    except (URLError, TimeoutError, OSError):
        raise ValueError("네트워크 요청 실패. 같은 명령으로 재개할 수 있습니다.") from None


def parse(raw):
    try:
        return json.loads(raw)
    except (ValueError, UnicodeError):
        code = re.search(rb"<returnReasonCode>\s*(\d+)", raw)
        suffix = f" (오류 코드 {code[1].decode()})" if code else ""
        raise ValueError("API가 JSON 대신 오류 또는 다른 형식을 반환했습니다" + suffix) from None


def save(path, raw):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as temp:
        tmp = Path(temp.name)
        try:
            temp.write(raw)
            temp.flush()
            os.fsync(temp.fileno())
            # Atomic publish without overwriting another collector's result.
            os.link(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)


def key(name):
    value = os.getenv(name, "").strip()
    if not value:
        raise ValueError(f".env에 {name} 값이 필요합니다.")
    return value


def stations(raw, tm):
    rows = parse(raw)
    if not isinstance(rows, list) or not rows:
        raise ValueError("전국 관측자료가 비어 있거나 응답 형식이 다릅니다.")
    ids = set()
    fields = set()
    for row in rows:
        if not isinstance(row, dict) or str(row.get("TM", "")).strip() != tm:
            raise ValueError(f"{tm}: 요청 시각과 관측 시각 불일치")
        station = str(row.get("AWS_ID", "")).strip()
        if not station.isdigit() or station in ids:
            raise ValueError(f"{tm}: 관측소 번호 누락 또는 중복")
        ids.add(station)
        fields.update(row)
    if not {"TA", "RN_HR1", "HM", "PS"} <= fields:
        raise ValueError("필수 기상 변수 누락")
    return len(ids)


def collect():
    current = START
    end = END
    used = 0
    while current <= end:
        tm = current.strftime("%Y%m%d%H%M")
        path = OUTPUT / (tm + ".json")
        if path.exists():
            stations(path.read_bytes(), tm)
        else:
            raw = fetch(WEATHER, {"tm": tm, "stn": 0, "disp": 1,
                                  "authKey": key("KMA_API_KEY")})
            used += 1
            count = stations(raw, tm)
            save(path, raw)
            print(f"{tm} KST | {count}개 관측소 | {path}", flush=True)
            time.sleep(0.2)
        current += timedelta(hours=1)
    print(f"요청 기간 완료. 이번 호출 {used}회")


if __name__ == "__main__":
    load_dotenv(ROOT / ".env", interpolate=False)
    try:
        collect()
    except (ValueError, KeyError, TypeError, OSError) as exc:
        sys.exit(f"수집 중단: {exc}")
