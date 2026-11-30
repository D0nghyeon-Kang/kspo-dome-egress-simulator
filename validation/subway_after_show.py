"""2025년 대형 공연일에 올림픽공원역(5·9호선)에서 공연 뒤 늘어난 승차를 시간대별로 재서, 관람객 수와 견줍니다.

  python3 validation/subway_after_show.py            → data/processed/subway/, docs/지하철_공연후_승차.md
  python3 validation/subway_after_show.py --dry-run  → 파일을 쓰지 않고 화면에만 출력

알고 싶은 것
1. 관람객 가운데 몇 %가 공연 뒤 올림픽공원역에서 타는가 (관람객 수 → 승차 인원의 관계)
2. 공연이 끝나고 얼마 만에 역에서 타는가 (1시간 단위 자료지만, 공연마다 끝나는 분이 달라 그 차이로 더 잘게 볼 수 있음)

자료
- 9호선: data/raw/subway_line9_v1/line9_hourly_2025.csv (서울교통공사 9호선 2·3단계 역별 일별 시간대별 승하차)
- 5호선: data/raw/data_inputs_v2/subway/raw_hourly_boarding_2025.csv (서울교통공사 역별 일별 시간대별 승차, 18시 이후)
- 날짜 구분·관람객 수: data/raw/data_inputs_v2/subway/day_classification_2025.csv, table3_by_event_day.csv
- 출차 급증 시작 시각: data/processed/parking/show_day_surges.csv (공연이 끝난 시각 대신 씀. 실제 종료보다 몇 분 늦음)

방법
- 평소 승차: 같은 요일 비공연일의 시간대별 평균. 토·일은 비공연일이 없어 평일 비공연일 전체의 평균을 씁니다(저녁 승차는 평소 시간당 수백 명이라 공연 뒤 수천 명에 견주면 작음).
- 공연 뒤 승차 = 출차 급증이 시작된 시간대부터 자정 넘어 1시까지, (그날 승차 − 평소 승차)의 합. 급증을 못 찾은 날은 마지막 공연 시간대부터.
- 역 이용 비율 = 공연 뒤 승차 ÷ 최대 관람객 수.
- 타는 시각: 급증이 h시 m분에 시작됐으면, h시대 승차 비율은 '급증 시작 뒤 (60−m)분 안에 탄 비율', h+1시대까지의 비율은 '(120−m)분 안에 탄 비율'입니다.
"""

from __future__ import annotations

import argparse
import csv
import json
import statistics
import sys
from datetime import date, timedelta
from pathlib import Path

if __package__:
    from . import mode_share as ms
else:
    import mode_share as ms

ROOT = Path(__file__).resolve().parents[1]
LINE9 = ROOT / "data/raw/subway_line9_v1/line9_hourly_2025.csv"
LINE5 = ROOT / "data/raw/data_inputs_v2/subway/raw_hourly_boarding_2025.csv"
CLASSES = ROOT / "data/raw/data_inputs_v2/subway/day_classification_2025.csv"
OUT = ROOT / "data/processed/subway"
DOC = ROOT / "docs/지하철_공연후_승차.md"
STATION9, STATION5 = "올림픽공원(9호선)", "올림픽공원(5호선)"
HOURS = list(range(18, 25))  # 18시대~23시대, 24 = 자정~1시
ARRIVAL_HOURS = 3  # 공연 시작 전 이만큼의 하차를 '지하철로 온 관객'으로 봄
ONSET = "출차 급증 시작"
DAY_FIELDS = ["날짜", "요일", "공연", "구분", "관객층", "최대관람객수", "기준_시각", "기준_출처", "9호선_공연뒤_승차", "5호선_공연뒤_승차",
              "역_이용_비율", "9호선_몫", "첫_시간대까지_분", "첫_시간대_비율", "둘째_시간대까지_비율", "9호선_공연전_하차_비율"]
BINS = [(0, 15), (15, 30), (30, 45), (45, 60), (60, 75), (75, 90), (90, 120)]


