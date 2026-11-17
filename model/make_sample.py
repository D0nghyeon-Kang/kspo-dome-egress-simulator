"""임시 입력 파일(data/processed/sample/)을 만듭니다.

숫자는 모두 임시값입니다. 데이터 입력값 담당의 seats.csv·exits.csv와
PM의 links.csv가 오면 data/processed/real/ 같은 새 폴더에 두고 --data로 바꿔 돌립니다.

임시 구조 (설계서 2장과 같은 모양)
- 2층 복도 9구간 C-2-01~09가 고리처럼 이어지고, 구간마다 외부 문 E-1~E-9 하나
- 아래층 객석 Z-2-k → 관중석 출입구 V-2-k → 복도 C-2-k
- 위층 객석 Z-3-k → 관중석 출입구 V-3-k → 계단 S-k → 복도 C-2-k
- 플로어 Z-F-1~4 → 플로어 터널 T-1~4 → 복도 C-2-01/03/05/07
- 좌석: 아래층 900×9 + 위층 600×9 + 플로어 200×4 = 14,300
"""

import csv
import json
from pathlib import Path

OUT_DIR = Path(__file__).resolve().parent.parent / "data" / "processed" / "sample"


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    seats, exits, links = [], [], []

    for k in range(1, 10):
        c = f"C-2-{k:02d}"
        seats.append({"구역ID": f"Z-2-{k}", "층": 2, "좌석수": 900, "플로어여부": "N", "판매여부": "Y"})
        seats.append({"구역ID": f"Z-3-{k}", "층": 3, "좌석수": 600, "플로어여부": "N", "판매여부": "Y"})
        exits += [
            {"출입구ID": f"V-2-{k}", "종류": "관중석 출입구", "층": 2, "폭_m": 2.4, "연결구역": f"Z-2-{k}"},
            {"출입구ID": f"V-3-{k}", "종류": "관중석 출입구", "층": 3, "폭_m": 2.0, "연결구역": f"Z-3-{k}"},
            {"출입구ID": f"S-{k}", "종류": "계단", "층": "3→2", "폭_m": 2.4, "연결구역": f"Z-3-{k}"},
            {"출입구ID": f"E-{k}", "종류": "외부 문", "층": 2, "폭_m": 2.35, "연결구역": ""},
        ]
        links += [
            (f"Z-2-{k}", f"V-2-{k}", 20, 2.4, "평지"),
            (f"V-2-{k}", c, 5, 3.0, "평지"),
            (f"Z-3-{k}", f"V-3-{k}", 20, 2.0, "평지"),
            (f"V-3-{k}", f"S-{k}", 5, 2.4, "평지"),
            (f"S-{k}", c, 15, 2.4, "계단"),
            (c, f"E-{k}", 10, 6.0, "평지"),
            (f"E-{k}", "OUT", 1, 2.35, "문"),
            (c, f"C-2-{k % 9 + 1:02d}", 40, 6.0, "평지"),
        ]

    for i, k in enumerate((1, 3, 5, 7), start=1):
        seats.append({"구역ID": f"Z-F-{i}", "층": 1, "좌석수": 200, "플로어여부": "Y", "판매여부": "Y"})
        exits.append({"출입구ID": f"T-{i}", "종류": "플로어 터널", "층": 1, "폭_m": 4.0, "연결구역": f"Z-F-{i}"})
        links += [
            (f"Z-F-{i}", f"T-{i}", 30, 4.0, "평지"),
            (f"T-{i}", f"C-2-{k:02d}", 10, 4.0, "계단"),
        ]

    def write(name, rows, fields):
        with (OUT_DIR / name).open("w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=fields)
            w.writeheader()
            w.writerows(rows)

    write("seats.csv", seats, ["구역ID", "층", "좌석수", "플로어여부", "판매여부"])
    write("exits.csv", exits, ["출입구ID", "종류", "층", "폭_m", "연결구역"])
    write(
        "links.csv",
        [{"출발점": a, "도착점": b, "길이_m": l, "폭_m": w, "종류": t, "메모": "임시"} for a, b, l, w, t in links],
        ["출발점", "도착점", "길이_m", "폭_m", "종류", "메모"],
    )
    params = {
        "_설명": "기준값은 설계서 4장의 기본값. 데이터 입력값 담당이 출처를 확인하면 여기만 고칩니다.",
        "dt_s": 5,
        "specific_flow": {"평지": 1.3, "문": 1.3, "계단": 1.0},
        "boundary_m": 0.15,
        "speed_mps": {"평지": 1.0, "문": 1.0, "계단": 0.7},
        "premove_min": [0, 10],
        "scenarios": {
            "S0": {"설명": "기본: 가까운 출구, 종료 후 0~10분에 고르게 출발"},
            "S1": {"설명": "외부 문 E-1 폐쇄", "닫는_문": ["E-1"]},
            "S2": {"설명": "시차 퇴장: 객석 먼저, 플로어는 5분 뒤 출발", "구역_출발_지연_분": {"Z-F": 5}},
            "T4": {"설명": "손계산 시험 T4와 같은 조건: 동시 출발", "동시_출발": True},
        },
    }
    (OUT_DIR / "params.json").write_text(json.dumps(params, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"임시 입력 파일을 만들었습니다: {OUT_DIR}")


if __name__ == "__main__":
    main()
