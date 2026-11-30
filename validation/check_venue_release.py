"""Reproduce the indoor release and time-step comparisons on archived concert layouts."""
import csv
from pathlib import Path
from statistics import mean

from validation import compare_population as cp, unseen_artist, venue_plan
from validation.departure_profiles import SCORE_MIN, WALK_MIN

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data/processed/real"
OUTPUT = ROOT / "data/processed/venue/안내방송"
PLANS = {"로이킴": {"Z2-": 1, "Z3-": 1.5}, "조용필": {"Z2-": 0.5, "Z3-": 3.5}}


def write(name, rows):
    OUTPUT.mkdir(parents=True, exist_ok=True)
    with (OUTPUT / name).open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def main():
    params = cp.egress.load_params(DATA / "params.json")
    net = cp.egress.load_network(DATA)
    sessions = unseen_artist.load_sessions(ROOT / "data/processed/population/confirmed_sessions.csv")
    precision, release, observed = [], [], []
    for key, artist in [("R1120", "로이킴"), ("J1120", "로이킴"), ("R1127", "조용필"), ("J1127", "조용필")]:
        sc = params["scenarios"][key]
        delays = PLANS[artist]
        def run(network, settings, conditions):
            result = cp.egress.simulate(network, settings, conditions)
            if abs(sum(result.door_counts.values()) - sc["관객_수"]) > 1e-5:
                raise ValueError("문 통과 인원과 입력 관객 수가 다릅니다.")
            return result

        baseline = {}
        for dt in (5, 1, 0.5):
            config = {**params, "dt_s": dt}
            res = run(net, config, {**sc, "premove_profile": "uniform", "구역_출발_지연_분": {}})
            metrics = venue_plan.metrics(res)
            precision.append({"가수": artist, "시나리오": key, "계산간격_초": dt, **metrics})
            if dt == 1:
                baseline["uniform"] = metrics
            if key.startswith("R") and dt in (1, 5):
                # Same 5-minute walk and unstaggered uniform seat departures at both resolutions.
                curve = cp.park_curve(res, dt, WALK_MIN)
                for session in (s for s in sessions if s["artist"] == artist):
                    points = [(m, f) for m, f in session["curve"] if 0 <= m <= SCORE_MIN]
                    observed.append({"회차": session["show"], "계산간격_초": dt,
                        "공원90%_절대오차_분": round(abs(cp.time_to(curve, .9) - cp.time_to(session["curve"], .9)), 3),
                        "공원5분_누적MAE_pctp": round(100 * mean(abs(cp.model_frac_at(curve, m) - f) for m, f in points), 3)})

        config = {**params, "dt_s": 1}
        baseline["centered"] = venue_plan.metrics(run(net, config, {**sc, "premove_profile": "centered", "구역_출발_지연_분": {}}))
        for mode in ("개별지연", "안내방송"):
            comparison = venue_plan.compare(run, net, config, {**sc, "시차_방식": mode}, delays, baseline)
            for row in comparison["조건별"]:
                record = {"가수": artist, "시나리오": key, "시차_방식": mode, "계산간격_초": 1,
                          "2층시차_분": delays["Z2-"], "3층시차_분": delays["Z3-"],
                          "출발분포": row["출발분포"], "준수율": row["준수율"]}
                for column in ("기본", "시차", "차이"):
                    record.update({column + "_" + k: v for k, v in row[column].items()})
                release.append(record)
        print(key, "완료", flush=True)
    write("계산간격_비교.csv", precision)
    write("안내방식_비교.csv", release)
    write("공원인구_간접검증.csv", observed)


if __name__ == "__main__":
    main()
