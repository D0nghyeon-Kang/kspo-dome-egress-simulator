"""공연 한 회차의 실측 인구가 들어오면, 미리 고정해 둔 예측과 바로 비교합니다.

공연 전 (예측 고정) — 실측을 보기 전에 한 번:
  python3 validation/run_show.py --predict 조용필
    → validation/predictions/조용필.json (시나리오 입력의 지문, 조건별 누적 퇴장 곡선, 50%·90% 시각, 문별 인원)
  python3 validation/run_show.py 1128_조용필 --predict 조용필
    → validation/predictions/1128_조용필.json (회차별 고정 예측, 외부 게이트별 5분 통과량 포함)

공연 후 (실측과 비교) — 수집 CSV가 생기면:
  python3 validation/run_show.py 1127_조용필 --fetch --end "2026-11-27 21:40" --end-note "관람객 확인" --uncertainty 5
  python3 validation/run_show.py 1128_조용필 --gate-csv 현장집계.csv
    → gate_compare.csv, gate_summary.csv (현장 집계만으로 실행 가능)
    --fetch        팀 저장소 main의 data/raw/population/<공연>.csv를 GitHub CLI(gh)로 받아 data/raw/population/에 둠
                   (저장소를 git pull 해서 파일이 이미 있으면 --fetch 없이 실행)
    --csv 파일     저장소 대신 가지고 있는 수집 CSV를 씀(같은 형식)
    --end          실제 종료 시각. validation/shows.json에 저장됨. 빼면 shows.json 값, 그것도 없으면 인구 감소 시작 시각으로 추정
    --uncertainty  종료 시각의 불확실 범위(±분). 이 범위에서 1분씩 옮겨도 결론이 같은지 봄
    --dry-run      shows.json과 웹 자료를 건드리지 않고 결과만 봄(--out 폴더에 저장)
  결과: results/validation/<공연>/run_show.json·compare.csv·compare.png, 종료 시각이 확정이면 web/data/validation.json도 갱신

비교하는 조건(공연 이름 → 시나리오)은 validation/export_web.py의 RUNS를 따릅니다: (기본 0~10분, 보정 0~38분).
보정 시나리오는 출발 분포 두 종류(균등·중간 집중)를 모두 봅니다. 점수는 종료 후 60분까지 각 관측 시각의
|모델 누적 비율 − 실측 누적 비율| 평균(%p)이며, 로이킴 검증(validation/departure_profiles.py)과 같은 방식입니다.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import shutil
import subprocess
import urllib.parse
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import NamedTemporaryFile
from zoneinfo import ZoneInfo

if __package__:
    from . import compare_population as cp, gate_counts, parking_forecast, end_history, station_gate_share, venue_plan
    from .departure_profiles import PROFILES, SCORE_MIN, WALK_MIN
    from .export_web import RUNS
else:
    import compare_population as cp
    import gate_counts
    import parking_forecast
    import end_history
    import station_gate_share
    import venue_plan
    from departure_profiles import PROFILES, SCORE_MIN, WALK_MIN
    from export_web import RUNS

ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / "data/processed/real"
SHOWS = ROOT / "validation/shows.json"
PREDICTIONS = ROOT / "validation/predictions"
POPULATION = ROOT / "data/raw/population"
REPO = "D0nghyeon-Kang/kspo-dome-egress-simulator"
HORIZON_MIN = 90
PROFILE_NAMES = {"uniform": "균등", "centered": "중간 집중"}
JAM_RUNS = {"로이킴": "J1120", "조용필": "J1127"}  # 공연 이름 → 정체 모델 시나리오


def conditions(artist: str) -> list[tuple[str, str, str]]:
    """비교할 조건: (이름, 시나리오, 출발 분포). 기본 시나리오는 균등만, 보정 시나리오는 두 분포 모두."""
    if artist not in RUNS:
        raise SystemExit(f"'{artist}'의 시나리오가 validation/export_web.py RUNS에 없습니다: {list(RUNS)}")
    base, fit = RUNS[artist]
    out = [(f"기본({base}) · 균등", base, "uniform")] + [(f"보정({fit}) · {PROFILE_NAMES[p]}", fit, p) for p in PROFILES]
    if artist in JAM_RUNS:  # 정체 모델: 관객은 곧 일어나고, 건물 안 정체와 공원 안 체류로 늦어진다고 보는 조건
        out.append((f"정체 모델({JAM_RUNS[artist]})", JAM_RUNS[artist], "uniform"))
    return out


def fingerprint(params: dict, scenario: str, data_dir: Path = DATA_DIR) -> str:
    """시나리오 입력과 모델 기준값의 지문. 예측을 고정한 뒤 입력이 바뀌었는지 알아보는 데 씁니다."""
    keep = {k: params[k] for k in ("dt_s", "specific_flow", "boundary_m", "speed_mps", "premove_min", "floor_exits", "floor_tunnel_m", "floor_passages") if k in params}
    text = json.dumps({"기준값": keep, "시나리오": params["scenarios"][scenario]}, ensure_ascii=False, sort_keys=True)
    files = "".join(hashlib.sha256((data_dir / name).read_bytes()).hexdigest() for name in ("seats.csv", "links.csv"))
    return hashlib.sha256((text + files).encode("utf-8")).hexdigest()[:16]


def predict(artist: str, data_dir: Path = DATA_DIR, *, show_key: str | None = None, spec=None, compare_plans=False) -> dict:
    """조건별 모델 예측(공원 밖 도보 포함 누적 퇴장 곡선). 실측과 무관하게 입력만으로 정해집니다."""
    params = cp.egress.load_params(data_dir / "params.json")
    network = cp.egress.load_network(data_dir)
    gates = gate_counts.door_gates(network)
    out = {"공연": artist, "공원_밖까지_도보_분": WALK_MIN, "조건": []}
    out["대기계산"] = "통로별 선입선출 · 같은 시점 도착은 경로별 비례 통과"
    end = None
    delays = {"Z3-": 5}
    if spec is not None:
        end, scenario, delays = venue_plan.layout(spec, network, params)
        params["dt_s"] = spec.get("계산간격_초", params["dt_s"])
        params["scenarios"]["custom"] = scenario
        options = [(PROFILE_NAMES[p], "custom", p) for p in venue_plan.PROFILES]
        out.update({"공연입력": spec, "예정종료_KST": end.strftime(cp.TIME_FMT)})
        plan_scenario = "custom"
    else:
        options = conditions(artist)
        plan_scenario = RUNS[artist][1]
    if show_key and spec is None:
        bundle = json.loads(station_gate_share.PROFILES.read_text())
        show = bundle["shows"].get(show_key)
        if show is None:
            registered = json.loads(SHOWS.read_text())[show_key]
            groups = station_gate_share.rows(ROOT / "data/raw/kopis_v1/audience_groups.csv")
            show = dict(day=registered["시작"][:10], group="중장년" if any(r["키워드"] in artist for r in groups) else "그 밖")
        estimate = station_gate_share.lookup(bundle, show["day"], show["group"])
        if estimate and artist in JAM_RUNS:
            jam = params["scenarios"][JAM_RUNS[artist]]["정체_모델"]
            jam["목적지"] = station_gate_share.apply_profile(jam["목적지"], estimate)
            out["올림픽공원역_비중근거"] = {**show, **estimate,
                "전체관객중역비중": bundle["budget"] * estimate["두수단중역비중"]}
    bases = {}
    for name, scenario, profile in options:
        res, curve = cp.model_curve(data_dir, scenario, WALK_MIN, params, profile=profile, net=network)
        if scenario == plan_scenario and not params["scenarios"][scenario].get("구역_출발_지연_분"):
            bases[profile] = venue_plan.metrics(res)
        minutes = range(0, int(curve[-1][0]) + 2)
        gate = lambda doors: round(sum(v for d, v in res.door_counts.items() if d in doors))  # noqa: E731
        out["조건"].append({
            "이름": name, "시나리오": scenario, "출발_분포": profile, "입력_지문": fingerprint(params, scenario, data_dir),
            "출발_범위_분": params["scenarios"][scenario].get("premove_min", params["premove_min"]),
            "관객_수": round(res.total_people), "공연장_대기와통과": venue_plan.metrics(res),
            "50%_빠진_분": cp.egress.round1(cp.time_to(curve, .5)), "90%_빠진_분": cp.egress.round1(cp.time_to(curve, .9)),
            "전원_퇴장_분(문 기준)": cp.egress.round1(res.finish_s / 60),
            gate_counts.PREDICTION_KEY: gate_counts.five_minute_counts(res, params["dt_s"], gates),
            "게이트별_인원": {"2-1문": gate(("E-1", "E-2", "E-3")), "2-2문": gate(("E-4", "E-5", "E-6")), "2-3문": gate(("E-7", "E-8", "E-9")),
                         "1층 문": gate(tuple(f"E-{n}" for n in range(10, 17)))},
            "곡선_분별_누적비율": [round(cp.model_frac_at(curve, m), 4) for m in minutes],
        })
        if end is not None:
            condition = out["조건"][-1]
            condition["문통과_시각"] = venue_plan.clock_intervals(end, gate_counts.venue_summary(condition))
    if compare_plans:
        out["시차퇴장_비교"] = venue_plan.compare(cp.egress.simulate, network, params, params["scenarios"][plan_scenario], delays, bases)
    return out


def curve_of(condition: dict) -> list[tuple[float, float]]:
    return [(float(m), f) for m, f in enumerate(condition["곡선_분별_누적비율"])]


def save_prediction(path: Path, prediction: dict, *, per_show: bool) -> None:
    """완성된 JSON만 공개하고, 회차별 파일은 동시에 두 번 실행해도 최초 예측을 보존합니다."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        temp_path = Path(tmp.name)
    try:
        temp_path.write_text(json.dumps(prediction, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        if per_show:
            os.link(temp_path, path)
        else:
            temp_path.replace(path)
    finally:
        temp_path.unlink(missing_ok=True)


def evaluate(points, end: datetime, prediction: dict, uncertainty: int = 0, cutoff: datetime | None = None) -> dict:
    """실측 인구(points)와 고정해 둔 예측을 비교합니다. 종료 시각을 ±uncertainty분 옮겼을 때 어느 조건이 가장 가까운지도 셉니다."""
    names = [c["이름"] for c in prediction["조건"]]
    curves = {c["이름"]: curve_of(c) for c in prediction["조건"]}

    def score_at(when: datetime):
        obs = cp.observed_curve(points, when, HORIZON_MIN, cutoff)
        pairs = [(m, f) for m, f, _ in obs["curve"] if 0 <= m <= SCORE_MIN]
        if not pairs:
            raise ValueError("종료 후 60분 안의 실측 점이 없습니다.")
        errs = {n: 100 * sum(abs(cp.model_frac_at(curves[n], m) - f) for m, f in pairs) / len(pairs) for n in names}
        return obs, pairs, errs

    obs, pairs, errs = score_at(end)
    ocurve = [(m, f) for m, f, _ in obs["curve"]]
    best = min(names, key=lambda n: errs[n])
    shifts = {}
    for offset in range(-uncertainty, uncertainty + 1):
        try:
            _, _, e = score_at(end + timedelta(minutes=offset))
        except ValueError:
            continue
        shifts[str(offset)] = min(names, key=lambda n: e[n])
    return {
        "종료_시각": end.strftime(cp.TIME_FMT),
        "공연장_문통과_예측": {c["이름"]: gate_counts.venue_summary(c) for c in prediction["조건"]},
        "실측": {"종료_시_인구": obs["base"], "종료_후_최저_인구": obs["floor"], "빠진_인원": obs["drop"], "비교한_점_수": len(pairs),
               "50%_빠진_분": _r1(cp.time_to(ocurve, .5)), "90%_빠진_분": _r1(cp.time_to(ocurve, .9))},
        "조건별": [{"이름": c["이름"], "평균_차이_%p": round(errs[c["이름"]], 2), "50%_빠진_분": c["50%_빠진_분"], "90%_빠진_분": c["90%_빠진_분"]} for c in prediction["조건"]],
        "가장_가까운_조건": best,
        "종료_시각을_옮겼을_때": {"범위_분": uncertainty, "시각별_가장_가까운_조건": shifts,
                          "횟수": {n: sum(1 for v in shifts.values() if v == n) for n in names}},
        "실측_곡선": [[round(m, 1), round(f, 3), mid] for m, f, mid in obs["curve"]],
    }


def _r1(x):
    return None if x is None else cp.egress.round1(x)


def coverage(points, end: datetime) -> list[str]:
    """실측 자료가 비교에 충분한지 살펴 문제를 글로 돌려줍니다(없으면 빈 목록)."""
    notes = []
    if not points:
        return ["유효한 실측 행이 없습니다."]
    first, last = points[0][0], points[-1][0]
    if first > end:
        notes.append(f"종료 시각({end:%H:%M}) 이전 자료가 없습니다(첫 자료 {first:%H:%M}). 종료 시점의 기준 인구를 잡을 수 없습니다.")
    if last < end + timedelta(minutes=60):
        notes.append(f"종료 후 60분까지의 자료가 없습니다(마지막 자료 {last:%m/%d %H:%M}). 뒤 구간 수집이 끝난 뒤 다시 실행하세요.")
    elif last < end + timedelta(minutes=HORIZON_MIN):
        notes.append(f"종료 후 {HORIZON_MIN}분까지는 없습니다(마지막 자료 {last:%m/%d %H:%M}). 바닥 인구가 덜 정확할 수 있습니다.")
    after = [p[0] for p in points if end - timedelta(minutes=10) <= p[0] <= end + timedelta(minutes=HORIZON_MIN)]
    gaps = [(a, b) for a, b in zip(after, after[1:]) if (b - a) > timedelta(minutes=5)]
    if gaps:
        notes.append("5분 넘게 빈 구간: " + ", ".join(f"{a:%H:%M}~{b:%H:%M}" for a, b in gaps[:5]) + (" 등" if len(gaps) > 5 else ""))
    return notes


def fetch(label: str, dest: Path) -> None:
    """팀 저장소 main의 수집 CSV를 받습니다. 비공개 저장소라 GitHub CLI(gh) 로그인으로 받습니다."""
    path = urllib.parse.quote(f"data/raw/population/{label}.csv")
    try:
        done = subprocess.run(["gh", "api", f"repos/{REPO}/contents/{path}?ref=main", "-H", "Accept: application/vnd.github.raw"],
                              check=True, capture_output=True)
    except FileNotFoundError as err:
        raise SystemExit("GitHub CLI(gh)가 없습니다. 저장소를 git pull 한 뒤 --fetch 없이 실행하거나 --csv로 파일을 주세요.") from err
    except subprocess.CalledProcessError as err:
        why = "아직 수집 전이거나 올라가지 않았습니다" if b"404" in err.stderr else err.stderr.decode("utf-8", "replace").strip()[:200]
        raise SystemExit(f"저장소에서 {label}.csv를 받지 못했습니다({why}). git pull 뒤 --fetch 없이 실행하거나 --csv로 파일을 주세요.") from err
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(done.stdout)
    print(f"받음: {REPO} main의 data/raw/population/{label}.csv → {dest.relative_to(ROOT) if dest.is_relative_to(ROOT) else dest} ({len(done.stdout):,}바이트)")


def venue_line(name: str, summary: dict | None) -> str:
    if summary is None:
        return f"  {name} · 저장된 공연장 문 통과 집계 없음"
    def band(pair):
        return f"{pair[0]}~{pair[1]}분"
    peaks = ", ".join(band(pair) for pair in summary["최대5분_구간_분"])
    return (f"  {name} · 50% {band(summary['50%_구간_분'])} · 90% {band(summary['90%_구간_분'])}"
            f" · 최다 5분 {summary['최대5분_명']:,}명 ({peaks})")


def table(result: dict) -> str:
    o = result["실측"]
    lines = [
        f"공연장 외부 문 통과 예측 · 공연 종료 {result['종료_시각']} 이후",
        *(venue_line(name, summary) for name, summary in result.get("공연장_문통과_예측", {}).items()),
        f"올림픽공원 전체 추정인구 순감소 {o['빠진_인원']:,.0f}명 · 50% {o['50%_빠진_분']}분 · 90% {o['90%_빠진_분']}분 (관측 {o['비교한_점_수']}개)",
        f"{'조건':<24}{'평균 차이':>10}{'50%':>8}{'90%':>8}",
    ]
    for row in result["조건별"]:
        mark = " ← 가장 가까움" if row["이름"] == result["가장_가까운_조건"] else ""
        lines.append(f"{row['이름']:<24}{row['평균_차이_%p']:>8.2f}%p{row['50%_빠진_분']:>7}분{row['90%_빠진_분']:>7}분{mark}")
    moved = result["종료_시각을_옮겼을_때"]
    if moved["범위_분"]:
        lines.append(f"종료 시각 ±{moved['범위_분']}분: " + ", ".join(f"{n} {k}회" for n, k in moved["횟수"].items()))
    return "\n".join(lines)


def custom_run(args):
    if args.show or args.fetch or args.parking_input or args.predict_end or args.parking_csv or args.predict_parking:
        raise ValueError("--show-input은 독립 공연 입력입니다.")
    spec = json.loads(args.show_input.read_text(encoding="utf-8-sig"))
    end, _, _ = venue_plan.layout(spec, cp.egress.load_network(DATA_DIR), cp.egress.load_params(DATA_DIR / "params.json"))
    artist = spec["공연명"]
    if args.predict and args.predict != artist:
        raise ValueError("--predict 공연이름과 입력의 공연명이 다릅니다.")
    label = end.strftime("%Y%m%d_%H%M_") + artist
    folder = Path(args.out) if args.out else PREDICTIONS
    path = folder / (label + ".json")
    if args.csv or args.gate_csv:
        if args.predict or not path.is_file():
            raise ValueError("공연 전에 저장한 동일 회차 예측 파일이 필요합니다.")
        snapshot = json.loads(path.read_text(encoding="utf-8"))
        if snapshot.get("공연입력") != spec:
            raise ValueError("저장한 회차와 공연 입력이 다릅니다.")
        origin = datetime.strptime(args.end, cp.TIME_FMT) if args.end else end
        results = folder / label
        if args.csv:
            result = evaluate(cp.read_population(Path(args.csv)), origin, snapshot, args.uncertainty)
            result["종료근거"] = "확인 종료" if args.end else "예정 종료"
            print(table(result))
            if not args.dry_run:
                results.mkdir(parents=True, exist_ok=True)
                (results / "run_show.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        if args.gate_csv:
            details, summaries = gate_counts.compare(snapshot, label, Path(args.gate_csv), origin if args.end else None,
                                                     spec.get("공연시작_KST"))
            print(f"관측한 출구·5분 구간 비교 {len(details)}행")
            if not args.dry_run:
                results.mkdir(parents=True, exist_ok=True)
                gate_counts.write_comparison(results, details, summaries)
        return
    if args.end or args.end_note or args.uncertainty:
        raise ValueError("예측에는 공연 입력의 예정 종료를 사용합니다.")
    result = predict(artist, spec=spec, compare_plans=True)
    result.update({"회차": label, "고정_시각": datetime.now(ZoneInfo("Asia/Seoul")).strftime(cp.TIME_FMT)})
    if not args.dry_run:
        try:
            save_prediction(path, result, per_show=True)
        except FileExistsError as exc:
            raise ValueError(f"이미 저장한 회차 예측입니다. {path}") from exc
        print(f"예측 저장 {path}")
    print(f"{artist} · 예정 종료 {end:%Y-%m-%d %H:%M} KST · 공연장 문 통과 예측")
    for condition in result["조건"]:
        print(venue_line(condition["이름"], gate_counts.venue_summary(condition)))
        print("    90% 문 통과", " ~ ".join(condition["문통과_시각"]["90%_구간_KST"]), "KST")
    print("기본 운영 대비 시차 퇴장 6개 조건")
    for metric, counts in result["시차퇴장_비교"]["지표별_조건수"].items():
        print(metric, " · ".join(f"{key} {value}개" for key, value in counts.items()))


def main() -> None:
    ap = argparse.ArgumentParser(description="실측 인구가 들어온 공연을 고정해 둔 예측과 비교")
    ap.add_argument("show", nargs="?", help="공연 라벨 (예: 1127_조용필)")
    ap.add_argument("--predict", metavar="공연이름", help="예측을 고정해 validation/predictions/<공연이름>.json에 저장 (예: 조용필)")
    ap.add_argument("--show-input", type=Path, help="가수 등록 없이 공연명·판매좌석·플로어·예정 종료를 읽는 공연 JSON")
    ap.add_argument("--fetch", action="store_true", help="팀 저장소 main에서 수집 CSV를 내려받음")
    ap.add_argument("--csv", help="가지고 있는 수집 CSV")
    ap.add_argument("--predict-end", action="store_true", help="공식 시작 전 동일 투어의 확인 종료로 대안 시각을 별도 고정")
    ap.add_argument("--parking-input", type=Path, help="예정 회차와 사전 좌석·주변 종료를 담은 출차 예측 JSON")
    ap.add_argument("--predict-parking", action="store_true", help="이미 고정한 회차에 출차 예측만 별도 JSON으로 추가")
    ap.add_argument("--parking-csv", type=Path, help="분별 실제 출차 CSV와 회차별 고정 예측 두 가지 비교")
    ap.add_argument("--gate-csv", type=Path, help="외부 게이트 5분 현장 집계 CSV. 인구도 함께 비교하려면 --csv 또는 --fetch 추가")
    ap.add_argument("--end", help='실제 종료 시각 "YYYY-MM-DD HH:MM"')
    ap.add_argument("--end-note", default="", help="종료 시각의 근거(shows.json에 남김)")
    ap.add_argument("--uncertainty", type=int, default=0, help="종료 시각의 불확실 범위(±분)")
    ap.add_argument("--dry-run", action="store_true", help="shows.json·웹 자료·data/raw를 건드리지 않음")
    ap.add_argument("--out", help="결과 폴더 (기본 results/validation/<공연>)")
    args = ap.parse_args()

    if args.show_input:
        try:
            custom_run(args)
        except (ValueError, KeyError, TypeError, OSError, RuntimeError) as exc:
            ap.error(str(exc))
        return

    shows = json.loads(SHOWS.read_text(encoding="utf-8"))
    if args.show and (args.show.startswith("_") or not isinstance(shows.get(args.show), dict)):
        ap.error(f"validation/shows.json에 {args.show}가 없습니다: {[k for k in shows if not k.startswith('_')]}")
    if args.predict_parking and (not args.show or args.predict or args.parking_csv or args.gate_csv):
        ap.error("--predict-parking은 기존 회차 라벨과 함께 단독으로 지정하세요.")
    dated = PREDICTIONS / f"{args.show}.json"
    if args.parking_input and not (args.show and (args.predict_parking or args.predict)):
        ap.error("--parking-input은 날짜가 지정된 회차의 새 예측과 함께 사용하세요.")
    supplement = PREDICTIONS / f"{args.show}.parking.json"

    if args.predict_end:
        if (not args.show or args.predict or args.predict_parking or args.csv or args.fetch
                or args.gate_csv or args.parking_csv or args.end or args.out or args.end_note or args.uncertainty):
            ap.error("--predict-end는 회차 라벨과 선택적인 --dry-run으로 실행하세요.")
        if not dated.is_file():
            ap.error("해당 회차의 기본 예측 파일이 필요합니다.")
        snapshot = json.loads(dated.read_text(encoding="utf-8"))
        if snapshot.get("회차") != args.show or snapshot.get("공연") != args.show.split("_", 1)[1]:
            ap.error("기존 예측의 회차가 다릅니다.")
        parking = snapshot.get("출차_예측")
        if parking is None and supplement.is_file():
            parked = json.loads(supplement.read_text(encoding="utf-8"))
            if parked.get("회차") != args.show:
                ap.error("출차 예측의 회차가 다릅니다.")
            parking = parked["출차_예측"]
        if parking is None:
            ap.error("회차별 출차 예측이 필요합니다.")
        try:
            root = ROOT / "data/raw/kopis_v1"
            made = end_history.alternative(snapshot, parking, datetime.fromisoformat(shows[args.show]["시작"]),
                datetime.now(ZoneInfo("Asia/Seoul")).replace(tzinfo=None), end_history.records(root / "kspo_dome_sessions.csv"),
                end_history.records(root / "confirmed_end_history.csv"))
            if not args.dry_run:
                save_prediction(PREDICTIONS / f"{args.show}.end.json", made, per_show=True)
        except FileExistsError:
            ap.error("이 회차의 종료 시각 대안이 이미 고정되었습니다.")
        except ValueError as exc:
            ap.error(str(exc))
        print(made["회차"], made["보정예측종료_KST"], made["방법"], f"참조 {len(made['참조한_확인종료'])}회")
        return

    def freeze_parking(artist):
        start = shows[args.show].get("시작") if args.show else None
        end = parking_forecast.scheduled_end(
            ROOT / "data/raw/kopis_v1/kspo_dome_sessions.csv", start, artist
        )
        parking = parking_forecast.freeze(conditions(artist), end)
        if not start:
            return parking
        if __package__:
            from . import forecast_parking as advance
        else:
            import forecast_parking as advance
        begin = datetime.fromisoformat(start)
        ds = str(begin.date())
        if args.parking_input:
            spec = json.loads(args.parking_input.read_text())
            if (
                spec["공연일"] != ds
                or spec["시작_KST"] != begin.strftime("%H:%M")
                or advance.selector.b.u.artist_id(spec["가수ID"])
                != advance.selector.b.u.artist_id(artist)
            ):
                ap.error("출차 입력의 가수·날짜·시작을 회차 등록과 맞춰 주세요.")
            candidate_end = begin + timedelta(minutes=spec["러닝타임"])
            if end and candidate_end != end:
                ap.error("출차 입력과 등록된 공식 예정 종료가 다릅니다.")
            parking["예정종료_KST"] = candidate_end.strftime(cp.TIME_FMT)
        else:
            with (ROOT / "data/processed/population/주변공연_저녁일정.csv").open(
                encoding="utf-8-sig"
            ) as f:
                nearby = [r for r in csv.DictReader(f) if r["공연일"] == ds]
            if not end or not nearby:
                parking["기본모델_입력상태"] = (
                    "예정 종료 또는 주변 일정 미확인 (--parking-input으로 사전 입력 가능)"
                )
                return parking
            with (ROOT / "data/raw/kopis_v1/kspo_dome_sessions.csv").open(
                encoding="utf-8-sig"
            ) as f:
                session = next(
                    r
                    for r in csv.DictReader(f)
                    if r["날짜"] == ds
                    and artist in r["공연명"]
                    and r["마지막_시작"] == begin.strftime("%H:%M")
                )
            sessions = [r for r in nearby if r["장소"] != "없음"]
            spec = advance.show_spec(
                begin.date(),
                session["KOPIS_ID"],
                artist,
                begin,
                end,
                len({(r["장소"], r["주변공연"]) for r in sessions}),
                title=session["공연명"],
                holiday=shows[args.show].get("공휴일"),
            )
            if all(
                r["시간근거"] == "공식 예정" and r["시작_KST"] and r["소요_분"]
                for r in sessions
            ):
                spec["주변예정종료_KST"] = [
                    (
                        datetime.fromisoformat(ds + " " + r["시작_KST"])
                        + timedelta(minutes=int(r["소요_분"]))
                    ).strftime(cp.TIME_FMT)
                    for r in sessions
                ]
            if "회당규모_석" in shows[args.show]:
                spec["회당규모_석"] = shows[args.show]["회당규모_석"]
        parking["기본모델"] = advance.selector.default_show(spec)
        return parking

    if args.predict_parking:
        if not dated.is_file():
            ap.error("먼저 --predict 공연이름으로 회차 예측을 고정하세요.")
        original = json.loads(dated.read_text(encoding="utf-8"))
        if "출차_예측" in original or supplement.exists():
            ap.error("이 회차에는 이미 고정한 출차 예측이 있습니다.")
        artist = args.show.split("_", 1)[1]
        if original.get("회차") != args.show or original.get("공연") != artist:
            ap.error("회차와 기존 예측이 일치하지 않습니다.")
        parking = freeze_parking(artist)
        made = {"고정_시각": datetime.now(ZoneInfo("Asia/Seoul")).strftime(cp.TIME_FMT),
                "회차": args.show, "공연": artist, "출차_예측": parking}
        if not args.dry_run:
            try:
                save_prediction(supplement, made, per_show=True)
            except FileExistsError:
                ap.error("이 회차에는 이미 고정한 출차 예측이 있습니다.")
            print(f"회차별 출차 예측 저장: {supplement}")
        return
    if args.predict:
        if args.gate_csv or args.parking_csv or (args.show and args.show.split("_", 1)[1] != args.predict):
            ap.error("--predict에는 일치하는 회차 라벨을 사용하고 관측 CSV는 비교할 때 지정하세요.")
        path = PREDICTIONS / f"{args.show or args.predict}.json"
        if path.exists() and not args.dry_run:
            if args.show:
                ap.error(f"이미 고정한 회차 예측입니다: {path}")
            old = json.loads(path.read_text(encoding="utf-8"))
            print(f"이미 고정한 예측이 있습니다({old.get('고정_시각')}). 새로 만든 예측으로 바꿉니다.")
        made = {"고정_시각": datetime.now(ZoneInfo("Asia/Seoul")).strftime(cp.TIME_FMT), **predict(args.predict, show_key=args.show, compare_plans=True),
                "출차_예측": freeze_parking(args.predict)}
        if args.show:
            made["회차"] = args.show
        if not args.dry_run:
            try:
                save_prediction(path, made, per_show=bool(args.show))
            except FileExistsError:
                ap.error(f"이미 고정한 회차 예측입니다: {path}")
            print(f"저장: {path}")
        print("공연장 외부 문 통과 예측 · 종료 후 5분 구간")
        for c in made["조건"]:
            print(venue_line(c["이름"], gate_counts.venue_summary(c)))
            print(f"    관객 {c['관객_수']:,}명 · 게이트 {c['게이트별_인원']} · 공원 이탈 예측 50% {c['50%_빠진_분']}분, 90% {c['90%_빠진_분']}분")
        return
    if not args.show:
        raise SystemExit("공연 라벨(예: 1127_조용필)이나 --predict 공연이름을 넣어 주세요.")

    info = shows[args.show]
    artist = args.show.split("_", 1)[1]
    saved = PREDICTIONS / f"{args.show}.json"
    if not saved.exists():
        saved = PREDICTIONS / f"{artist}.json"
    prediction = json.loads(saved.read_text(encoding="utf-8")) if saved.exists() else None
    if prediction is not None and (prediction["공연"] != artist or prediction.get("회차", args.show) != args.show):
        ap.error(f"{saved}의 공연 또는 회차가 {args.show}와 다릅니다.")
    out = Path(args.out) if args.out else ROOT / "results/validation" / args.show
    end_text = args.end or info.get("종료")
    if args.parking_csv:
        if saved != dated or prediction is None:
            ap.error("출차 비교에 사용할 회차별 고정 예측이 없습니다.")
        source = prediction
        if "출차_예측" not in source and supplement.is_file():
            source = json.loads(supplement.read_text(encoding="utf-8"))
        if source.get("회차") != args.show or "출차_예측" not in source:
            ap.error("고정된 출차 예측이 없습니다. 기존 회차에 추가하려면 --predict-parking을 사용하세요.")
        parking = source["출차_예측"]
        anchor = args.end or parking["예정종료_KST"]
        if not anchor:
            ap.error("저장된 예정 종료가 없어 비교 기준 --end가 필요합니다.")
        try:
            rows = parking_forecast.compare(parking, args.parking_csv.expanduser(), datetime.strptime(anchor, cp.TIME_FMT))
        except (ValueError, OSError) as err:
            ap.error(str(err))
        for row in rows:
            row.update({"예측_고정_KST": source["고정_시각"], "종료기준": "지정" if args.end else "고정 예측의 예정 종료"})
        out.mkdir(parents=True, exist_ok=True)
        with (out / "parking_compare.csv").open("w", encoding="utf-8-sig", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
        print(f"출차 예측과 관측 비교: {out / 'parking_compare.csv'}")
        if not (args.gate_csv or args.csv or args.fetch):
            return
    if args.gate_csv:
        if prediction is None:
            ap.error(f"저장된 예측이 없습니다. 공연 전에 {args.show} --predict {artist}로 고정하세요.")
        try:
            field_end = datetime.strptime(end_text, cp.TIME_FMT) if end_text else None
            details, summaries = gate_counts.compare(prediction, args.show, args.gate_csv.expanduser(), field_end, info.get("시작"))
        except (ValueError, OSError) as err:
            ap.error(str(err))
        gate_counts.write_comparison(out, details, summaries)
        print(f"현장 비교: {out / 'gate_compare.csv'} · 출구별 오차: {out / 'gate_summary.csv'}")
        if not (args.csv or args.fetch):
            return
    csv_path = POPULATION / f"{args.show}.csv"
    if args.csv:
        source = Path(args.csv).expanduser()
        if args.dry_run:
            csv_path = source
        elif source.resolve() != csv_path.resolve():
            shutil.copyfile(source, csv_path)
            print(f"복사: {source} → {csv_path.relative_to(ROOT)}")
    elif args.fetch:
        if args.dry_run:
            raise SystemExit("--dry-run에서는 --fetch 대신 --csv를 쓰세요.")
        fetch(args.show, csv_path)
    if not csv_path.exists():
        raise SystemExit(f"실측 파일이 없습니다: {csv_path}\n  --fetch(팀 저장소에서 받기)나 --csv 파일 을 붙여 다시 실행하세요.")

    points = cp.read_population(csv_path)
    if len(points) < 4:
        raise SystemExit(f"실측 데이터가 {len(points)}건뿐이라 비교할 수 없습니다.")
    print(f"실측 {len(points)}건: {points[0][0]:%m/%d %H:%M} ~ {points[-1][0]:%m/%d %H:%M}")
    estimated = not end_text
    end = cp.estimate_end(points) if estimated else datetime.strptime(end_text, cp.TIME_FMT)
    if estimated:
        print(f"종료 시각이 없어 인구가 줄기 시작한 {end:%H:%M}으로 추정했습니다(실제보다 5~10분 늦을 수 있음). --end로 넣으면 shows.json에 저장됩니다.")
    notes = coverage(points, end)
    for note in notes:
        print("주의:", note)

    use_dated_profile = prediction is None or "올림픽공원역_비중근거" in prediction
    current = predict(artist, show_key=args.show if use_dated_profile else None)
    if prediction is not None:
        changed = [c["이름"] for c, now in zip(prediction["조건"], current["조건"]) if c["입력_지문"] != now["입력_지문"]]
        print(f"예측: {saved} (고정 {prediction.get('고정_시각')})" + (f" — 주의: 고정 뒤 입력이 바뀐 조건 {changed}. 고정해 둔 예측으로 비교합니다." if changed else ", 입력은 고정 때와 같음"))
    else:
        prediction, changed = current, None
        print(f"주의: 고정해 둔 예측({saved.relative_to(ROOT)})이 없어 지금 입력으로 계산했습니다. 실측을 본 뒤의 계산이라 사전 예측이 아닙니다.")

    try:
        cutoff = cp.concurrent_cutoff(info, end)
        if info.get("동시_행사_종료") and cutoff is None:
            notes = [*notes, f"동시 공연이 종료 30분 안에 끝나({info['동시_행사_종료']}) 관객이 섞임: 참고용"] if isinstance(notes, list) else notes
        result = evaluate(points, end, prediction, args.uncertainty, cutoff)
    except ValueError as err:
        raise SystemExit(f"비교할 수 없습니다: {err}") from err
    result.update({"공연": args.show, "종료_시각_추정": estimated, "자료_주의": notes,
                   "예측_고정_시각": prediction.get("고정_시각"), "고정_뒤_입력이_바뀐_조건": changed})
    print(table(result))

    out.mkdir(parents=True, exist_ok=True)
    (out / "run_show.json").write_text(json.dumps(result, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    # 그림과 표는 가장 가까운 조건이 아니라 늘 보정 시나리오(균등)로 그려, 회차끼리 같은 기준으로 봅니다
    fit = RUNS[artist][1]
    summary, rows, mcurve = cp.compare(points, end, estimated, DATA_DIR, fit, WALK_MIN, HORIZON_MIN, cp.concurrent_cutoff(info, end))
    cp.write_outputs(summary, rows, mcurve, out, f"{args.show} 퇴장 곡선 비교 ({fit})")
    print(f"저장: {out}")

    if args.dry_run:
        return
    if args.end:
        info.update({"종료": args.end, "근거": args.end_note or info.get("근거", ""), **({"확실도": f"±{args.uncertainty}분"} if args.uncertainty else {})})
        SHOWS.write_text(json.dumps(shows, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"validation/shows.json에 {args.show} 종료 {args.end} 저장")
    if not estimated:
        if __package__:
            from . import export_web
        else:
            import export_web
        export_web.main()  # 웹의 '계산과 실측 비교'에 이 공연이 추가됨
    else:
        print("종료 시각이 추정값이라 웹 자료(web/data/validation.json)는 갱신하지 않았습니다. --end를 넣어 다시 실행하세요.")


if __name__ == "__main__":
    main()
