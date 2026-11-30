"""서울시 실시간 도시데이터 '전체 항목' 수집기 (조용필 공연용, 인구 수집기와 따로 돕니다).

collect.py는 인구(citydata_ppltn)만 받습니다. 이 수집기는 같은 서비스의 전체 항목(citydata)을 받아
인구·연령대 비율에 더해 지하철·버스 실시간 승하차(최근 5·10·30분), 주차장 현재 대수, 따릉이, 도로 속도, 날씨, 상권 결제를 함께 남깁니다.
API 키는 환경변수 SEOUL_API_KEY에서만 읽고, 어디에도 출력하거나 저장하지 않습니다.

사용법
  # 시간표(schedule.json)에서 이름에 '조용필'이 들어간 공연만, 끝을 60분 늘려 수집 (GitHub Actions 예약 실행용)
  python3 collector/collect_citydata.py --schedule collector/schedule.json --only 조용필 --extend-minutes 60

  # 지금부터 N분 동안 수집 (시험용)
  python3 collector/collect_citydata.py --minutes 10 --label test

저장 (data/raw/citydata/)
- segments/<공연>/<구간>-<실행>.csv   조회마다 한 줄 요약(SUMMARY_FIELDS). 인구 열은 collect.py의 CSV와 이름이 같아 검증 코드가 그대로 읽습니다.
- segments/<공연>/<구간>-<실행>.jsonl 추린 원본(KEEP 항목만). 전체 응답은 한 번에 15만 글자쯤이라 저장소에 넣지 않습니다.
- <공연>.csv                          인구 기준시각마다 가장 늦게 조회한 유효값 한 줄(collect.py와 같은 병합 규칙)
- --full-dir 폴더/<구간>-<실행>.jsonl.gz 전체 응답 원본(주면 저장. Actions에서는 아티팩트로만 보관)
"""

from __future__ import annotations

import argparse
import csv
import gzip
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path

if __package__:
    from . import collect as base
    from .publish import merge_observations, publish
else:
    import collect as base
    from publish import merge_observations, publish

ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = ROOT / "data" / "raw" / "citydata"
API_URL = "http://openapi.seoul.go.kr:8088/{key}/json/citydata/1/5/{area}"
DEFAULT_INTERVAL = 120  # 호출 간격(초). 자료는 약 5분마다 바뀌고 응답이 커서 인구 수집기(60초)보다 드물게 부릅니다.

RIDE_WINDOWS = (("5", "5WTHN"), ("10", "10WTHN"), ("30", "30WTHN"), ("acml", "ACML"))  # 최근 5·10·30분, 그날 누적
RIDE_FIELDS = [f"{mode}_{way}_{name}_{edge}" for mode in ("sub", "bus") for name, _ in RIDE_WINDOWS for way in ("on", "off") for edge in ("min", "max")]
SUMMARY_FIELDS = base.CSV_FIELDS[:-2] + [
    "sub_time", "sub_stn_cnt", "bus_time", "bus_stn_cnt", *RIDE_FIELDS,
    "prk_lots", "prk_capacity", "prk_current", "prk_time",  # 실시간 연동된 주차장만 더한 값
    "bike_spots", "bike_parked", "road_spd", "road_idx", "road_time", "temp", "precpt_type", "weather_time",
    "cmrcl_lvl", "cmrcl_payment_cnt", "cmrcl_time",
] + base.CSV_FIELDS[-2:]  # result_code, status

# 추린 원본에 남길 항목: 항목 이름 → 남길 열(None이면 그대로)
KEEP = {
    "LIVE_PPLTN_STTS": None, "LIVE_SUB_PPLTN": None, "LIVE_BUS_PPLTN": None,
    "PRK_STTS": ["PRK_NM", "PRK_CD", "PRK_TYPE", "CPCTY", "CUR_PRK_CNT", "CUR_PRK_TIME", "CUR_PRK_YN", "LNG", "LAT"],
    "SBIKE_STTS": ["SBIKE_SPOT_NM", "SBIKE_SPOT_ID", "SBIKE_PARKING_CNT", "SBIKE_RACK_CNT", "SBIKE_SHARED"],
    "ROAD_TRAFFIC_STTS": ["AVG_ROAD_DATA"],
    "WEATHER_STTS": ["WEATHER_TIME", "TEMP", "HUMIDITY", "WIND_SPD", "PRECIPITATION", "PRECPT_TYPE", "PCP_MSG"],
    "LIVE_CMRCL_STTS": None,
}
DROP_INSIDE = {"FCST_PPLTN"}  # 인구 예측 12개(용량만 큼)