def _read(path: Path) -> list[dict]:
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def hourly(line9: list[dict], line5: list[dict]) -> dict:
    """{(역, 구분, 날짜): {시: 인원}}. 24시는 자정~1시(9호선은 다음 날 행의 00-01시, 5호선은 '24시이후')."""
    out: dict[tuple, dict[int, float]] = {}
    early = {}
    for r in line9:
        if r["역"] != STATION9:
            continue
        out[(STATION9, r["구분"], r["날짜"])] = {h: float(r[f"{h:02d}-{h + 1:02d}시"]) for h in range(0, 24)}
        early[(r["구분"], r["날짜"])] = float(r["00-01시"])
    for (station, kind, day), hours in out.items():
        following = (date.fromisoformat(day) + timedelta(days=1)).isoformat()
        hours[24] = early.get((kind, following), 0.0)
    for r in line5:
        if r["역"] != STATION5:
            continue
        hours = {h: float(r[f"{h}-{h + 1}시간대"]) for h in range(18, 24)}
        hours[24] = float(r["24시이후"])
        out[(STATION5, "승차", r["날짜"])] = hours
    return out


def baselines(counts: dict, classes: list[dict], min_days: int = 10) -> dict:
    """{(역, 구분, 요일): {시: 평소 인원}}. 같은 요일 비공연일이 min_days일 이상이면 그 평균, 아니면 비공연일 전체 평균."""
    quiet = [(c["날짜"], c["요일"]) for c in classes if c["구분"] == "비공연일"]
    out = {}
    for station, kind in {(k[0], k[1]) for k in counts}:
        def mean(days):
            rows = [counts[(station, kind, d)] for d in days if (station, kind, d) in counts]
            return {h: statistics.mean(r[h] for r in rows) for h in rows[0]} if rows else {}
        overall = mean([d for d, _ in quiet])
        for weekday in "월화수목금토일":
            same = [d for d, w in quiet if w == weekday]
            out[(station, kind, weekday)] = mean(same) if len(same) >= min_days else overall
    return out


def _excess(counts: dict, base: dict, station: str, kind: str, day: str, weekday: str, hours) -> dict[int, float]:
    row, usual = counts.get((station, kind, day)), base.get((station, kind, weekday), {})
    return {} if row is None else {h: row[h] - usual.get(h, 0.0) for h in hours if h in row}


def day_rows(days: list[dict], counts: dict, base: dict, surges: list[dict], starts: dict[str, str]) -> list[dict]:
    """days: mode_share.day_rows의 행(날짜·요일·공연·구분·관객층·최대관람객수). starts: 날짜 → 마지막 회차 시작 시각(HH:MM)."""
    surge_of = {r["날짜"]: r for r in surges}
    rows = []
    for d in days:
        surge = surge_of.get(d["날짜"]) or {}
        onset = surge.get("급증_시작") or ""
        if onset:
            hour, minute, source = int(onset[:2]), int(onset[3:5]), ONSET
            hour += 24 if hour < 12 else 0
        elif str(surge.get("마지막공연시간대", "")).strip():
            hour, minute, source = int(float(surge["마지막공연시간대"])), None, "마지막 공연 시간대"
        else:
            continue
        window = [h for h in HOURS if h >= hour]
        after9 = _excess(counts, base, STATION9, "승차", d["날짜"], d["요일"], window)
        after5 = _excess(counts, base, STATION5, "승차", d["날짜"], d["요일"], window)
        if not window or not after9 or not after5:
            continue
        total9, total5 = sum(after9.values()), sum(after5.values())
        total, people = total9 + total5, float(d["최대관람객수"])
        both = lambda h: after9.get(h, 0.0) + after5.get(h, 0.0)  # noqa: E731
        timed = minute is not None and total > 0
        arrival = ""
        if d["날짜"] in starts:  # 지하철로 온 관객: 시작 전 3시간의 9호선 하차 초과
            begin = int(starts[d["날짜"]][:2])
            before = _excess(counts, base, STATION9, "하차", d["날짜"], d["요일"], range(begin - ARRIVAL_HOURS, begin + 1))
            arrival = round(sum(before.values()) / people, 3) if before and people else ""
        rows.append({
            "날짜": d["날짜"], "요일": d["요일"], "공연": d["공연"], "구분": d["구분"], "관객층": d["관객층"], "최대관람객수": int(people),
            "기준_시각": onset or f"{hour}시대", "기준_출처": source, "9호선_공연뒤_승차": round(total9), "5호선_공연뒤_승차": round(total5),
            "역_이용_비율": round(total / people, 3) if people else "", "9호선_몫": round(total9 / total, 3) if total > 0 else "",
            "첫_시간대까지_분": 60 - minute if timed else "", "첫_시간대_비율": round(both(hour) / total, 3) if timed else "",
            "둘째_시간대까지_비율": round((both(hour) + both(hour + 1)) / total, 3) if timed else "", "9호선_공연전_하차_비율": arrival,
        })
    return rows


