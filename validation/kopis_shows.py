"""KOPIS(공연예술통합전산망)의 KSPO DOME 공연 회차(시작 시각·예정 러닝타임)를 받아, 주차장 출차 급증 시각과 견줘 봅니다.

알고 싶은 것: 공연 시작 시각과 예정 러닝타임만으로 '공연이 끝난 시각'을 얼마나 정확히 알 수 있는가.

  python3 validation/kopis_shows.py --fetch --key-file ~/kopis_key.txt   # KOPIS에서 받아 data/raw/kopis_v1/kspo_dome_sessions.csv 갱신
  python3 validation/kopis_shows.py                                      # 받아 둔 표로 분석만 → data/processed/kopis/

인증키는 kopis.or.kr에서 무료로 발급받습니다(1인 1개). 환경변수 KOPIS_KEY나 --key-file로 넘기고, 저장소에는 넣지 않습니다.

방법
- 공연 목록(올림픽공원 FC001247)에서 공연장이 KSPO DOME인 것만 고르고, 공연 상세의 요일별 시작 시각(dtguidance)을 공연 기간의 날짜에 대입합니다.
- 하루에 여러 회차면 마지막 회차를 봅니다. 예정 종료 = 마지막 회차 시작 + 예정 러닝타임(없는 공연이 절반쯤).
- 출차 급증 시작(validation/parking_surges.py의 show_day_surges.csv)과 같은 날끼리 맞춥니다.
- 뺀 날: 그날 올림픽공원에서 가장 큰 공연이 이 공연이 아닌 날(다른 공연장 관객이 섞임), 시작→급증이 60~280분을 벗어난 날(KOPIS 회차 시각 오류로 보임).

주의: 출차 급증은 차로 온 관객(약 18%)이 주차장 출구를 지나는 시각이라, 공연 종료보다 주차장까지 걷는 시간만큼 늦습니다.
"""

from __future__ import annotations

import argparse
import csv
import html
import json
import os
import re
import statistics
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SESSIONS = ROOT / "data/raw/kopis_v1/kspo_dome_sessions.csv"
SURGES = ROOT / "data/processed/parking/show_day_surges.csv"
OUT = ROOT / "data/processed/kopis"
API = "http://www.kopis.or.kr/openApi/restful/"
FACILITY = "FC001247"  # 올림픽공원(공연장 12곳). 공연장 이름은 공연 상세의 fcltynm에 '올림픽공원 (KSPO DOME(체조경기장))'처럼 나옴
HALL = "KSPO DOME"
WEEKDAYS = "월화수목금토일"
LAG_RANGE = (60, 280)  # 시작→출차 급증(분)이 이 밖이면 회차 시각이 틀린 것으로 보고 뺌
SESSION_FIELDS = ["날짜", "요일", "공연명", "회차수", "마지막_시작", "러닝타임_분", "예정_종료", "KOPIS_ID", "회차_원문"]


# ---------------------------------------------------------------- KOPIS 응답 읽기

def runtime_min(text: str) -> int | None:
    """'2시간 30분' → 150. 비어 있거나 다른 꼴이면 None."""
    m = re.fullmatch(r"(?:(\d+)시간)?\s*(?:(\d+)분)?", text.strip())
    if not m or not (m.group(1) or m.group(2)):
        return None
    return int(m.group(1) or 0) * 60 + int(m.group(2) or 0)


def sessions(first: str, last: str, guidance: str) -> dict[date, list[str]]:
    """공연 기간(YYYY.MM.DD)과 요일별 시작 시각('금요일(19:30), 토요일 ~ 일요일(15:00,19:30)') → {날짜: [시작 시각]}.
    공휴일 회차(HOL)는 어느 날인지 알 수 없어 뺍니다."""
    by_weekday: dict[int, list[str]] = {}
    for days, times in re.findall(r"([^(),]+?)\(([\d:,\s]+)\)", guidance):
        names = re.findall(r"([월화수목금토일])요일", days)
        if not names:
            continue
        if "~" in days and len(names) == 2:
            a, b = WEEKDAYS.index(names[0]), WEEKDAYS.index(names[1])
            span = range(a, b + 1) if a <= b else [*range(a, 7), *range(0, b + 1)]
        else:
            span = [WEEKDAYS.index(n) for n in names]
        for i in span:
            by_weekday[i] = sorted(t.strip() for t in times.split(","))
    day, end = (datetime.strptime(v, "%Y.%m.%d").date() for v in (first, last))
    out = {}
    while day <= end:
        if day.weekday() in by_weekday:
            out[day] = by_weekday[day.weekday()]
        day += timedelta(days=1)
    return out


