"""시설 피해 API 전체 페이지 수집."""
import hashlib
import json
import os
import re
import sys
import time
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, unquote
from urllib.request import HTTPRedirectHandler, build_opener

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent
DEFAULT_URL = "https://www.safetydata.go.kr/V2/api/DSSP-IF-10709"
OUTPUT = ROOT / "bronze/labels/물적피해/private_facilities"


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


def page_data(raw, page):
    data = parse(raw)
    if not isinstance(data, dict):
        raise ValueError("응답 객체 형식 오류")
    header = data.get("header") or {}
    code = str(header.get("resultCode", "")).strip()
    if code not in {"0", "00", "0000"}:
        raise ValueError("API 실패. 응답 코드 " + (code if code.isdigit() else "확인 불가"))
    rows = data.get("body")
    meta = {**header, **data}
    if isinstance(rows, dict):
        meta.update(rows)
        rows = rows.get("items", rows.get("item"))
        if isinstance(rows, dict):
            rows = rows.get("item")
    total = int(meta["totalCount"])
    if total < 0 or int(meta.get("pageNo", page)) != page:
        raise ValueError("전체 건수 또는 페이지 번호 불일치")
    if total == 0 and rows is None:
        rows = []
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise ValueError("피해 자료 배열 형식 오류")
    return total, rows


def collect():
    endpoint = DEFAULT_URL
    endpoint = os.getenv("SAFETY_PRIVATE_URL", "").strip() or DEFAULT_URL
    if not re.fullmatch(r"https://(?:www\.)?safetydata\.go\.kr/V2/api/DSSP-IF-\d+", endpoint):
        raise ValueError("SAFETY_PRIVATE_URL에는 인증키 없는 공식 HTTPS API 주소를 입력하세요.")
    page, used, saved = 1, 0, 0
    expected = width = None
    seen = set()
    while expected is None or saved < expected:
        path = OUTPUT / f"{endpoint.rsplit('/', 1)[1]}-page-{page:07d}.json"
        cached = path.exists()
        if cached:
            raw = path.read_bytes()
        else:
            secret = key("SAFETY_PRIVATE_KEY")
            raw = fetch(endpoint, {"serviceKey": unquote(secret), "returnType": "json",
                                   "pageNo": page, "numOfRows": 1000})
            used += 1
        total, rows = page_data(raw, page)
        if expected is None:
            expected, width = total, len(rows)
        if total != expected or len(rows) != min(width, expected - saved) or (total and not rows):
            raise ValueError(f"페이지 {page}: 전체 건수 변동 또는 페이지 길이 불일치. 기존 페이지를 별도 보관한 뒤 처음부터 재수집하세요.")
        signature = hashlib.sha256(json.dumps(rows, sort_keys=True).encode()).digest()
        if signature in seen:
            raise ValueError(f"페이지 {page}: 앞 페이지와 동일한 자료가 반복됩니다.")
        seen.add(signature)
        saved += len(rows)
        if not cached:
            save(path, raw)
            print(f"private | 페이지 {page} | {saved}/{expected}건 | {path}", flush=True)
            time.sleep(0.2)
        page += 1
    print(f"전체 페이지 완료. {saved}건, 이번 호출 {used}회")


if __name__ == "__main__":
    load_dotenv(ROOT / ".env", interpolate=False)
    try:
        collect()
    except (ValueError, KeyError, TypeError, OSError) as exc:
        sys.exit(f"수집 중단: {exc}")
