"""Inventory the local snapshot only; source JSON files are opened read-only."""
import hashlib
import json
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile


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


def weather(api):
    current = api.START
    expected = set()
    while current <= api.END:
        expected.add(current.strftime("%Y%m%d%H%M"))
        current += timedelta(hours=1)

    def inspect(path, raw):
        if path.stem not in expected:
            raise ValueError("대상 기간 또는 파일명 불일치")
        return {"time_kst": path.stem, "rows": api.stations(raw, path.stem)}

    entries = inventory(api.OUTPUT, inspect)
    present = {Path(e["file"]).stem for e in entries}
    missing = sorted(expected - present)
    return publish(api.OUTPUT, api.WEATHER, entries, ["기상 시각 누락"] if missing else [],
                   start_kst=api.START.isoformat(), end_kst=api.END.isoformat(),
                   expected_hours=len(expected), missing_hours_kst=missing)


def damage(api, endpoint, *, private_folder=None):
    folder = Path(private_folder).expanduser() if private_folder is not None else api.OUTPUT
    source_id = endpoint.rsplit("/", 1)[-1]
    if not re.fullmatch(r"DSSP-IF-\d+", source_id):
        raise ValueError("재난안전데이터 API ID를 확인하세요.")
    pattern = re.compile(re.escape(source_id) + r"-page-(\d{7})\.json")
    seen = {}

    def inspect(path, raw):
        match = pattern.fullmatch(path.name)
        if not match and private_folder is not None:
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

    paths = list(folder.glob("*.json"))
    if private_folder is not None:
        paths.extend((folder / "raw").glob("*.json"))
        if not any(p.name != "manifest.json" for p in paths):
            print(f"사유시설 원본 JSON을 찾지 못했습니다: {folder} 및 {folder / 'raw'}")
            return 1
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