def _clock(start: str, minutes: int) -> str:
    total = int(start[:2]) * 60 + int(start[3:5]) + minutes
    return f"{total // 60 % 24:02d}:{total % 60:02d}"


def session_rows(detail: dict) -> list[dict]:
    """공연 상세 한 건 → 날짜별 행."""
    runtime = runtime_min(detail.get("prfruntime", ""))
    rows = []
    for day, times in sessions(detail["prfpdfrom"], detail["prfpdto"], detail.get("dtguidance", "")).items():
        rows.append({
            "날짜": day.isoformat(), "요일": WEEKDAYS[day.weekday()], "공연명": html.unescape(detail["prfnm"]), "회차수": len(times),
            "마지막_시작": times[-1], "러닝타임_분": "" if runtime is None else runtime,
            "예정_종료": "" if runtime is None else _clock(times[-1], runtime), "KOPIS_ID": detail["mt20id"], "회차_원문": detail.get("dtguidance", ""),
        })
    return rows


def _get(key: str, path: str, **query) -> str:
    url = API + path + "?" + urllib.parse.urlencode({"service": key, **query})
    request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0", "Accept": "application/xml"})  # 기본 User-Agent는 400으로 거절됨
    for attempt in range(3):
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                return response.read().decode("utf-8", "replace")
        except urllib.error.URLError as error:  # 키가 주소에 들어 있으므로 오류 문구를 그대로 내보내지 않음
            failure = type(error).__name__ + (f" {error.code}" if isinstance(error, urllib.error.HTTPError) else "")
            time.sleep(1 + attempt)
    raise SystemExit(f"KOPIS 요청 실패({path}): {failure}")


def _field(block: str, name: str) -> str:
    found = re.search(rf"<{name}>(.*?)</{name}>", block, re.S)
    return found.group(1).strip() if found else ""


