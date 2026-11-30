"""조용필 11/29 사전 예측. 앞의 두 회차에서 공원 순감소 50→90%에 걸린 시간을 보정한다."""

import argparse
from datetime import datetime, timedelta
import hashlib
import json
import math
from pathlib import Path
from statistics import median
from zoneinfo import ZoneInfo

if __package__:
    from . import compare_population as cp, parking_forecast as pf
else:
    import compare_population as cp
    import parking_forecast as pf

ROOT = Path(__file__).resolve().parents[1]
PRED = ROOT / "validation/predictions"
SHOW = "1129_조용필"
FILE = PRED / f"{SHOW}.tail.json"
KST = ZoneInfo("Asia/Seoul")


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def uniform(snapshot):
    matches = [
        c
        for c in snapshot["조건"]
        if c["시나리오"] == "R1127" and c["출발_분포"] == "uniform"
    ]
    if len(matches) != 1:
        raise ValueError("회차별 보정 균등 출발 예측을 하나로 특정할 수 없습니다.")
    return matches[0]


def at(origin, minutes):
    value = origin + timedelta(minutes=minutes)
    return (
        value.replace(microsecond=0)
        + timedelta(seconds=int(value.microsecond >= 500000))
    ).isoformat(sep=" ")


def stretch(condition, duration):
    first, last = (condition[f"{k}%_빠진_분"] for k in (50, 90))
    if not 0 < first < last or not math.isfinite(duration) or duration <= 0:
        raise ValueError("50→90% 구간이 양수가 아닙니다.")
    factor = duration / (last - first)
    # 저장된 분 단위 지점은 유지하고, 요약에 들어 있는 소수 분의 두 교차점도 명시한다.
    knots = dict(enumerate(condition["곡선_분별_누적비율"]))
    knots.update({first: 0.5, last: 0.9})
    curve = [
        [m if m <= first else first + (m - first) * factor, f]
        for m, f in sorted(knots.items())
    ]
    if any(p[1] > q[1] for p, q in zip(curve, curve[1:])) or curve[-1][1] != 1:
        raise ValueError("기존 누적 곡선과 저장된 분위 시각이 일치하지 않습니다.")
    return factor, curve


