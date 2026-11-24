"""실측 비교 결과를 웹 화면용 web/data/validation.json으로 내보냅니다.

실행 (저장소 맨 위에서):
  python3 validation/export_web.py

공연마다 compare_population.py를 두 번 돌립니다.
  - 기본 가정: 로이킴 배치(S3), 자리에서 일어나는 시간 0~10분
  - 실측 보정: 같은 배치(R1120), 0~38분
"""
import csv
import json
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SHOWS = ["1121_로이킴", "1122_로이킴"]
RUNS = {"기본": "S3", "보정": "R1120"}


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
        for show in SHOWS:
            entry = {"공연": show}
            for key, sc in RUNS.items():
                summary, rows = run(show, sc, Path(tmp) / f"{show}_{key}")
                entry["종료_시각"] = summary["종료_시각"]
                entry["실측"] = {k: summary["실측"][k] for k in ("빠진_인원", "50%_빠진_분", "90%_빠진_분")}
                entry["실측_곡선"] = [[float(r["종료_후_분"]), float(r["실측_빠진_비율"])] for r in rows]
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
        "주의": "실측은 올림픽공원 전체 인구(500명 단위, 통신사 추정)입니다. 문별이 아니라 전체 퇴장 속도만 비교합니다.",
    }
    dest = ROOT / "web/data/validation.json"
    dest.write_text(json.dumps(out, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"저장: {dest.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
