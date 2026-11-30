"""DSDS 원자료 수집. Python 3.9+, python-dotenv. 시간 범위는 KST 양 끝 포함."""
import argparse
import hashlib
import json
import os
import re
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, unquote
from urllib.request import HTTPRedirectHandler, build_opener

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent
WEATHER = "https://apihub.kma.go.kr/api/typ01/url/awsh.php"
SAFETY = "https://www.safetydata.go.kr/V2/api/"
IDS = {"private": "DSSP-IF-10709", "public": "DSSP-IF-10297"}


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


def key(*names):
    for name in names:
        value = os.getenv(name, "").strip()
        if value:
            return value
    raise ValueError(".env에 다음 키 중 하나가 필요합니다: " + ", ".join(names))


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


def weather(args):
    current, end = args.start, args.end
    if current > end:
        raise ValueError("시작 시각이 종료 시각보다 늦습니다.")
    used = 0
    while current <= end:
        tm = current.strftime("%Y%m%d%H%M")
        path = args.out / "weather" / tm[:6] / (tm + ".json")
        if path.exists():
            stations(path.read_bytes(), tm)
        else:
            if used >= args.max_calls:
                print(f"부분 수집. 다음 시각 {tm}")
                return
            raw = fetch(WEATHER, {"tm": tm, "stn": 0, "disp": 1,
                                  "authKey": key("KMA_API_KEY", "KMA_AUTH_KEY")})
            used += 1
            count = stations(raw, tm)
            save(path, raw)
            print(f"{tm} KST | {count}개 관측소 | {path}", flush=True)
            time.sleep(0.2)
        current += timedelta(hours=1)
    print(f"요청 기간 완료. 이번 호출 {used}회")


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


def damage(args):
    dataset = args.source
    endpoint = SAFETY + IDS[dataset]
    if dataset == "private":
        endpoint = os.getenv("SAFETY_PRIVATE_URL", endpoint)
        if not re.fullmatch(r"https://(?:www\.)?safetydata\.go\.kr/V2/api/DSSP-IF-\d+", endpoint):
            raise ValueError("SAFETY_PRIVATE_URL에는 인증키 없는 공식 HTTPS API 주소를 입력하세요.")
    folder = args.out / dataset / endpoint.rsplit("/", 1)[1] / f"rows-{args.page_size}"
    page, used, saved = 1, 0, 0
    expected = width = None
    seen = set()
    while expected is None or saved < expected:
        path = folder / f"page-{page:07d}.json"
        cached = path.exists()
        if cached:
            raw = path.read_bytes()
        else:
            if used >= args.max_calls:
                print(f"부분 수집 {saved}/{expected}건. 같은 명령으로 페이지 {page}부터 재개")
                return
            secret = key(f"SAFETY_{dataset.upper()}_KEY", "SAFETYDATA_API_KEY")
            raw = fetch(endpoint, {"serviceKey": unquote(secret), "returnType": "json",
                                   "pageNo": page, "numOfRows": args.page_size})
            used += 1
        total, rows = page_data(raw, page)
        if expected is None:
            expected, width = total, len(rows)
        if total != expected or len(rows) != min(width, expected - saved) or (total and not rows):
            raise ValueError(f"페이지 {page}: 전체 건수 변동 또는 페이지 길이 불일치. 새 --out에 재수집하세요.")
        signature = hashlib.sha256(json.dumps(rows, sort_keys=True).encode()).digest()
        if signature in seen:
            raise ValueError(f"페이지 {page}: 앞 페이지와 동일한 자료가 반복됩니다.")
        seen.add(signature)
        saved += len(rows)
        if not cached:
            save(path, raw)
            print(f"{dataset} | 페이지 {page} | {saved}/{expected}건 | {path}", flush=True)
            time.sleep(0.2)
        page += 1
    print(f"전체 페이지 완료. {saved}건, 이번 호출 {used}회")


def hour(value):
    try:
        return datetime.strptime(value, "%Y-%m-%dT%H")
    except ValueError:
        raise argparse.ArgumentTypeError("시간 형식은 YYYY-MM-DDTHH 입니다.") from None


def positive(value):
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("1 이상을 입력하세요.")
    return number


def main():
    load_dotenv(ROOT / ".env", interpolate=False)
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="source", required=True)
    for name in ("weather", "private", "public"):
        cmd = commands.add_parser(name)
        cmd.add_argument("--max-calls", type=positive, default=1, help="이번 실행의 신규 호출 상한 (기본 1)")
        cmd.add_argument("--out", type=Path, default=ROOT / "data" / "raw")
        if name == "weather":
            cmd.add_argument("--start", type=hour, required=True)
            cmd.add_argument("--end", type=hour, required=True)
        else:
            cmd.add_argument("--page-size", type=positive, default=1000)
    args = parser.parse_args()
    try:
        (weather if args.source == "weather" else damage)(args)
    except (ValueError, KeyError, TypeError, OSError) as exc:
        sys.exit(f"수집 중단: {exc}")


if __name__ == "__main__":
    main()
