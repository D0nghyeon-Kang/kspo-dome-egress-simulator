"""서울시 실시간 도시데이터(인구) 수집기.

올림픽공원의 실시간 인구를 일정 간격으로 받아 CSV와 원본 JSONL로 쌓습니다.
API 키는 환경변수 SEOUL_API_KEY에서만 읽고, 어디에도 출력하거나 저장하지 않습니다.

사용법
  # schedule.json의 공연 시간대 안이면 그 시간대 끝까지 수집 (GitHub Actions 예약 실행용)
  python3 collector/collect.py --schedule collector/schedule.json

  # 지금부터 N분 동안 수집 (시험용)
  python3 collector/collect.py --minutes 15 --label test
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

if __package__:
    from .publish import merge_observations, publish
else:
    from publish import merge_observations, publish

KST = timezone(timedelta(hours=9))
ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = ROOT / "data" / "raw" / "population"
API_URL = "http://openapi.seoul.go.kr:8088/{key}/json/citydata_ppltn/1/5/{area}"

# 실행 한 번에 쓸 수 있는 최대 시간(분). GitHub Actions 작업 제한(360분)보다 짧게.
MAX_RUN_MINUTES = 320
# 이 간격(분)마다 수집한 파일을 저장소에 커밋해 둡니다. 작업이 중간에 끊겨도 데이터가 남도록.
COMMIT_EVERY_MINUTES = 20
# 예약 실행이 시간대 시작보다 이만큼 일찍 와도 수집을 시작합니다.
EARLY_START_MINUTES = 30

CSV_FIELDS = [
    "fetched_at_kst",
    "ppltn_time",
    "area_cd",
    "area_nm",
    "congest_lvl",
    "ppltn_min",
    "ppltn_max",
    "male_rate",
    "female_rate",
    "rate_0",
    "rate_10",
    "rate_20",
    "rate_30",
    "rate_40",
    "rate_50",
    "rate_60",
    "rate_70",
    "resnt_rate",
    "non_resnt_rate",
    "replace_yn",
    "result_code",
    "status",
]


def now_kst() -> datetime:
    return datetime.now(KST)


def parse_kst(text: str) -> datetime:
    return datetime.fromisoformat(text).replace(tzinfo=KST)


def log(message: str) -> None:
    print(f"[{now_kst():%Y-%m-%d %H:%M:%S}] {message}", flush=True)


def fetch(key: str, area: str, timeout: int = 20, retries: int = 3) -> dict:
    """API를 호출해 JSON을 돌려줍니다. 실패하면 키를 가린 오류 메시지와 함께 예외를 냅니다."""
    url = API_URL.format(key=urllib.parse.quote(key), area=urllib.parse.quote(area))
    last_error = "unknown"
    for attempt in range(1, retries + 1):
        try:
            with urllib.request.urlopen(url, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            last_error = f"HTTP {exc.code}"
        except urllib.error.URLError as exc:
            last_error = f"연결 실패 ({type(exc.reason).__name__})"
        except (TimeoutError, json.JSONDecodeError) as exc:
            last_error = type(exc).__name__
        last_error = last_error.replace(key, "***")
        if attempt < retries:
            time.sleep(5 * attempt)
    raise RuntimeError(last_error)


def to_row(data: dict, fetched_at: datetime) -> dict:
    """API 응답 하나를 CSV 한 줄로 바꿉니다."""
    result = data.get("RESULT") or {}
    code = result.get("RESULT.CODE") or result.get("CODE") or ""
    items = data.get("SeoulRtd.citydata_ppltn") or []
    row = {field: "" for field in CSV_FIELDS}
    row["fetched_at_kst"] = fetched_at.strftime("%Y-%m-%d %H:%M:%S")
    row["result_code"] = code
    if not items:
        row["status"] = "empty"
        return row
    item = items[0]
    row.update(
        {
            "ppltn_time": item.get("PPLTN_TIME", ""),
            "area_cd": item.get("AREA_CD", ""),
            "area_nm": item.get("AREA_NM", ""),
            "congest_lvl": item.get("AREA_CONGEST_LVL", ""),
            "ppltn_min": item.get("AREA_PPLTN_MIN", ""),
            "ppltn_max": item.get("AREA_PPLTN_MAX", ""),
            "male_rate": item.get("MALE_PPLTN_RATE", ""),
            "female_rate": item.get("FEMALE_PPLTN_RATE", ""),
            "resnt_rate": item.get("RESNT_PPLTN_RATE", ""),
            "non_resnt_rate": item.get("NON_RESNT_PPLTN_RATE", ""),
            "replace_yn": item.get("REPLACE_YN", ""),
            "status": "ok",
        }
    )
    for age in (0, 10, 20, 30, 40, 50, 60, 70):
        row[f"rate_{age}"] = item.get(f"PPLTN_RATE_{age}", "")
    if not row["ppltn_time"] or row["ppltn_min"] in ("", None) or row["ppltn_max"] in ("", None):
        row["status"] = "empty"
    return row


def append_csv(path: Path, row: dict) -> None:
    new_file = not path.exists()
    with path.open("a", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=CSV_FIELDS)
        if new_file:
            writer.writeheader()
        writer.writerow(row)


def append_jsonl(path: Path, fetched_at: datetime, data: dict) -> None:
    record = {"fetched_at_kst": fetched_at.strftime("%Y-%m-%d %H:%M:%S"), "response": data}
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")


def collection_segments(schedule: dict):
    for event in schedule["windows"]:
        start, end = parse_kst(event["start"]), parse_kst(event["end"])
        early_end = min(start + timedelta(hours=4), end)
        yield {"label": event["label"], "segment": "early", "start": start, "end": early_end}
        if early_end < end:
            yield {"label": event["label"], "segment": "late",
                   "start": start + timedelta(minutes=150), "end": end}


def pick_window(schedule: dict, current: datetime) -> dict | None:
    early = timedelta(minutes=EARLY_START_MINUTES)
    eligible = (w for w in collection_segments(schedule) if w["start"] - early <= current < w["end"])
    return max(eligible, key=lambda w: w["start"], default=None)


def run(key: str, area: str, label: str, until: datetime, interval: int, segment: str | None = None) -> int:
    on_actions = os.environ.get("GITHUB_ACTIONS") == "true"
    if segment or on_actions:
        run_id = os.environ.get("GITHUB_RUN_ID") or now_kst().strftime("%Y%m%dT%H%M%S%f")
        attempt = os.environ.get("GITHUB_RUN_ATTEMPT", "1")
        stem = OUT_DIR / "segments" / label / f"{segment or 'manual'}-{run_id}-{attempt}"
    else:
        stem = OUT_DIR / label
    stem.parent.mkdir(parents=True, exist_ok=True)
    csv_path, jsonl_path = stem.with_suffix(".csv"), stem.with_suffix(".jsonl")
    if on_actions and os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as outputs:
            print(f"raw_stem={stem.relative_to(ROOT)}", file=outputs)

    def checkpoint():
        if on_actions and os.environ.get("GITHUB_REF") == f"refs/heads/{os.environ.get('PUBLISH_BRANCH') or 'main'}":
            try:
                publish(ROOT, OUT_DIR, label, [csv_path, jsonl_path])
            except (OSError, RuntimeError, subprocess.CalledProcessError) as exc:
                log(f"저장소 반영 실패 ({type(exc).__name__}) · 실행별 원본 보관")
                return False
        return True
    hard_stop = now_kst() + timedelta(minutes=MAX_RUN_MINUTES)
    until = min(until, hard_stop)
    log(f"수집 시작: {label} {segment or 'manual'} (끝: {until:%m/%d %H:%M}, 간격 {interval}초)")

    ok = fail = 0
    observed = set()
    last_commit = now_kst()
    while now_kst() < until:
        fetched_at = now_kst()
        try:
            data = fetch(key, area)
            row = to_row(data, fetched_at)
            if row["status"] == "ok":
                append_jsonl(jsonl_path, fetched_at, data)
                ok += 1
                observed.add(row["ppltn_time"])
                log(f"{row['ppltn_time']} 인구 {row['ppltn_min']}~{row['ppltn_max']} ({row['congest_lvl']})")
            else:
                fail += 1
                log("유효한 인구 관측이 없는 응답")
        except Exception as exc:  # 한 번 실패해도 멈추지 않습니다.
            row = {field: "" for field in CSV_FIELDS}
            row["fetched_at_kst"] = fetched_at.strftime("%Y-%m-%d %H:%M:%S")
            row["status"] = f"error: {type(exc).__name__}"
            fail += 1
            log(row["status"])
        append_csv(csv_path, row)

        if now_kst() - last_commit >= timedelta(minutes=COMMIT_EVERY_MINUTES):
            checkpoint()
            last_commit = now_kst()

        remaining = (until - now_kst()).total_seconds()
        if remaining <= 0:
            break
        time.sleep(min(interval, remaining))

    saved = checkpoint()
    if segment and not on_actions:
        merge_observations(OUT_DIR, label)
    log(f"수집 종료: 고유 기준시각 {len(observed)}개, 성공 {ok}회, 실패 {fail}회 → {csv_path.relative_to(ROOT)}")
    return 0 if ok > 0 and saved else 1


def main() -> int:
    parser = argparse.ArgumentParser(description="올림픽공원 실시간 인구 수집기")
    parser.add_argument("--schedule", help="공연 시간대 파일 (schedule.json)")
    parser.add_argument("--minutes", type=int, help="지금부터 이 시간(분)만큼 수집")
    parser.add_argument("--label", default="manual", help="--minutes 사용 시 파일 이름")
    parser.add_argument("--interval", type=int, help="호출 간격(초)")
    args = parser.parse_args()

    key = os.environ.get("SEOUL_API_KEY", "").strip()
    if not key:
        log("SEOUL_API_KEY 환경변수가 없습니다. 저장소 Secrets를 확인하세요.")
        return 1

    if args.minutes:
        interval = args.interval or 120
        label = f"{now_kst():%m%d}_{args.label}"
        return run(key, "올림픽공원", label, now_kst() + timedelta(minutes=args.minutes), interval)

    if not args.schedule:
        parser.error("--schedule 또는 --minutes 중 하나가 필요합니다.")
    schedule = json.loads(Path(args.schedule).read_text(encoding="utf-8"))
    window = pick_window(schedule, now_kst())
    log(f"이벤트 {os.environ.get('GITHUB_EVENT_NAME', 'local')} · 예약 {os.environ.get('SCHEDULE_CRON') or '—'} · 선택 {window}")
    if window is None:
        # GitHub 예약 실행은 몇 시간씩 늦게 도는 일이 잦아(11/20~27 모두 7~9시간 지연) 시간대를 놓친 실행이 많습니다.
        # 이건 수집 실패가 아니므로(본 수집은 직접 실행) 실패 메일이 가지 않게 정상 종료하고, 경고만 남깁니다.
        log("지금은 수집 시간대가 아닙니다. 종료합니다.")
        if os.environ.get("GITHUB_EVENT_NAME") == "schedule":
            print(f"::warning::예약 실행이 늦게 시작돼 수집 시간대를 지났습니다(예약 {os.environ.get('SCHEDULE_CRON') or '?'}).", flush=True)
        return 0
    interval = args.interval or schedule.get("interval_seconds", 120)
    return run(key, schedule.get("area", "올림픽공원"), window["label"], window["end"], interval, window["segment"])


if __name__ == "__main__":
    sys.exit(main())