def freeze(workspace, now):
    if __package__:
        from . import compare_cho_weekend as weekend, run_show
    else:
        import compare_cho_weekend as weekend
        import run_show
    labels = ("1127_조용필", "1128_조용필")
    shows = load(ROOT / "validation/shows.json")
    target_start = datetime.fromisoformat(shows[SHOW]["시작"])
    if now >= target_start:
        raise ValueError("29일 공연 시작 이후에는 사전 예측을 고정할 수 없습니다.")
    prior = workspace / "work/cho_1127_eval"
    source27 = prior / "1127_조용필.csv"
    version27 = prior / "조용필.json"
    evidence = load(prior / "manifest.json")
    for path in [source27, version27]:
        content = path.read_bytes()
        expected = next(e["blob"] for e in evidence if e["filename"] == path.name)
        if (
            hashlib.sha1(f"blob {len(content)}\0".encode() + content).hexdigest()
            != expected
        ):
            raise ValueError(f"27일 원본 해시 불일치 {path.name}")
    raw = workspace / "work/cho_weekend"
    points28 = weekend.observations(raw, labels[1])[0]
    history = []
    for label, path, points in [
        (labels[0], version27, cp.read_population(source27)),
        (labels[1], PRED / f"{labels[1]}.json", points28),
    ]:
        start = shows[label]["시작"]
        original = load(path)
        if datetime.fromisoformat(original["고정_시각"]) >= datetime.fromisoformat(
            start
        ):
            raise ValueError("과거 회차 예측의 사전 고정 시각을 확인하세요.")
        origin = pf.scheduled_end(
            ROOT / "data/raw/kopis_v1/kspo_dome_sessions.csv", start, "조용필"
        )
        if origin is None or now <= origin + timedelta(minutes=95):
            raise ValueError(
                "공식 종료 또는 학습 회차의 관측 자료가 확정되지 않았습니다."
            )
        obs, missing = weekend.population_outcome(points, origin)
        if missing or obs is None or None in obs["crossings"].values():
            raise ValueError(f"{label}의 전체 관측 구간 또는 분위 시각이 없습니다.")
        c = uniform(original)
        first, last = (obs["crossings"][k] for k in (50, 90))
        history.append(
            {
                "회차": label,
                "공식예정종료_KST": at(origin, 0),
                "기존예측90_KST": at(origin, c["90%_빠진_분"]),
                "공원관측50_KST": at(origin, first),
                "공원관측90_KST": at(origin, last),
                "기존90이_빨랐던_분": last - c["90%_빠진_분"],
                "관측50에서90_분": last - first,
                "기존50에서90_분": c["90%_빠진_분"] - c["50%_빠진_분"],
                "고정예측_SHA256": digest(path),
            }
        )
    target = PRED / f"{SHOW}.json"
    alternative = PRED / f"{SHOW}.end.json"
    original = weekend.frozen(target, SHOW, target_start)
    end_record = weekend.frozen(alternative, SHOW, target_start)
    official = original["출차_예측"]["예정종료_KST"]
    if datetime.fromisoformat(end_record["공식예정종료_KST"]) != datetime.fromisoformat(
        official
    ):
        raise ValueError("기존 두 예측의 공식 예정 종료가 다릅니다.")
    c = uniform(original)
    duration = median(h["관측50에서90_분"] for h in history)
    factor, curve = stretch(c, duration)
    first = c["50%_빠진_분"]
    result = {
        "회차": SHOW,
        "고정_시각": now.isoformat(sep=" ", timespec="seconds"),
        "공식시작_KST": at(target_start, 0),
        "조건": c["이름"],
        "방법": "50%까지 기존 예측 유지, 이후 경과 시간을 두 회차의 관측 50→90% 소요시간 중앙값에 맞춰 늘림",
        "주평가": "공식 예정 종료 기준 90% 도달 시각 절대오차(분). 19:25 기준은 별도 비교",
        "학습회차": history,
        "학습인구_27_SHA256": digest(source27),
        "학습원본목록_28": load(raw / labels[1] / "sources.json"),
        "기존회차예측_SHA256": digest(target),
        "종료대안_SHA256": digest(alternative),
        "50%_분": first,
        "기존90%_분": c["90%_빠진_분"],
        "후반시간_배수": factor,
        "보정90%_분": first + duration,
        "후반보정_누적곡선_경과분_비율": curve,
        "종료기준별": {},
    }
    for name, text in [
        (weekend.OFFICIAL, official),
        (weekend.ALTERNATE, end_record["보정예측종료_KST"]),
    ]:
        origin = datetime.fromisoformat(text)
        result["종료기준별"][name] = {
            "종료_KST": text,
            "50%_KST": at(origin, first),
            "기존90%_KST": at(origin, c["90%_빠진_분"]),
            "보정90%_KST": at(origin, first + duration),
        }
    run_show.save_prediction(FILE, result, per_show=True)