def fetch(key: str, first_month: str, last_month: str) -> list[dict]:
    """first_month~last_month(YYYY-MM)의 KSPO DOME 공연을 날짜별 행으로. 목록 조회는 한 번에 31일까지라 달마다 나눠 받습니다."""
    ids: dict[str, None] = {}
    year, month = (int(v) for v in first_month.split("-"))
    stop = tuple(int(v) for v in last_month.split("-"))
    while (year, month) <= stop:
        days = (date(year + month // 12, month % 12 + 1, 1) - timedelta(days=1)).day
        for page in range(1, 20):
            body = _get(key, "pblprfr", stdate=f"{year}{month:02d}01", eddate=f"{year}{month:02d}{days}", cpage=page, rows=100, prfplccd=FACILITY)
            found = re.findall(r"<mt20id>(.*?)</mt20id>", body)
            ids.update(dict.fromkeys(found))
            if len(found) < 100:
                break
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    rows = []
    for mt20id in ids:
        body = _get(key, "pblprfr/" + mt20id)
        detail = {name: _field(body, name) for name in ("mt20id", "prfnm", "prfpdfrom", "prfpdto", "fcltynm", "prfruntime", "dtguidance")}
        if HALL in detail["fcltynm"] and detail["prfpdfrom"]:
            rows += session_rows(detail)
        time.sleep(.15)
    return sorted(rows, key=lambda r: (r["날짜"], r["공연명"]))


# ---------------------------------------------------------------- 출차 급증과 맞추기

def _minutes(clock: str) -> int:
    return int(clock[:2]) * 60 + int(clock[3:5])


def _same_show(a: str, b: str) -> bool:
    """두 표의 공연 이름이 같은 공연인지: 글자·숫자만 남겼을 때 네 글자 이상 겹치면 같다고 봄(표기가 서로 달라서)."""
    a, b = (re.sub(r"[^0-9a-z가-힣]", "", s.lower()) for s in (a, b))
    return any(a[i:i + 4] in b for i in range(max(1, len(a) - 3)))


def analyze(session_list: list[dict], surge_list: list[dict]) -> list[dict]:
    """날짜가 겹치고 출차 급증을 찾은 날마다: 마지막 회차 시작→급증 시작(분), 급증 시작−예정 종료(분), 쓸지 말지."""
    surges = {r["날짜"]: r for r in surge_list if r.get("급증_시작")}
    rows = []
    for s in session_list:
        surge = surges.get(s["날짜"])
        if not surge:
            continue
        onset = _minutes(surge["급증_시작"])
        onset += 1440 if onset < 12 * 60 else 0  # 자정을 넘긴 급증
        lag = onset - _minutes(s["마지막_시작"])
        runtime = int(s["러닝타임_분"]) if str(s["러닝타임_분"]).strip() else None
        skip = ("그날 가장 큰 공연이 다른 공연" if not _same_show(s["공연명"], surge["공연명"])
                else "회차 시각 오류 의심" if not LAG_RANGE[0] <= lag <= LAG_RANGE[1] else "")
        rows.append({
            "날짜": s["날짜"], "요일": s["요일"], "공연명": s["공연명"], "마지막_시작": s["마지막_시작"], "러닝타임_분": "" if runtime is None else runtime,
            "급증_시작": surge["급증_시작"], "시작→급증_분": lag, "급증−예정종료_분": "" if runtime is None else lag - runtime,
            "50%_분": surge["50%_분"], "90%_분": surge["90%_분"], "최대관람객수": surge["최대관람객수"], "제외": skip,
        })
    return rows


def _spread(values: list[float]) -> dict | None:
    if not values:
        return None
    ordered = sorted(values)
    at = lambda p: ordered[min(len(ordered) - 1, int(p * (len(ordered) - 1) + .5))]  # noqa: E731
    return {"일수": len(ordered), "중앙값": statistics.median(ordered), "25%": at(.25), "75%": at(.75), "최소": ordered[0], "최대": ordered[-1]}


def summarize(rows: list[dict]) -> dict:
    used = [r for r in rows if not r["제외"]]
    with_runtime = [r for r in used if r["러닝타임_분"] != ""]
    by_show: dict[str, list[int]] = {}
    for r in used:
        by_show.setdefault(r["공연명"], []).append(r["시작→급증_분"])
    return {
        "겹친_날": len(rows), "쓴_날": len(used),
        "뺀_날": {reason: sum(1 for r in rows if r["제외"] == reason) for reason in sorted({r["제외"] for r in rows} - {""})},
        "시작→출차_급증_분": _spread([r["시작→급증_분"] for r in used]),
        "요일별_시작→출차_급증_분": {day: _spread([r["시작→급증_분"] for r in used if r["요일"] == day]) for day in "금토일"},
        "급증_시작−예정_종료_분": _spread([r["급증−예정종료_분"] for r in with_runtime]),
        "같은_공연_회차_사이_차이_분": _spread([max(v) - min(v) for v in by_show.values() if len(v) > 1]),
        "주의": "출차 급증은 차로 온 관객이 주차장 출구를 지나는 시각이라 공연 종료보다 늦습니다. 예정 러닝타임은 KOPIS에 등록된 값이며 절반쯤은 비어 있습니다.",
    }


# ---------------------------------------------------------------- 실행

def _read(path: Path) -> list[dict]:
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def _write(path: Path, rows: list[dict], fields: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def main() -> None:
    ap = argparse.ArgumentParser(description="KOPIS 회차 시각과 출차 급증 시각 비교")
    ap.add_argument("--fetch", action="store_true", help="KOPIS에서 다시 받음(인증키 필요)")
    ap.add_argument("--key-file", help="인증키만 한 줄 들어 있는 파일(없으면 환경변수 KOPIS_KEY)")
    ap.add_argument("--first", default="2025-01", help="받을 첫 달 YYYY-MM")
    ap.add_argument("--last", default="2026-11", help="받을 마지막 달 YYYY-MM")
    args = ap.parse_args()
    if args.fetch:
        key = Path(args.key_file).expanduser().read_text(encoding="utf-8").strip() if args.key_file else os.environ.get("KOPIS_KEY", "")
        if not key:
            raise SystemExit("인증키가 없습니다. --key-file 파일 이나 환경변수 KOPIS_KEY로 넘겨 주세요.")
        rows = fetch(key, args.first, args.last)
        _write(SESSIONS, rows, SESSION_FIELDS)
        print(f"저장: {SESSIONS.relative_to(ROOT)} ({len(rows)}일, {len({r['KOPIS_ID'] for r in rows})}개 공연)")
    if not SESSIONS.exists():
        raise SystemExit(f"{SESSIONS.relative_to(ROOT)}가 없습니다. --fetch로 먼저 받아 주세요.")
    rows = analyze(_read(SESSIONS), _read(SURGES))
    _write(OUT / "start_to_surge.csv", rows, list(rows[0]) if rows else [])
    summary = summarize(rows)
    (OUT / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
