"""2025년 대형 공연일의 차량·지하철 이용 비율을 관객층과 요일로 나눠 봅니다.

  python3 validation/mode_share.py            → data/processed/kopis/mode_share_days.csv·mode_share_summary.json, docs/교통수단_비율_관객층별.md
  python3 validation/mode_share.py --dry-run  → 파일을 쓰지 않고 화면에만 출력

자료
- 차량 비율: validation/parking_surges.py의 show_day_surges.csv (공연 후 초과 출차 × 차량당 2.5명 ÷ 최대 관람객 수)
- 지하철 비율: data/raw/data_inputs_v2/subway/table3_by_event_day.csv (올림픽공원역 5·9호선의 하루 승차 초과분 ÷ 최대 관람객 수)
- KSPO DOME 공연 여부: data/raw/kopis_v1/kspo_dome_sessions.csv
- 관객층: data/raw/kopis_v1/audience_groups.csv (가수 이름 키워드 → 관객층). 관객 연령 자료가 없어 가수 이름으로 나눈 가정입니다.

나누는 법
- 단독: 그날 올림픽공원의 공연이 KSPO DOME 공연 하나뿐인 날. 관객층별 비교는 이 날들로만 합니다.
- 여러 공연: 다른 공연장 행사가 같은 날 있어 관객 수와 출차·승차가 섞인 날. 참고로만 봅니다.
- 지하철 비율은 기준이 '같은 요일 비공연일'인 날(평일)만 씁니다. 주말은 비교할 비공연일이 없어 값이 1을 넘기도 합니다.
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SUBWAY = ROOT / "data/raw/data_inputs_v2/subway/table3_by_event_day.csv"
SURGES = ROOT / "data/processed/parking/show_day_surges.csv"
SESSIONS = ROOT / "data/raw/kopis_v1/kspo_dome_sessions.csv"
GROUPS = ROOT / "data/raw/kopis_v1/audience_groups.csv"
OUT = ROOT / "data/processed/kopis"
DOC = ROOT / "docs/교통수단_비율_관객층별.md"
OLDER, OTHER = "중장년", "그 밖"
WEEKDAY_BASE = "같은 요일 비공연일"
DAY_FIELDS = ["날짜", "요일", "공연", "공연_수", "구분", "관객층", "최대관람객수", "차량비율", "초과_출차_대", "급증_뒤_90%_분", "지하철비율", "지하철_기준"]


def _read(path: Path) -> list[dict]:
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def _same_show(a: str, b: str) -> bool:
    """두 표의 공연 이름이 같은 공연인지: 글자·숫자만 남겼을 때 네 글자 이상 겹치면 같다고 봄."""
    a, b = (re.sub(r"[^0-9a-z가-힣]", "", s.lower()) for s in (a, b))
    return any(a[i:i + 4] in b for i in range(max(1, len(a) - 3)))


def show_count(names: str) -> int:
    """'A / B / C' → 3. 제목 안 괄호 속의 빗금(［ja / daumm］)은 세지 않습니다."""
    plain = re.sub(r"[\[［〈<(（][^\]］〉>)）]*[\]］〉>)）]", "", names)
    return len([part for part in plain.split(" / ") if part.strip()])


def audience(names: str, keywords: dict[str, str]) -> str:
    """그날 공연 이름들에 중장년 가수 키워드가 하나라도 있으면 중장년."""
    return OLDER if any(key in names for key, group in keywords.items() if group == OLDER) else OTHER


def day_rows(subway: list[dict], surges: list[dict], sessions: list[dict], keywords: dict[str, str]) -> list[dict]:
    surge_of = {r["날짜"]: r for r in surges}
    dome = {}
    for s in sessions:
        dome.setdefault(s["날짜"], []).append(s["공연명"])
    rows = []
    for d in subway:
        names, people = d["공연명(올림픽공원 전체)"], float(d["최대관람객수"])
        count = show_count(names)
        at_dome = any(_same_show(name, names) for name in dome.get(d["날짜"], []))
        surge = surge_of.get(d["날짜"], {})
        station = float(d["하루승차_초과_올림픽공원(5호선)"]) + float(d["하루승차_초과_올림픽공원(9호선)"])
        rows.append({
            "날짜": d["날짜"], "요일": d["요일"], "공연": names, "공연_수": count,
            "구분": "단독" if count == 1 and at_dome else "여러 공연" if at_dome else "KSPO DOME 아님",
            "관객층": audience(names, keywords), "최대관람객수": int(people),
            "차량비율": surge.get("차량비율", ""), "초과_출차_대": surge.get("초과_출차_대", ""), "급증_뒤_90%_분": surge.get("90%_분", ""),
            "지하철비율": round(station / people, 3) if people else "", "지하철_기준": d["기준"],
        })
    return rows


def _spread(values: list[float]) -> dict | None:
    if not values:
        return None
    return {"일수": len(values), "중앙값": round(statistics.median(values), 3), "최소": min(values), "최대": max(values)}


def _values(rows: list[dict], field: str) -> list[float]:
    return [float(r[field]) for r in rows if str(r[field]).strip()]


def summarize(rows: list[dict]) -> dict:
    solo = [r for r in rows if r["구분"] == "단독"]
    mixed = [r for r in rows if r["구분"] == "여러 공연"]
    weekday = [r for r in rows if r["지하철_기준"] == WEEKDAY_BASE]
    by = lambda group, field, source: _spread(_values([r for r in source if r["관객층"] == group], field))  # noqa: E731
    artists = lambda group: sorted({r["공연"][:24] for r in solo if r["관객층"] == group and str(r["차량비율"]).strip()})  # noqa: E731
    return {
        "단독_차량비율": {g: by(g, "차량비율", solo) for g in (OLDER, OTHER)},
        "단독_차량비율_공연": {g: artists(g) for g in (OLDER, OTHER)},
        "단독_초과_출차_대": {g: by(g, "초과_출차_대", solo) for g in (OLDER, OTHER)},
        "단독_급증_뒤_90%_분": {g: by(g, "급증_뒤_90%_분", solo) for g in (OLDER, OTHER)},
        "여러_공연_차량비율(참고)": {"중장년 공연 포함": by(OLDER, "차량비율", mixed), "그 밖만": by(OTHER, "차량비율", mixed)},
        "평일_단독_지하철비율": {g: by(g, "지하철비율", [r for r in weekday if r["구분"] == "단독"]) for g in (OLDER, OTHER)},
        "요일별_단독_차량비율(그 밖)": {day: _spread(_values([r for r in solo if r["요일"] == day and r["관객층"] == OTHER], "차량비율")) for day in "금토일"},
        "주의": "관객층은 가수 이름으로 나눈 가정이고, 중장년 단독 공연일은 가수 두세 명의 며칠뿐입니다. 차량당 2.5명도 가정입니다.",
    }


def _cell(s: dict | None, percent: bool = True) -> str:
    if not s:
        return "자료 없음"
    show = (lambda v: f"{100 * v:.0f}%") if percent else (lambda v: f"{v:,.0f}")
    return f"{show(s['중앙값'])} ({show(s['최소'])}\\~{show(s['최대'])}, {s['일수']}일)"


def render(rows: list[dict], summary: dict) -> str:
    solo = [r for r in rows if r["구분"] == "단독" and str(r["차량비율"]).strip()]
    lines = ["# 관객층·요일별 교통수단 비율 (2025년 대형 공연일)", "",
             "`python3 validation/mode_share.py`가 만드는 문서입니다. 손으로 고치지 말고 다시 만드세요.", "",
             "- **차량 비율** = 공연 후 초과 출차 × 차량당 2.5명 ÷ 최대 관람객 수. **지하철 비율** = 올림픽공원역(5·9호선) 하루 승차 초과분 ÷ 최대 관람객 수.",
             "- **단독** = 그날 올림픽공원 공연이 KSPO DOME 공연 하나뿐인 날. 다른 공연장 행사가 겹친 날은 관객이 섞여 참고로만 봅니다.",
             "- **관객층은 가수 이름으로 나눈 가정**입니다(`data/raw/kopis_v1/audience_groups.csv`). 관객 연령 자료는 없습니다.",
             "- 표의 값은 중앙값 (최소\\~최대, 날 수)입니다.", "",
             "## 관객층별 (단독 공연일)", "",
             "| | 중장년 | 그 밖 |", "|---|---|---|",
             f"| 차량 비율 | {_cell(summary['단독_차량비율'][OLDER])} | {_cell(summary['단독_차량비율'][OTHER])} |",
             f"| 초과 출차(대) | {_cell(summary['단독_초과_출차_대'][OLDER], False)} | {_cell(summary['단독_초과_출차_대'][OTHER], False)} |",
             f"| 출차 급증 시작 뒤 90%가 나간 시각(분) | {_cell(summary['단독_급증_뒤_90%_분'][OLDER], False)} | {_cell(summary['단독_급증_뒤_90%_분'][OTHER], False)} |",
             f"| 지하철 비율 (평일만, 하루 합계 기준) | {_cell(summary['평일_단독_지하철비율'][OLDER])} | {_cell(summary['평일_단독_지하철비율'][OTHER])} |", "",
             "지하철 비율은 공연 뒤 시간대만 골라 다시 잰 값이 더 정확합니다: [지하철_공연후_승차.md](지하철_공연후_승차.md).", "",
             f"- 중장년으로 본 공연: {', '.join(summary['단독_차량비율_공연'][OLDER]) or '없음'}",
             f"- 다른 공연장 행사가 겹친 날의 차량 비율(참고): 중장년 공연이 있는 날 {_cell(summary['여러_공연_차량비율(참고)']['중장년 공연 포함'])}, 없는 날 {_cell(summary['여러_공연_차량비율(참고)']['그 밖만'])}", "",
             "## 요일별 차량 비율 (단독 공연일, 그 밖)", "", "| 금 | 토 | 일 |", "|---|---|---|",
             "| " + " | ".join(_cell(summary["요일별_단독_차량비율(그 밖)"][day]) for day in "금토일") + " |", "",
             "## 단독 공연일 목록", "", "| 날짜 | 요일 | 공연 | 관객층 | 관람객 | 차량 비율 | 지하철 비율 |", "|---|---|---|---|---|---|---|"]
    for r in solo:
        subway = f"{100 * float(r['지하철비율']):.0f}%" if r["지하철_기준"] == WEEKDAY_BASE else "(주말)"
        lines.append(f"| {r['날짜']} | {r['요일']} | {r['공연'][:30]} | {r['관객층']} | {r['최대관람객수']:,} | {100 * float(r['차량비율']):.0f}% | {subway} |")
    lines += ["", "## 읽을 때 주의", "",
              "- 중장년 단독 공연일은 가수 두세 명의 며칠뿐이라, 차이가 뚜렷해 보여도 그 가수들만의 특성일 수 있습니다.",
              "- 차량당 2.5명은 가정입니다. 관객층에 따라 한 차에 타는 인원이 다르면 비율도 달라집니다.",
              "- 최대 관람객 수는 어림값이 많고, 지하철 승차 초과분에는 공연과 무관한 공원 방문객이 섞입니다.",
              "- 지하철 비율이 낮다고 그만큼 차량이 많다는 뜻은 아닙니다. 버스·택시·단체버스·도보가 나머지입니다."]
    return "\n".join(lines) + "\n"


def main() -> None:
    ap = argparse.ArgumentParser(description="관객층·요일별 교통수단 비율")
    ap.add_argument("--dry-run", action="store_true", help="파일을 쓰지 않고 화면에만 출력")
    args = ap.parse_args()
    keywords = {r["키워드"]: r["관객층"] for r in _read(GROUPS)}
    rows = day_rows(_read(SUBWAY), _read(SURGES), _read(SESSIONS), keywords)
    summary = summarize(rows)
    text = render(rows, summary)
    if args.dry_run:
        sys.stdout.write(text)
        return
    OUT.mkdir(parents=True, exist_ok=True)
    with (OUT / "mode_share_days.csv").open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=DAY_FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    (OUT / "mode_share_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    DOC.write_text(text, encoding="utf-8")
    print(f"저장: {DOC.relative_to(ROOT)}, {OUT.relative_to(ROOT)}/mode_share_days.csv")
    print(json.dumps({k: summary[k] for k in ("단독_차량비율", "평일_단독_지하철비율", "여러_공연_차량비율(참고)")}, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