def fetch(key: str, area: str, timeout: int = 30, retries: int = 3) -> dict:
    """전체 항목을 호출해 JSON을 돌려줍니다. 실패하면 키를 가린 오류 메시지와 함께 예외를 냅니다."""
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


def _one(value) -> dict:
    """항목이 목록이면 첫 원소, 사전이면 그대로, 아니면 빈 사전."""
    if isinstance(value, list):
        value = value[0] if value else {}
    return value if isinstance(value, dict) else {}


def _number(value) -> float | None:
    try:
        return float(str(value).replace(",", ""))
    except (TypeError, ValueError):
        return None


def _city(data: dict) -> dict:
    city = data.get("CITYDATA")
    return city if isinstance(city, dict) else {}


def to_row(data: dict, fetched_at: datetime) -> dict:
    """전체 항목 응답 하나를 요약 한 줄로 바꿉니다. 인구가 없으면 status는 empty(다른 항목은 있는 대로 채움)."""
    result = data.get("RESULT") or {}
    city = _city(data)
    row = {field: "" for field in SUMMARY_FIELDS}
    row["fetched_at_kst"] = fetched_at.strftime("%Y-%m-%d %H:%M:%S")
    row["result_code"] = result.get("RESULT.CODE") or result.get("CODE") or ""
    people = _one(city.get("LIVE_PPLTN_STTS"))
    row.update({
        "ppltn_time": people.get("PPLTN_TIME", ""), "area_cd": people.get("AREA_CD", ""), "area_nm": people.get("AREA_NM", ""),
        "congest_lvl": people.get("AREA_CONGEST_LVL", ""), "ppltn_min": people.get("AREA_PPLTN_MIN", ""), "ppltn_max": people.get("AREA_PPLTN_MAX", ""),
        "male_rate": people.get("MALE_PPLTN_RATE", ""), "female_rate": people.get("FEMALE_PPLTN_RATE", ""),
        "resnt_rate": people.get("RESNT_PPLTN_RATE", ""), "non_resnt_rate": people.get("NON_RESNT_PPLTN_RATE", ""), "replace_yn": people.get("REPLACE_YN", ""),
    })
    for age in (0, 10, 20, 30, 40, 50, 60, 70):
        row[f"rate_{age}"] = people.get(f"PPLTN_RATE_{age}", "")
    for mode, section in (("sub", "LIVE_SUB_PPLTN"), ("bus", "LIVE_BUS_PPLTN")):
        ride, prefix = _one(city.get(section)), mode.upper()
        row[f"{mode}_time"], row[f"{mode}_stn_cnt"] = ride.get(f"{prefix}_STN_TIME", ""), ride.get(f"{prefix}_STN_CNT", "")
        for name, code in RIDE_WINDOWS:
            for way, word in (("on", "GTON"), ("off", "GTOFF")):
                for edge in ("min", "max"):
                    row[f"{mode}_{way}_{name}_{edge}"] = ride.get(f"{prefix}_{code}_{word}_PPLTN_{edge.upper()}", "")
    lots = [p for p in city.get("PRK_STTS") or [] if isinstance(p, dict) and p.get("CUR_PRK_YN") == "Y" and _number(p.get("CUR_PRK_CNT")) is not None]
    if lots:
        row["prk_lots"] = len(lots)
        row["prk_capacity"] = round(sum(_number(p.get("CPCTY")) or 0 for p in lots))
        row["prk_current"] = round(sum(_number(p["CUR_PRK_CNT"]) for p in lots))
        row["prk_time"] = max(str(p.get("CUR_PRK_TIME", "")) for p in lots)
    bikes = [b for b in city.get("SBIKE_STTS") or [] if isinstance(b, dict) and _number(b.get("SBIKE_PARKING_CNT")) is not None]
    if bikes:
        row["bike_spots"], row["bike_parked"] = len(bikes), round(sum(_number(b["SBIKE_PARKING_CNT"]) for b in bikes))
    road = _one((city.get("ROAD_TRAFFIC_STTS") or {}).get("AVG_ROAD_DATA") if isinstance(city.get("ROAD_TRAFFIC_STTS"), dict) else None)
    row["road_spd"], row["road_idx"], row["road_time"] = road.get("ROAD_TRAFFIC_SPD", ""), road.get("ROAD_TRAFFIC_IDX", ""), road.get("ROAD_TRAFFIC_TIME", "")
    weather = _one(city.get("WEATHER_STTS"))
    row["temp"], row["precpt_type"], row["weather_time"] = weather.get("TEMP", ""), weather.get("PRECPT_TYPE", ""), weather.get("WEATHER_TIME", "")
    shops = _one(city.get("LIVE_CMRCL_STTS"))
    row["cmrcl_lvl"], row["cmrcl_payment_cnt"], row["cmrcl_time"] = shops.get("AREA_CMRCL_LVL", ""), shops.get("AREA_SH_PAYMENT_CNT", ""), shops.get("CMRCL_TIME", "")
    has_people = bool(row["ppltn_time"]) and row["ppltn_min"] not in ("", None) and row["ppltn_max"] not in ("", None)
    row["status"] = "ok" if has_people else "empty"
    return row


