"""로이킴 두 회차의 출발 분포 비교. python3 validation/departure_profiles.py"""
import json
from datetime import datetime, timedelta
from pathlib import Path
from statistics import mean

if __package__:
    from . import compare_population as cp
else:
    import compare_population as cp


ROOT = Path(__file__).resolve().parents[1]
PROFILES = ("uniform", "centered")
SHOWS = {"1121_로이킴": 3, "1122_로이킴": 10}
WALK_MIN = 5
SCORE_MIN = 60


def scores(observed, curves, horizon):
    """각 원본 기준시각에서 누적 비율의 절대오차. 증분은 연속된 5분 쌍만 사용."""
    pairs = [(m, f) for m, f, _ in observed if 0 <= m <= horizon]
    rows = []
    for minute, observed_fraction in pairs:
        rows.append([minute, observed_fraction, *(cp.model_frac_at(curves[p], minute) for p in PROFILES)])
    adjacent = [(a, b) for a, b in zip(rows, rows[1:]) if b[0] - a[0] == 5]
    if not adjacent:
        raise ValueError("비교할 연속 5분 관측점이 부족합니다.")
    result = {}
    for column, name in enumerate(PROFILES, start=2):
        result[name] = {
            "mae_pp": 100 * mean(abs(row[column] - row[1]) for row in rows),
            "interval_mae_pp": 100 * mean(abs((b[column] - a[column]) - (b[1] - a[1])) for a, b in adjacent),
        }
    return rows, result


def winner(errors):
    a, b = (errors[p]["mae_pp"] for p in PROFILES)
    if abs(a - b) < 1e-9:
        return "tie"
    return "uniform" if a < b else "centered"


def build_comparison():
    data_dir = ROOT / "data/processed/real"
    shows = json.loads((ROOT / "validation/shows.json").read_text(encoding="utf-8"))
    params = cp.egress.load_params(data_dir / "params.json")
    preset = params["scenarios"]["R1120"]
    curves = {p: cp.model_curve(data_dir, "R1120", WALK_MIN, params, profile=p)[1] for p in PROFILES}
    days = []
    for label, uncertainty in SHOWS.items():
        info = shows[label]
        end = datetime.strptime(info["종료"], cp.TIME_FMT)
        points = cp.read_population(ROOT / "data/raw/population" / (label + ".csv"))
        observed = cp.observed_curve(points, end, 90)
        if observed["drop"] <= 0:
            raise ValueError(f"{label}의 공원 인구 순감소를 정규화할 수 없습니다.")
        rows, errors = scores(observed["curve"], curves, SCORE_MIN)
        _, full = scores(observed["curve"], curves, 90)
        offsets = {}
        for offset in range(-uncertainty, uncertainty + 1):
            shifted = cp.observed_curve(points, end + timedelta(minutes=offset), 90)
            _, shifted_errors = scores(shifted["curve"], curves, SCORE_MIN)
            offsets[str(offset)] = winner(shifted_errors)
        days.append({
            "date": end.date().isoformat(), "end": info["종료"], "uncertainty_min": uncertainty,
            "observed_drop": observed["drop"], "n": len(rows), "errors": errors,
            "full_window_errors": full, "winner": winner(errors), "shift_winners": offsets,
            "points": [[m, *(round(v * 100, 3) for v in vals)] for m, *vals in rows],
        })

    # 두 분포의 모양·범위는 미리 고정한다. 선택은 반대편 회차의 점수에만 의존한다.
    for day, training in zip(days, reversed(days)):
        day["selected_on_other"] = training["winner"]
        day["selection_transferred"] = training["winner"] == day["winner"]
    return {
        "audience": preset["관객_수"], "range_min": preset["premove_min"],
        "walk_min": WALK_MIN, "score_min": SCORE_MIN, "days": days,
        "mean_mae_pp": {p: mean(day["errors"][p]["mae_pp"] for day in days) for p in PROFILES},
    }


def write_web():
    result = build_comparison()
    dest = ROOT / "web/data/departure_profiles.json"
    dest.write_text(json.dumps(result, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return result


if __name__ == "__main__":
    for day in write_web()["days"]:
        print(day["date"], day["winner"], {p: round(day["errors"][p]["mae_pp"], 2) for p in PROFILES})
