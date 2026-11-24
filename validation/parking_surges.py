"""2025년 대형 공연일 저녁의 출차 급증(공연 후 퇴장)을 찾아 공연일별 표로 정리합니다.

입력
- 분 단위 출차 집계: 출차_분단위_출차문별_2025_01-11.csv (월별 입출차 원본 12개를 날짜 기준으로 합쳐 2025년 고유 행만 집계)
- 공연일 분류: data/raw/data_inputs_v2/subway/day_classification_2025.csv (이승원, 대형 공연일 = 최대 관람객 8,000명 이상·마지막 공연 19시 이후)

방법 (공연일마다)
- 19:00~익일 02:00 출차를 5분 단위로 묶음
- 바탕 출차량 b: 19:00~23:00 5분 출차의 하위 20% 값(공연 중 한산할 때)
- 급증 찾기: 19:30 이후 30분 출차 합이 가장 큰 구간을 찾고, 앞뒤로 5분 출차가 2.5b(최소 8대) 아래가 될 때까지 넓힘
  (낮 방문객이 저녁에 빠지는 흐름이나 다른 공연장의 작은 흐름을 잘못 잡지 않으려고 '가장 큰 급증' 하나만 봄)
- 초과 출차 = 급증 구간 출차 − b × 칸 수
- 시작 후 초과 출차의 50%·90%가 나간 시각(분), 10분 최대 출차, 차량 비율(초과 출차 × 차량당 인원 ÷ 최대 관람객 수)

교차 확인: 정의석 '02_공연일별_출차시각.csv'(76일)와 겹치는 73일에서 급증 시작 시각이 72일 10분 이내로 같음(중앙값 차이 0분).
주의: 같은 날 올림픽공원의 다른 공연장 행사도 섞일 수 있고, 최대 관람객 수는 어림값이 많습니다.
실행: python3 validation/parking_surges.py <분 단위 집계 CSV> [--ppc 2.5]
"""
import argparse
import json
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
DAYS = ROOT / "data" / "raw" / "data_inputs_v2" / "subway" / "day_classification_2025.csv"
COVERAGE = ROOT / "data" / "processed" / "parking" / "monthly_entry_coverage_2025.csv"