def trim(data: dict) -> dict:
    """저장소에 넣을 만큼만 추린 원본: KEEP에 적은 항목과 열만 남깁니다."""
    city, out = _city(data), {}
    for section, columns in KEEP.items():
        value = city.get(section)
        if value in (None, [], {}):
            continue
        def pick(item):
            if not isinstance(item, dict):
                return item
            return {k: v for k, v in item.items() if (columns is None or k in columns) and k not in DROP_INSIDE}
        out[section] = [pick(item) for item in value] if isinstance(value, list) else pick(value)
    return {"AREA_NM": city.get("AREA_NM", ""), "AREA_CD": city.get("AREA_CD", ""), **out}


def append_csv(path: Path, row: dict) -> None:
    new_file = not path.exists()
    with path.open("a", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=SUMMARY_FIELDS)
        if new_file:
            writer.writeheader()
        writer.writerow(row)


def append_jsonl(path: Path, fetched_at: datetime, payload: dict, compress: bool = False) -> None:
    record = json.dumps({"fetched_at_kst": fetched_at.strftime("%Y-%m-%d %H:%M:%S"), "response": payload}, ensure_ascii=False) + "\n"
    opener = gzip.open if compress else open
    with opener(path, "at", encoding="utf-8") as f:
        f.write(record)


def narrowed(schedule: dict, only: str, extend_minutes: int) -> dict:
    """이름에 only가 들어간 공연만 남기고, 각 창의 끝을 extend_minutes만큼 늘린 시간표."""
    windows = []
    for event in schedule["windows"]:
        if only and only not in event["label"]:
            continue
        end = base.parse_kst(event["end"]) + timedelta(minutes=extend_minutes)
        windows.append({**event, "end": end.strftime("%Y-%m-%dT%H:%M")})
    return {**schedule, "windows": windows}