def fit(points: list[tuple[float, float]]) -> dict | None:
    """y = a + b·x 최소제곱. 기울기 b가 '관람객 한 명이 늘 때 늘어나는 승차 인원'."""
    if len(points) < 3:
        return None
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    mx, my = statistics.mean(xs), statistics.mean(ys)
    sxx = sum((x - mx) ** 2 for x in xs)
    if sxx == 0:
        return None
    slope = sum((x - mx) * (y - my) for x, y in points) / sxx
    intercept = my - slope * mx
    residual = sum((y - intercept - slope * x) ** 2 for x, y in points)
    total = sum((y - my) ** 2 for y in ys)
    origin = sum(x * y for x, y in points) / sum(x * x for x in xs)
    return {"일수": len(points), "기울기": round(slope, 3), "절편": round(intercept), "설명력_R2": round(1 - residual / total, 2) if total else None,
            "원점_지나는_기울기": round(origin, 3)}


def _spread(values: list[float]) -> dict | None:
    if not values:
        return None
    return {"일수": len(values), "중앙값": round(statistics.median(values), 3), "최소": min(values), "최대": max(values)}


def _num(rows: list[dict], field: str) -> list[float]:
    return [float(r[field]) for r in rows if str(r[field]).strip()]


def timing_curve(rows: list[dict]) -> list[dict]:
    """(급증 시작 뒤 분, 그때까지 탄 비율) 점들을 구간별로 모은 것."""
    points = []
    for r in rows:
        if str(r["첫_시간대까지_분"]).strip():
            points.append((float(r["첫_시간대까지_분"]), float(r["첫_시간대_비율"])))
            points.append((float(r["첫_시간대까지_분"]) + 60, float(r["둘째_시간대까지_비율"])))
    out = []
    for lo, hi in BINS:
        inside = [y for x, y in points if lo < x <= hi]
        if inside:
            out.append({"급증_시작_뒤_분": f"{lo}~{hi}", "점_수": len(inside), "탄_비율_중앙값": round(statistics.median(inside), 2),
                        "최소": round(min(inside), 2), "최대": round(max(inside), 2)})
    return out


def summarize(rows: list[dict]) -> dict:
    """출차 급증 시작을 찾은 날만 씁니다(못 찾은 날은 공연 뒤 승차가 어느 시간대부터인지 불확실해 비율이 작게 잡힘)."""
    rows = [r for r in rows if r["기준_출처"] == ONSET]
    solo = [r for r in rows if r["구분"] == "단독"]
    pairs = lambda source, field: [(float(r["최대관람객수"]), float(r[field])) for r in source]  # noqa: E731
    total = lambda r: float(r["9호선_공연뒤_승차"]) + float(r["5호선_공연뒤_승차"])  # noqa: E731
    return {
        "공연일": len(rows), "단독_공연일": len(solo),
        "관람객수→공연뒤_승차(단독)": fit([(float(r["최대관람객수"]), total(r)) for r in solo]),
        "관람객수→공연뒤_승차(전체)": fit([(float(r["최대관람객수"]), total(r)) for r in rows]),
        "관람객수→9호선_승차(단독)": fit(pairs(solo, "9호선_공연뒤_승차")),
        "역_이용_비율(단독)": {g: _spread(_num([r for r in solo if r["관객층"] == g], "역_이용_비율")) for g in (ms.OLDER, ms.OTHER)},
        "역_이용_비율_요일별(단독, 그 밖)": {w: _spread(_num([r for r in solo if r["요일"] == w and r["관객층"] == ms.OTHER], "역_이용_비율")) for w in "금토일"},
        "역_이용_비율(여러 공연)": _spread(_num([r for r in rows if r["구분"] == "여러 공연"], "역_이용_비율")),
        "9호선_몫(단독)": _spread(_num(solo, "9호선_몫")),
        "9호선_공연전_하차_비율(단독)": _spread(_num(solo, "9호선_공연전_하차_비율")),
        "타는_시각(KSPO DOME 공연일)": timing_curve([r for r in rows if r["구분"] in ("단독", "여러 공연")]),
        "타는_시각(단독)": timing_curve(solo),
        "주의": "기준 시각은 주차장 출차 급증 시작이라 실제 공연 종료보다 몇 분 늦습니다. 최대 관람객 수는 어림값이 많습니다.",
    }


