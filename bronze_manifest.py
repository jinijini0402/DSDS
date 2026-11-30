"""Inventory the local snapshot only; source JSON files are opened read-only."""
import argparse
import hashlib
import json
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile


def json_paths(folder):
    return [p for parent in (folder, folder / "raw") for p in parent.glob("*.json")
            if p.name != "manifest.json"]


def input_folder(api):
    parser = argparse.ArgumentParser()
    parser.add_argument("--folder", type=Path, help="검사할 데이터셋 폴더")
    supplied = parser.parse_args().folder
    relative = api.OUTPUT.relative_to(api.ROOT / "bronze")
    candidates = [supplied.expanduser()] if supplied else [api.OUTPUT, api.ROOT / relative]
    found = [p for p in candidates if json_paths(p) or (p / "public_all.jsonl").is_file()]
    if len(found) != 1:
        parser.exit(1, "원본 폴더를 하나로 결정할 수 없습니다. --folder로 지정하세요. 확인한 경로: "
                    + ", ".join(map(str, candidates)) + "\n")
    return found[0]


def inventory(folder, inspect, paths=None):
    entries = []
    for path in sorted(folder.glob("*.json") if paths is None else paths):
        if path.name == "manifest.json":
            continue
        entry = {"file": path.relative_to(folder).as_posix()}
        try:
            raw = path.read_bytes()
            entry.update(bytes=len(raw), sha256=hashlib.sha256(raw).hexdigest())
            entry.update(inspect(path, raw))
        except (OSError, ValueError, KeyError, AttributeError, TypeError) as exc:
            entry["error"] = str(exc)
        entries.append(entry)
    return entries


def publish(folder, source, entries, issues, **coverage):
    complete = not issues and all("error" not in entry for entry in entries)
    report = dict(dataset=folder.name, source=source,
                  created_at_utc=datetime.now(timezone.utc).isoformat(),
                  status="complete" if complete else "incomplete",
                  file_count=len(entries), parsed_rows=sum(e.get("rows", 0) for e in entries),
                  issues=issues, **coverage, files=entries)
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / "manifest.json"
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=folder, delete=False) as tmp:
        temp = Path(tmp.name)
    try:
        with temp.open("w", encoding="utf-8") as stream:
            json.dump(report, stream, indent=2, ensure_ascii=False)
            stream.write("\n")
        os.replace(temp, target)
    finally:
        temp.unlink(missing_ok=True)
    print(f"{report['status']} | 원본 {len(entries):,}개 | 읽은 행 {report['parsed_rows']:,}개 | {target}")
    return 0 if complete else 1


def weather(api, folder):
    current = api.START
    expected = set()
    while current <= api.END:
        expected.add(current.strftime("%Y%m%d%H%M"))
        current += timedelta(hours=1)

    def inspect(path, raw):
        tm = path.stem.removeprefix("aws_all_")
        if tm not in expected:
            raise ValueError("대상 기간 또는 파일명 불일치")
        return {"time_kst": tm, "rows": api.stations(raw, tm)}

    entries = inventory(folder, inspect, json_paths(folder))
    times = [Path(e["file"]).stem.removeprefix("aws_all_") for e in entries]
    present = set(times)
    issues = []
    if len(times) != len(present):
        issues.append("동일 시각 파일 중복")
    missing = sorted(expected - present)
    if missing:
        issues.append("기상 시각 누락")
    return publish(folder, api.WEATHER, entries, issues,
                   start_kst=api.START.isoformat(), end_kst=api.END.isoformat(),
                   expected_hours=len(expected), missing_hours_kst=missing)


def damage(api, endpoint, folder):
    source_id = endpoint.rsplit("/", 1)[-1]
    if not re.fullmatch(r"DSSP-IF-\d+", source_id):
        raise ValueError("재난안전데이터 API ID를 확인하세요.")
    pattern = re.compile(re.escape(source_id) + r"-page-(\d{7})\.json")
    seen = {}

    def inspect(path, raw):
        match = pattern.fullmatch(path.name)
        if not match:
            match = re.fullmatch(r"page_(\d+)\.json", path.name)
        if not match or int(match[1]) < 1:
            raise ValueError("API ID 또는 페이지 파일명 불일치")
        page = int(match[1])
        total, rows = api.page_data(raw, page)
        digest = hashlib.sha256(json.dumps(rows, sort_keys=True).encode()).digest()
        record = {"page": page, "reported_total": total, "rows": len(rows)}
        if digest in seen:
            record["error"] = f"{seen[digest]}페이지와 동일한 행 배열"
        seen[digest] = page
        return record

    paths = json_paths(folder)
    merged = folder / "public_all.jsonl"
    if merged.is_file():
        if paths:
            raise SystemExit("페이지 JSON과 합본 JSONL이 함께 있습니다. 검사할 원본 형식을 분리하세요.")
        return merged_damage(folder, source_id, merged)
    entries = inventory(folder, inspect, paths)
    pages = {e["page"]: e for e in entries if "page" in e}
    first = pages.get(1)
    issues = []
    if len(pages) != sum("page" in e for e in entries):
        issues.append("같은 페이지 번호의 파일이 여러 개 있습니다.")
    missing = count = total = None
    if first is None:
        issues.append("첫 페이지의 전체 건수 확인 불가")
    else:
        total, width = first["reported_total"], first["rows"]
        if total and not width:
            issues.append("전체 건수는 양수이나 첫 페이지가 비어 있음")
        else:
            count = (total + width - 1) // width if total and width else 1
            missing = sorted(set(range(1, count + 1)) - pages.keys())
            if missing:
                issues.append("피해 페이지 누락 또는 읽기 실패")
            for page, e in pages.items():
                expected_rows = min(width, total - (page - 1) * width)
                if page > count or e["reported_total"] != total or e["rows"] != expected_rows:
                    e["error"] = "전체 건수, 페이지 범위 또는 페이지 행 수 불일치"
    return publish(folder, source_id, entries, issues, expected_rows=total,
                   expected_pages=count, missing_or_unreadable_pages=missing)


def merged_damage(folder, source_id, path):
    digest = hashlib.sha256()
    seen = set()
    invalid = []
    duplicate_rows = rows = size = 0
    with path.open("rb") as stream:
        for line_no, line in enumerate(stream, 1):
            digest.update(line)
            size += len(line)
            try:
                row = json.loads(line)
                if not isinstance(row, dict):
                    raise ValueError()
            except (ValueError, UnicodeError):
                invalid.append(line_no)
                continue
            rows += 1
            canonical = json.dumps(row, sort_keys=True, separators=(",", ":")).encode()
            signature = hashlib.sha256(canonical).digest()
            duplicate_rows += int(signature in seen)
            seen.add(signature)
    entry = dict(file=path.name, bytes=size, sha256=digest.hexdigest(), rows=rows,
                 invalid_lines=invalid, duplicate_rows=duplicate_rows)
    issues = []
    if not rows or invalid or duplicate_rows:
        issues.append("빈 합본 또는 손상·중복 행 발견")
    return publish(folder, source_id, [entry], issues, validation_scope="local_jsonl_only",
                   api_page_coverage_verified=False)