def run(key: str, area: str, label: str, until: datetime, interval: int, segment: str | None = None, full_dir: Path | None = None) -> int:
    on_actions = os.environ.get("GITHUB_ACTIONS") == "true"
    run_id = os.environ.get("GITHUB_RUN_ID") or base.now_kst().strftime("%Y%m%dT%H%M%S%f")
    name = f"{segment or 'manual'}-{run_id}-{os.environ.get('GITHUB_RUN_ATTEMPT', '1')}"
    stem = OUT_DIR / "segments" / label / name if segment or on_actions else OUT_DIR / label
    stem.parent.mkdir(parents=True, exist_ok=True)
    csv_path, jsonl_path = stem.with_suffix(".csv"), stem.with_suffix(".jsonl")
    full_path = None
    if full_dir is not None:
        full_dir.mkdir(parents=True, exist_ok=True)
        full_path = full_dir / f"{label}-{name}.jsonl.gz"
    if on_actions and os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as outputs:
            print(f"raw_stem={stem.relative_to(ROOT)}", file=outputs)
            print(f"full_path={full_path or ''}", file=outputs)

    def checkpoint() -> bool:
        if on_actions and os.environ.get("GITHUB_REF") == "refs/heads/main":
            try:
                publish(ROOT, OUT_DIR, label, [csv_path, jsonl_path])
            except (OSError, RuntimeError, subprocess.CalledProcessError) as exc:
                base.log(f"저장소 반영 실패 ({type(exc).__name__}) · 실행별 원본 보관")
                return False
        return True

    until = min(until, base.now_kst() + timedelta(minutes=base.MAX_RUN_MINUTES))
    base.log(f"전체 항목 수집 시작: {label} {segment or 'manual'} (끝: {until:%m/%d %H:%M}, 간격 {interval}초)")
    ok = fail = 0
    last_commit = base.now_kst()
    while base.now_kst() < until:
        fetched_at = base.now_kst()
        try:
            data = fetch(key, area)
            row = to_row(data, fetched_at)
            if full_path is not None:
                append_jsonl(full_path, fetched_at, data, compress=True)
            if row["status"] == "ok":
                append_jsonl(jsonl_path, fetched_at, trim(data))
                ok += 1
                base.log(f"{row['ppltn_time']} 인구 {row['ppltn_min']}~{row['ppltn_max']} · 지하철 5분 승차 {row['sub_on_5_min']}~{row['sub_on_5_max']}"
                         f" · 버스 5분 승차 {row['bus_on_5_min']}~{row['bus_on_5_max']} · 주차 {row['prk_current'] or '-'}/{row['prk_capacity'] or '-'}")
            else:
                fail += 1
                base.log("유효한 인구 관측이 없는 응답")
        except Exception as exc:  # 한 번 실패해도 멈추지 않습니다.
            row = {field: "" for field in SUMMARY_FIELDS}
            row["fetched_at_kst"] = fetched_at.strftime("%Y-%m-%d %H:%M:%S")
            row["status"] = f"error: {type(exc).__name__}"
            fail += 1
            base.log(row["status"])
        append_csv(csv_path, row)
        if base.now_kst() - last_commit >= timedelta(minutes=base.COMMIT_EVERY_MINUTES):
            checkpoint()
            last_commit = base.now_kst()
        remaining = (until - base.now_kst()).total_seconds()
        if remaining <= 0:
            break
        time.sleep(min(interval, remaining))

    saved = checkpoint()
    if segment and not on_actions:
        merge_observations(OUT_DIR, label)
    base.log(f"전체 항목 수집 종료: 성공 {ok}회, 실패 {fail}회 → {csv_path.relative_to(ROOT)}")
    return 0 if ok > 0 and saved else 1


def main() -> int:
    parser = argparse.ArgumentParser(description="올림픽공원 실시간 도시데이터 전체 항목 수집기")
    parser.add_argument("--schedule", help="공연 시간대 파일 (schedule.json)")
    parser.add_argument("--only", default="", help="이름에 이 글자가 들어간 공연만 (예: 조용필)")
    parser.add_argument("--extend-minutes", type=int, default=0, help="시간표의 끝을 이만큼 늘림")
    parser.add_argument("--minutes", type=int, help="지금부터 이 시간(분)만큼 수집")
    parser.add_argument("--label", default="manual", help="--minutes 사용 시 파일 이름")
    parser.add_argument("--interval", type=int, help="호출 간격(초)")
    parser.add_argument("--full-dir", type=Path, help="전체 응답 원본(gzip)을 둘 폴더. 저장소 밖을 권함")
    args = parser.parse_args()

    key = os.environ.get("SEOUL_API_KEY", "").strip()
    if not key:
        base.log("SEOUL_API_KEY 환경변수가 없습니다. 저장소 Secrets를 확인하세요.")
        return 1
    interval = args.interval or DEFAULT_INTERVAL
    if args.minutes:
        label = f"{base.now_kst():%m%d}_{args.label}"
        return run(key, "올림픽공원", label, base.now_kst() + timedelta(minutes=args.minutes), interval, full_dir=args.full_dir)
    if not args.schedule:
        parser.error("--schedule 또는 --minutes 중 하나가 필요합니다.")
    schedule = narrowed(json.loads(Path(args.schedule).read_text(encoding="utf-8")), args.only, args.extend_minutes)
    window = base.pick_window(schedule, base.now_kst())
    base.log(f"이벤트 {os.environ.get('GITHUB_EVENT_NAME', 'local')} · 예약 {os.environ.get('SCHEDULE_CRON') or '—'} · 선택 {window}")
    if window is None:
        base.log("지금은 수집 시간대가 아닙니다. 종료합니다.")
        return 1 if os.environ.get("GITHUB_EVENT_NAME") == "schedule" else 0
    return run(key, schedule.get("area", "올림픽공원"), window["label"], window["end"], interval, window["segment"], args.full_dir)


if __name__ == "__main__":
    sys.exit(main())