def _pct(s: dict | None) -> str:
    return "자료 없음" if not s else f"{100 * s['중앙값']:.0f}% ({100 * s['최소']:.0f}%\\~{100 * s['최대']:.0f}%, {s['일수']}일)"


def render(rows: list[dict], summary: dict) -> str:
    solo_fit, all_fit, nine = (summary[k] for k in ("관람객수→공연뒤_승차(단독)", "관람객수→공연뒤_승차(전체)", "관람객수→9호선_승차(단독)"))
    line = lambda f: "자료 부족" if not f else f"승차 = {f['절편']:,} + {f['기울기']:.2f} × 관람객 수 (R² {f['설명력_R2']}, {f['일수']}일). 원점을 지나게 하면 {f['원점_지나는_기울기']:.2f}"  # noqa: E731
    out = ["# 공연 뒤 올림픽공원역 승차 (2025년 대형 공연일)", "",
           "`python3 validation/subway_after_show.py`가 만드는 문서입니다. 손으로 고치지 말고 다시 만드세요.", "",
           "- **공연 뒤 승차** = 주차장 출차 급증이 시작된 시간대부터 자정 넘어 1시까지, 올림픽공원역(5·9호선) 승차에서 평소(비공연일) 승차를 뺀 합.",
           "- **단독** = 그날 올림픽공원 공연이 KSPO DOME 공연 하나뿐인 날. 관객층은 가수 이름으로 나눈 가정입니다.",
           "- 출차 급증 시작을 찾은 날만 씁니다(못 찾은 날은 공연 뒤 승차가 어느 시간대부터인지 불확실).",
           "- 값은 중앙값 (최소\\~최대, 날 수)입니다.", "",
           "## 관람객 수와 공연 뒤 승차의 관계", "",
           f"- 단독 공연일, 5·9호선 합: {line(solo_fit)}", f"- 단독 공연일, 9호선만: {line(nine)}", f"- 대형 공연일 전체(다른 공연장 행사 포함): {line(all_fit)}", "",
           "| | 중장년 | 그 밖 |", "|---|---|---|",
           f"| 역 이용 비율 (단독) | {_pct(summary['역_이용_비율(단독)'][ms.OLDER])} | {_pct(summary['역_이용_비율(단독)'][ms.OTHER])} |", "",
           "| 요일 (단독, 그 밖) | 금 | 토 | 일 |", "|---|---|---|---|",
           "| 역 이용 비율 | " + " | ".join(_pct(summary["역_이용_비율_요일별(단독, 그 밖)"][w]) for w in "금토일") + " |", "",
           f"- 5·9호선 가운데 9호선의 몫: {_pct(summary['9호선_몫(단독)'])}",
           f"- 공연 시작 전 3시간의 9호선 하차 초과 ÷ 관람객 수: {_pct(summary['9호선_공연전_하차_비율(단독)'])}",
           f"- 다른 공연장 행사가 겹친 날의 역 이용 비율(참고): {_pct(summary['역_이용_비율(여러 공연)'])}", "",
           "## 공연이 끝나고 얼마 만에 타는가", "",
           "출차 급증이 h시 m분에 시작된 날, h시대에 탄 비율은 '급증 시작 뒤 (60−m)분 안에 탄 비율'입니다. 공연마다 m이 달라서 날들을 모으면 곡선이 됩니다.", "",
           "| 출차 급증 시작 뒤 | 그때까지 탄 비율 (중앙값) | 범위 | 점 수 |", "|---|---|---|---|"]
    for b in summary["타는_시각(KSPO DOME 공연일)"]:
        span = b["급증_시작_뒤_분"].replace("~", "\\~")
        out.append(f"| {span}분 | {100 * b['탄_비율_중앙값']:.0f}% | {100 * b['최소']:.0f}%\\~{100 * b['최대']:.0f}% | {b['점_수']} |")
    out += ["", "- 출차 급증은 실제 공연 종료보다 몇 분 늦게 시작됩니다(차까지 걸어가 출구에 닿는 시간). 종료 기준으로는 위 시각에 그만큼을 더해 읽습니다.",
            "- 역 개찰구를 지난 시각입니다. 문에서 역까지는 걸어서 8\\~11분입니다.", "",
            "## 단독 공연일 목록", "", "| 날짜 | 요일 | 공연 | 관객층 | 관람객 | 급증 시작 | 9호선 | 5호선 | 역 이용 비율 |", "|---|---|---|---|---|---|---|---|---|"]
    for r in rows:
        if r["구분"] == "단독" and r["기준_출처"] == ONSET:
            out.append(f"| {r['날짜']} | {r['요일']} | {r['공연'][:26]} | {r['관객층']} | {r['최대관람객수']:,} | {r['기준_시각']} | {r['9호선_공연뒤_승차']:,} | {r['5호선_공연뒤_승차']:,} | {100 * float(r['역_이용_비율']):.0f}% |")
    out += ["", "## 읽을 때 주의", "",
            "- 최대 관람객 수는 어림값이 많아, 역 이용 비율이 100%에 가깝거나 넘는 날은 관람객 수가 작게 잡혔을 수 있습니다.",
            "- 토·일은 비교할 비공연일이 없어 평일 비공연일을 평소 값으로 썼습니다. 주말 저녁의 공원 방문객이 조금 섞입니다.",
            "- 올림픽공원역만 셌습니다. 한성백제역·몽촌토성역으로 간 관객은 빠져 있습니다.",
            "- 하루 두 회차인 날은 마지막 회차 뒤만 셉니다."]
    return "\n".join(out) + "\n"


