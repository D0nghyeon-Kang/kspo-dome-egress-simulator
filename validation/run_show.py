"""공연 한 회차의 실측 인구가 들어오면, 미리 고정해 둔 예측과 바로 비교합니다.

공연 전 (예측 고정) — 실측을 보기 전에 한 번:
  python3 validation/run_show.py --predict 조용필
    → validation/predictions/조용필.json (시나리오 입력의 지문, 조건별 누적 퇴장 곡선, 50%·90% 시각, 문별 인원)

공연 후 (실측과 비교) — 수집 CSV가 생기면:
  python3 validation/run_show.py 1127_조용필 --fetch --end "2026-11-27 21:40" --end-note "관람객 확인" --uncertainty 5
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
import hashlib
import json
import shutil
import subprocess
import sys
import urllib.parse
from datetime import datetime, timedelta
from pathlib import Path

if __package__:
    from . import compare_population as cp
    from .departure_profiles import PROFILES, SCORE_MIN, WALK_MIN, scores, winner
    from .export_web import RUNS
else:
    import compare_population as cp
    from departure_profiles import PROFILES, SCORE_MIN, WALK_MIN, scores, winner
    from export_web import RUNS

ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / "data/processed/real"
SHOWS = ROOT / "validation/shows.json"
PREDICTIONS = ROOT / "validation/predictions"
POPULATION = ROOT / "data/raw/population"
REPO = "D0nghyeon-Kang/kspo-dome-egress-simulator"
HORIZON_MIN = 90
PROFILE_NAMES = {"uniform": "균등", "centered": "중간 집중"}


def conditions(artist: str) -> list[tuple[str, str, str]]:
    """비교할 조건: (이름, 시나리오, 출발 분포). 기본 시나리오는 균등만, 보정 시나리오는 두 분포 모두."""
    if artist not in RUNS:
        raise SystemExit(f"'{artist}'의 시나리오가 validation/export_web.py RUNS에 없습니다: {list(RUNS)}")
    base, fit = RUNS[artist]
    return [(f"기본({base}) · 균등", base, "uniform")] + [(f"보정({fit}) · {PROFILE_NAMES[p]}", fit, p) for p in PROFILES]


def fingerprint(params: dict, scenario: str) -> str:
    """시나리오 입력과 모델 기준값의 지문. 예측을 고정한 뒤 입력이 바뀌었는지 알아보는 데 씁니다."""
    keep = {k: params[k] for k in ("dt_s", "specific_flow", "boundary_m", "speed_mps", "premove_min", "floor_exits", "floor_tunnel_m") if k in params}
    text = json.dumps({"기준값": keep, "시나리오": params["scenarios"][scenario]}, ensure_ascii=False, sort_keys=True)
    files = "".join(hashlib.sha256((DATA_DIR / name).read_bytes()).hexdigest() for name in ("seats.csv", "links.csv"))
    return hashlib.sha256((text + files).encode("utf-8")).hexdigest()[:16]


def predict(artist: str, data_dir: Path = DATA_DIR) -> dict:
    """조건별 모델 예측(공원 밖 도보 포함 누적 퇴장 곡선). 실측과 무관하게 입력만으로 정해집니다."""
    params = cp.egress.load_params(data_dir / "params.json")
    out = {"공연": artist, "공원_밖까지_도보_분": WALK_MIN, "조건": []}
    for name, scenario, profile in conditions(artist):
        res, curve = cp.model_curve(data_dir, scenario, WALK_MIN, params, profile=profile)
        minutes = range(0, int(curve[-1][0]) + 2)
        gate = lambda doors: round(sum(v for d, v in res.door_counts.items() if d in doors))  # noqa: E731
        out["조건"].append({
            "이름": name, "시나리오": scenario, "출발_분포": profile, "입력_지문": fingerprint(params, scenario),
            "출발_범위_분": params["scenarios"][scenario].get("premove_min", params["premove_min"]),
            "관객_수": round(res.total_people),
            "50%_빠진_분": cp.egress.round1(cp.time_to(curve, .5)), "90%_빠진_분": cp.egress.round1(cp.time_to(curve, .9)),
            "전원_퇴장_분(문 기준)": cp.egress.round1(res.finish_s / 60),
            "게이트별_인원": {"2-1문": gate(("E-1", "E-2", "E-3")), "2-2문": gate(("E-4", "E-5", "E-6")), "2-3문": gate(("E-7", "E-8", "E-9")),
                         "1층 문": gate(tuple(f"E-{n}" for n in range(10, 17)))},
            "곡선_분별_누적비율": [round(cp.model_frac_at(curve, m), 4) for m in minutes],
        })
    return out


def curve_of(condition: dict) -> list[tuple[float, float]]:
    return [(float(m), f) for m, f in enumerate(condition["곡선_분별_누적비율"])]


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


def table(result: dict) -> str:
    o = result["실측"]
    lines = [
        f"종료 {result['종료_시각']} · 실측 빠진 인원 {o['빠진_인원']:,.0f}명 · 50% {o['50%_빠진_분']}분 · 90% {o['90%_빠진_분']}분 (비교한 점 {o['비교한_점_수']}개)",
        f"{'조건':<24}{'평균 차이':>10}{'50%':>8}{'90%':>8}",
    ]
    for row in result["조건별"]:
        mark = " ← 가장 가까움" if row["이름"] == result["가장_가까운_조건"] else ""
        lines.append(f"{row['이름']:<24}{row['평균_차이_%p']:>8.2f}%p{row['50%_빠진_분']:>7}분{row['90%_빠진_분']:>7}분{mark}")
    moved = result["종료_시각을_옮겼을_때"]
    if moved["범위_분"]:
        lines.append(f"종료 시각 ±{moved['범위_분']}분: " + ", ".join(f"{n} {k}회" for n, k in moved["횟수"].items()))
    return "\n".join(lines)


def main() -> None:
    ap = argparse.ArgumentParser(description="실측 인구가 들어온 공연을 고정해 둔 예측과 비교")
    ap.add_argument("show", nargs="?", help="공연 라벨 (예: 1127_조용필)")
    ap.add_argument("--predict", metavar="공연이름", help="예측을 고정해 validation/predictions/<공연이름>.json에 저장 (예: 조용필)")
    ap.add_argument("--fetch", action="store_true", help="팀 저장소 main에서 수집 CSV를 내려받음")
    ap.add_argument("--csv", help="가지고 있는 수집 CSV")
    ap.add_argument("--end", help='실제 종료 시각 "YYYY-MM-DD HH:MM"')
    ap.add_argument("--end-note", default="", help="종료 시각의 근거(shows.json에 남김)")
    ap.add_argument("--uncertainty", type=int, default=0, help="종료 시각의 불확실 범위(±분)")
    ap.add_argument("--dry-run", action="store_true", help="shows.json·웹 자료·data/raw를 건드리지 않음")
    ap.add_argument("--out", help="결과 폴더 (기본 results/validation/<공연>)")
    args = ap.parse_args()

    if args.predict:
        path = PREDICTIONS / f"{args.predict}.json"
        if path.exists() and not args.dry_run:
            old = json.loads(path.read_text(encoding="utf-8"))
            print(f"이미 고정한 예측이 있습니다({old.get('고정_시각')}). 새로 만든 예측으로 바꿉니다.")
        made = {"고정_시각": datetime.now().strftime("%Y-%m-%d %H:%M"), **predict(args.predict)}
        if not args.dry_run:
            PREDICTIONS.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(made, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
            print(f"저장: {path.relative_to(ROOT)}")
        for c in made["조건"]:
            print(f"  {c['이름']}: {c['관객_수']:,}명, 50% {c['50%_빠진_분']}분, 90% {c['90%_빠진_분']}분, 게이트 {c['게이트별_인원']}")
        return
    if not args.show:
        raise SystemExit("공연 라벨(예: 1127_조용필)이나 --predict 공연이름을 넣어 주세요.")

    shows = json.loads(SHOWS.read_text(encoding="utf-8"))
    info = shows.get(args.show)
    if not isinstance(info, dict):
        raise SystemExit(f"validation/shows.json에 {args.show}가 없습니다: {[k for k in shows if not k.startswith('_')]}")
    artist = args.show.split("_", 1)[1]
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
    end_text = args.end or info.get("종료")
    estimated = not end_text
    end = cp.estimate_end(points) if estimated else datetime.strptime(end_text, cp.TIME_FMT)
    if estimated:
        print(f"종료 시각이 없어 인구가 줄기 시작한 {end:%H:%M}으로 추정했습니다(실제보다 5~10분 늦을 수 있음). --end로 넣으면 shows.json에 저장됩니다.")
    notes = coverage(points, end)
    for note in notes:
        print("주의:", note)

    saved = PREDICTIONS / f"{artist}.json"
    current = predict(artist)
    if saved.exists():
        prediction = json.loads(saved.read_text(encoding="utf-8"))
        changed = [c["이름"] for c, now in zip(prediction["조건"], current["조건"]) if c["입력_지문"] != now["입력_지문"]]
        print(f"예측: {saved.relative_to(ROOT)} (고정 {prediction.get('고정_시각')})" + (f" — 주의: 고정 뒤 입력이 바뀐 조건 {changed}. 고정해 둔 예측으로 비교합니다." if changed else ", 입력은 고정 때와 같음"))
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

    out = Path(args.out) if args.out else ROOT / "results/validation" / args.show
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