def surges(exits_csv: Path, ppc: float, coverage_csv: Path = COVERAGE) -> pd.DataFrame:
    e = pd.read_csv(exits_csv, parse_dates=["분"])
    per_min = e.groupby("분")["출차"].sum()
    days = pd.read_csv(DAYS, encoding="utf-8-sig")
    covered = set()
    periods = pd.read_csv(coverage_csv)[["시작일", "종료일"]]
    for start, end in periods.itertuples(index=False, name=None):
        covered.update(pd.date_range(start, end, freq="D"))
    big = days[days["구분"] == "대형 공연일"]
    rows = []
    for _, d in big.iterrows():
        day = pd.Timestamp(d["날짜"])
        last = day + pd.Timedelta(hours=26)
        window = per_min.loc[day + pd.Timedelta(hours=19):last - pd.Timedelta(minutes=1)]
        if day not in covered or day + pd.Timedelta(days=1) not in covered:
            note = "부분 기록·판정 보류" if window.sum() else "출차 자료 미확인·판정 보류"
            rows.append({"날짜": d["날짜"], "요일": d["요일"], "비고": note})
            continue
        s = window.resample("5min").sum()
        s = s.reindex(pd.date_range(day + pd.Timedelta(hours=19), day + pd.Timedelta(hours=26), freq="5min", inclusive="left"), fill_value=0)
        if s.sum() == 0:
            rows.append({"날짜": d["날짜"], "요일": d["요일"], "비고": "출차 자료 없음"})
            continue
        b = float(s[: day + pd.Timedelta(hours=23)].quantile(0.2))
        # 가장 큰 급증: 19:30 이후 30분 합이 가장 큰 곳을 찾고, 앞뒤로 바탕 수준까지 넓힘
        roll30 = s.rolling(6).sum()
        roll30 = roll30[roll30.index >= day + pd.Timedelta(hours=20)]  # 6칸 합의 끝이 20:00 이후 = 19:30 이후 구간
        if roll30.empty or roll30.max() < max(6 * b * 3, 120):
            rows.append({"날짜": d["날짜"], "요일": d["요일"], "비고": "급증 없음"})
            continue
        peak_i = s.index.get_loc(roll30.idxmax())
        hi = max(2.5 * b, 8.0)
        start_i = peak_i - 5
        while start_i > 0 and s.iloc[start_i - 1] > hi:
            start_i -= 1
        end_i = peak_i
        while end_i < len(s) - 1 and s.iloc[end_i + 1] > hi:
            end_i += 1
        end_i += 1
        if start_i == 0:
            # 19:00 창 시작부터 이미 늘어나 있음 → 급증이 언제 시작됐는지 알 수 없음 (정의석 표의 '급증 시작 미확인'과 같은 판정)
            rows.append({"날짜": d["날짜"], "요일": d["요일"], "비고": "급증 시작 미확인"})
            continue
        if end_i == len(s):
            rows.append({"날짜": d["날짜"], "요일": d["요일"], "비고": "급증 끝 미확인"})
            continue
        win = s.iloc[start_i:end_i]
        excess = (win - b).clip(lower=0)
        cum = excess.cumsum() / excess.sum()
        t0 = s.index[start_i]
        def at(level):
            return round(float(((cum[cum >= level].index[0] - t0).total_seconds() / 60) + 5), 0)
        peak10 = int(s.iloc[start_i:end_i].rolling(2).sum().max())
        rows.append({
            "날짜": d["날짜"], "요일": d["요일"], "최대관람객수": int(d["최대관람객수"]),
            "마지막공연시간대": int(d["마지막공연시간대"]), "공연명": str(d["공연명"])[:40],
            "급증_시작": t0.strftime("%H:%M"), "급증_끝": s.index[end_i].strftime("%H:%M"),
            "50%_분": at(0.5), "90%_분": at(0.9), "10분_최대_출차": peak10,
            "바탕_5분": round(b, 1), "초과_출차_대": int(round(excess.sum())),
            "차량비율": round(excess.sum() * ppc / d["최대관람객수"], 3), "비고": "",
        })
    columns = ["날짜", "요일", "최대관람객수", "마지막공연시간대", "공연명", "급증_시작", "급증_끝",
               "50%_분", "90%_분", "10분_최대_출차", "바탕_5분", "초과_출차_대", "차량비율", "비고"]
    return pd.DataFrame(rows, columns=columns)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("exits_csv")
    ap.add_argument("--ppc", type=float, default=2.5, help="차량당 인원(가정)")
    ap.add_argument("--coverage", type=Path, default=COVERAGE, help="이 출차 원본에서 입차 기준일이 확인된 구간 CSV (시작일,종료일)")
    ap.add_argument("--out", default="results/validation/parking")
    a = ap.parse_args()
    df = surges(Path(a.exits_csv), a.ppc, a.coverage)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    df.to_csv(out / "show_day_surges.csv", index=False, encoding="utf-8-sig")
    ok = df[df["비고"] == ""]
    summary = {
        "대형_공연일": len(df), "급증_찾음": len(ok),
        "중앙값": {k: None if ok.empty else float(ok[k].median()) for k in ["50%_분", "90%_분", "10분_최대_출차", "초과_출차_대", "차량비율"]},
        "요일별_차량비율_중앙값": ok.groupby("요일")["차량비율"].median().round(3).to_dict(),
        "10분_최대_출차_상위10%": None if ok.empty else float(ok["10분_최대_출차"].quantile(0.9)),
        "차량당_인원(가정)": a.ppc,
    }
    (out / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