def compare(record, obs, official):
    if (
        datetime.fromisoformat(record["종료기준별"]["공식 예정 종료"]["종료_KST"])
        != official
    ):
        raise ValueError("공식 관측 기준이 고정 예측과 다릅니다.")
    observed = obs["crossings"][90] if obs is not None else None
    rows = []
    for name, a in record["종료기준별"].items():
        shift = (datetime.fromisoformat(a["종료_KST"]) - official).total_seconds() / 60
        row = {
            "회차": record["회차"],
            "종료기준": name,
            "공통50%예측_KST": a["50%_KST"],
            "기존90%예측_KST": a["기존90%_KST"],
            "후반보정90%예측_KST": a["보정90%_KST"],
            "공원관측90%_KST": None,
            "기존_예측빼기관측_분": None,
            "후반보정_예측빼기관측_분": None,
            "절대오차감소_분": None,
            "더가까운예측": "관측 대기" if obs is None else "90% 도달 미확인",
        }
        if observed is not None:
            before = shift + record["기존90%_분"] - observed
            after = shift + record["보정90%_분"] - observed
            gain = abs(before) - abs(after)
            row.update(
                {
                    "공원관측90%_KST": at(official, observed),
                    "기존_예측빼기관측_분": round(before, 3),
                    "후반보정_예측빼기관측_분": round(after, 3),
                    "절대오차감소_분": round(gain, 3),
                    "더가까운예측": "동률"
                    if abs(gain) < 1e-9
                    else ("후반 보정" if gain > 0 else "기존"),
                }
            )
        rows.append(row)
    return rows


def report(out, record, obs, official, write_csv):
    rows = compare(record, obs, official)
    historical = [
        {k: round(v, 4) if isinstance(v, float) else v for k, v in r.items()}
        for r in record["학습회차"]
    ]
    write_csv(out / "27_28_후반퇴장_공식기준.csv", historical)
    write_csv(out / "29일_후반보정_실측대조.csv", rows)
    lines = [
        "## 29일 후반 퇴장 속도 보정",
        "",
        "27·28일 모두 공식 예정 종료를 기준으로 공원 순감소의 50%와 90% 도달 시간을 구했다. 보정 균등 모델의 50% 예측은 유지하고 그 뒤의 곡선만 시간축에서 늘렸다. 29일 주평가는 공식 19:10 기준 두 예측의 90% 시계시각 절대오차다. 19:25 종료 대안에서도 별도로 짝지어 비교한다.",
        "",
        "| 종료 기준 | 기존 90% | 후반 보정 90% | 관측 90% | 절대오차 감소(분) | 더 가까운 예측 |",
        "|---|---|---|---|---:|---|",
    ]
    historical_text = [
        "| 학습 회차 | 기존 90% | 관측 90% | 일찍 예측한 시간(분) | 관측 50→90%(분) |",
        "|---|---|---|---:|---:|",
    ]
    for h in historical:
        historical_text.append(
            f"| {h['회차']} | {h['기존예측90_KST'][11:]} | {h['공원관측90_KST'][11:]} | {h['기존90이_빨랐던_분']:.2f} | {h['관측50에서90_분']:.2f} |"
        )
    historical_text += [
        "",
        "27일 기존 외부검증은 관람객이 확인한 21:25를 기준으로 관측 곡선을 정규화했다. 그 방식에서 관측 90%는 22:22:15이고, 공식 일정으로 만든 예측은 31분 33초 빠르다. 위 비교는 두 날짜 모두 공식 일정을 기준으로 인구 기준값과 바닥값을 다시 계산했다.",
        "",
    ]
    lines[4:4] = historical_text
    for r in rows:
        obs_time = (r["공원관측90%_KST"] or "")[11:] or "미확인"
        gain = r["절대오차감소_분"]
        lines.append(
            f"| {r['종료기준']} | {r['기존90%예측_KST'][11:]} | {r['후반보정90%예측_KST'][11:]} | {obs_time} | {gain if gain is not None else '—'} | {r['더가까운예측']} |"
        )
    lines += [
        "",
        "[27·28일 학습 근거](27_28_후반퇴장_공식기준.csv) · [29일 기존·후반 보정 대조표](29일_후반보정_실측대조.csv)",
        "",
    ]
    return lines


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path, default=ROOT.parents[2])
    args = parser.parse_args()
    if FILE.exists():
        parser.exit(message=f"이미 고정된 예측 {FILE}\n")
    freeze(args.workspace, datetime.now(KST).replace(tzinfo=None))
    print(FILE)