def main() -> None:
    ap = argparse.ArgumentParser(description="공연 뒤 올림픽공원역 승차")
    ap.add_argument("--dry-run", action="store_true", help="파일을 쓰지 않고 화면에만 출력")
    args = ap.parse_args()
    keywords = {r["키워드"]: r["관객층"] for r in _read(ms.GROUPS)}
    surges, sessions = _read(ms.SURGES), _read(ms.SESSIONS)
    days = ms.day_rows(_read(ms.SUBWAY), surges, sessions, keywords)
    classes = _read(CLASSES)
    hours_of = {c["날짜"]: c.get("마지막공연시간대", "") for c in classes}
    known = {s["날짜"] for s in surges}
    for s in surges:  # 급증을 못 찾은 날에 쓸 마지막 공연 시간대를 채워 둠
        if not str(s.get("마지막공연시간대", "")).strip():
            s["마지막공연시간대"] = hours_of.get(s["날짜"], "")
    surges += [{"날짜": c["날짜"], "급증_시작": "", "마지막공연시간대": c.get("마지막공연시간대", "")} for c in classes if c["날짜"] not in known]
    starts: dict[str, str] = {}
    for s in sessions:
        starts[s["날짜"]] = max(starts.get(s["날짜"], "00:00"), s["마지막_시작"])
    counts = hourly(_read(LINE9), _read(LINE5))
    rows = day_rows(days, counts, baselines(counts, classes), surges, starts)
    summary = summarize(rows)
    text = render(rows, summary)
    if args.dry_run:
        sys.stdout.write(text)
        return
    OUT.mkdir(parents=True, exist_ok=True)
    with (OUT / "after_show_days.csv").open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=DAY_FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    (OUT / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    DOC.write_text(text, encoding="utf-8")
    print(f"저장: {DOC.relative_to(ROOT)}, {OUT.relative_to(ROOT)}/after_show_days.csv")


if __name__ == "__main__":
    main()
