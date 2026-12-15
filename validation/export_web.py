"""실측 비교 결과를 웹 화면용 web/data/validation.json으로 내보냅니다.

실행 (저장소 맨 위에서):
  python3 validation/export_web.py

validation/shows.json에서 종료 시각이 있고 검증에서 빼지 않은 공연 중, 실측 CSV가 있는 공연을 모두 넣습니다.
공연마다 compare_population.py를 두 번 돌립니다(같은 무대 배치, 출발 범위만 다름).
  - 기본 가정: 자리에서 일어나는 시간 0~10분 (로이킴 S3, 조용필 C1127)
  - 실측 보정: 0~38분 (로이킴 R1120에서 정한 값, 조용필은 같은 값을 그대로 쓴 R1127로 다른 공연에도 맞는지 확인)
"""
import csv
import json
import subprocess
import sys
import tempfile
from pathlib import Path

if __package__:
    from .departure_profiles import SHOWS, write_web
else:
    from departure_profiles import SHOWS, write_web

ROOT = Path(__file__).resolve().parent.parent
# 공연 이름(라벨의 '_' 뒤) → (기본 시나리오, 보정 시나리오)
# 이승철(12/4~6)은 좌석 배치가 공개되지 않아 조용필과 같은 끝 무대 배치(무대 뒤 미판매)를 가정해 같은 시나리오로 예측을 고정
# 데이식스(12/18~20)는 360도 배치(D1218·R1218, 가정)로 공연 전 예측을 고정
RUNS = {"로이킴": ("S3", "R1120"), "조용필": ("C1127", "R1127"), "이승철": ("C1127", "R1127"), "데이식스": ("D1218", "R1218")}


def pick_shows() -> list[str]:
    info = json.loads((ROOT / "validation/shows.json").read_text(encoding="utf-8"))
    out = []
    for label, s in info.items():
        if label.startswith("_") or not s.get("종료") or s.get("검증_제외_사유"):
            continue
        if label.split("_", 1)[1] not in RUNS or not (ROOT / f"data/raw/population/{label}.csv").exists():
            continue
        out.append(label)
    return out


def run(show: str, scenario: str, out: Path) -> tuple[dict, list]:
    subprocess.run(
        [sys.executable, str(ROOT / "validation/compare_population.py"), "--show", show, "--scenario", scenario, "--out", str(out)],
        cwd=ROOT, check=True, capture_output=True,
    )
    summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))
    with open(out / "compare.csv", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    return summary, rows


def main() -> None:
    shows = []
    with tempfile.TemporaryDirectory() as tmp:
        for show in pick_shows():
            entry = {"공연": show}
            base, fit = RUNS[show.split("_", 1)[1]]
            for key, sc in (("기본", base), ("보정", fit)):
                summary, rows = run(show, sc, Path(tmp) / f"{show}_{key}")
                entry["종료_시각"] = summary["종료_시각"]
                entry["실측"] = {k: summary["실측"][k] for k in ("빠진_인원", "50%_빠진_분", "90%_빠진_분")}
                entry["실측_곡선"] = [[float(r["종료_후_분"]), float(r["실측_빠진_비율"])] for r in rows]
                if summary.get("비교_끝"):  # 같은 공원 다른 공연이 늦게 끝나 그 전까지만 비교(100% 기준이 다름)
                    entry["비교_끝"] = summary["비교_끝"]
                entry[key] = {
                    "50%_빠진_분": summary["계산"]["50%_빠진_분"],
                    "90%_빠진_분": summary["계산"]["90%_빠진_분"],
                    "곡선": [[float(r["종료_후_분"]), float(r["계산_빠진_비율"])] for r in rows],
                }
            shows.append(entry)
    params = json.loads((ROOT / "web/data/real/params.json").read_text(encoding="utf-8"))
    out = {
        "기본_출발_분": params["premove_min"],
        "보정_출발_분": params["scenarios"]["R1120"]["premove_min"],
        "공연": shows,
        "주의": "관측값은 통신사가 추정한 올림픽공원 전체 인구(500명 단위)입니다. 공원 순감소의 시간 변화를 모델과 비교합니다.",
    }
    dest = ROOT / "web/data/validation.json"
    dest.write_text(json.dumps(out, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"저장: {dest.relative_to(ROOT)}")
    if set(SHOWS).issubset(entry["공연"] for entry in shows):
        write_web()


if __name__ == "__main__":
    main()
