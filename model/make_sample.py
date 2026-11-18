"""임시 입력 파일(data/processed/sample/)을 만듭니다.

2층 평면도(드라이브 01_도면 'KSPO DOME 2층 출구·복도 번호')를 기준으로 만든 구조이고,
**복도·출구 쪽(바깥 고리)은 평면도 위치를 따르되 길이·폭은 추정값**, 객석 쪽은 전부 임시값입니다.
데이터 입력값 담당의 seats.csv·exits.csv가 오면 객석 쪽을 실제 값으로 바꿉니다.

바깥 고리 (평면도 기준)
- 2층 복도 12구간 C-2-01~12: 북쪽(2-2문 쪽)이 01, 시계 방향
- 외부 문 9곳은 고르게 퍼져 있지 않고 게이트 3곳에 3개씩 모여 있음
    2-1문(서쪽, C-2-11): E-1, E-2, E-3   (방풍실 #1~#3)
    2-2문(북쪽, C-2-01): E-4, E-5, E-6   (방풍실 #4~#6)
    2-3문(동쪽, C-2-03): E-7, E-8, E-9   (방풍실 #7~#9)
- 복도 → 게이트 홀(G-2-1/2/3) → 각 방풍실 → OUT
- 길이 추정: 3D 모델 외벽 반지름 약 58m, 평면도 축척으로 복도 중심 반지름 약 48m
  → 복도 한 구간 약 25m, 복도에서 방풍실까지 약 22m

객석 (임시)
- 2층 객석 Z-2-01~12 → 관중석 출입구 V-2-xx → 복도 C-2-xx
- 3층 객석 Z-3-01~12 → V-3-xx → 계단 S-xx → 복도 C-2-xx
- 플로어 Z-F-1~4 → 터널 T-1~4 → 복도 C-2-01/04/07/10
- 좌석: 2층 675×12 + 3층 450×12 + 플로어 200×4 = 14,300
"""

import csv
import json
from pathlib import Path

OUT_DIR = Path(__file__).resolve().parent.parent / "data" / "processed" / "sample"

GATES = {  # 게이트: (붙는 복도 구간, 방풍실 번호들)
    "G-2-1": ("C-2-11", (1, 2, 3)),
    "G-2-2": ("C-2-01", (4, 5, 6)),
    "G-2-3": ("C-2-03", (7, 8, 9)),
}
CORRIDOR_SEG_M = 25.0  # 복도 한 구간 길이 (추정)
CORRIDOR_W_M = 5.0  # 복도 폭 (추정)


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    seats, exits, links = [], [], []
    c = lambda k: f"C-2-{k:02d}"  # noqa: E731

    # 바깥 고리
    for k in range(1, 13):
        links.append((c(k), c(k % 12 + 1), CORRIDOR_SEG_M, CORRIDOR_W_M, "평지", "추정: 평면도 축척"))
    for gate, (seg, doors) in GATES.items():
        links.append((seg, gate, 22.0, 8.0, "평지", "추정: 복도→게이트 홀"))
        for n in doors:
            links.append((gate, f"E-{n}", 5.0, 3.0, "평지", "추정"))
            links.append((f"E-{n}", "OUT", 3.0, 2.35, "문", "가정: 실명표 2,350(문 폭인지 미확인)"))
            exits.append({"출입구ID": f"E-{n}", "종류": "외부 문(방풍실)", "층": 2, "폭_m": 2.35, "연결구역": f"방풍실 #{n} ({gate})"})

    # 객석 (임시)
    for k in range(1, 13):
        seats.append({"구역ID": f"Z-2-{k:02d}", "층": 2, "좌석수": 675, "플로어여부": "N", "판매여부": "Y"})
        seats.append({"구역ID": f"Z-3-{k:02d}", "층": 3, "좌석수": 450, "플로어여부": "N", "판매여부": "Y"})
        exits += [
            {"출입구ID": f"V-2-{k:02d}", "종류": "관중석 출입구", "층": 2, "폭_m": 2.4, "연결구역": f"Z-2-{k:02d}"},
            {"출입구ID": f"V-3-{k:02d}", "종류": "관중석 출입구", "층": 3, "폭_m": 2.0, "연결구역": f"Z-3-{k:02d}"},
            {"출입구ID": f"S-{k:02d}", "종류": "계단", "층": "3→2", "폭_m": 2.4, "연결구역": f"Z-3-{k:02d}"},
        ]
        links += [
            (f"Z-2-{k:02d}", f"V-2-{k:02d}", 20, 2.4, "평지", "임시"),
            (f"V-2-{k:02d}", c(k), 5, 3.0, "평지", "임시"),
            (f"Z-3-{k:02d}", f"V-3-{k:02d}", 20, 2.0, "평지", "임시"),
            (f"V-3-{k:02d}", f"S-{k:02d}", 5, 2.4, "평지", "임시"),
            (f"S-{k:02d}", c(k), 15, 2.4, "계단", "임시"),
        ]
    for i, k in enumerate((1, 4, 7, 10), start=1):
        seats.append({"구역ID": f"Z-F-{i}", "층": 1, "좌석수": 200, "플로어여부": "Y", "판매여부": "Y"})
        exits.append({"출입구ID": f"T-{i}", "종류": "플로어 터널", "층": 1, "폭_m": 4.0, "연결구역": f"Z-F-{i}"})
        links += [(f"Z-F-{i}", f"T-{i}", 30, 4.0, "평지", "임시"), (f"T-{i}", c(k), 10, 4.0, "계단", "임시")]

    def write(name, rows, fields):
        with (OUT_DIR / name).open("w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=fields)
            w.writeheader()
            w.writerows(rows)

    write("seats.csv", seats, ["구역ID", "층", "좌석수", "플로어여부", "판매여부"])
    write("exits.csv", exits, ["출입구ID", "종류", "층", "폭_m", "연결구역"])
    write(
        "links.csv",
        [{"출발점": a, "도착점": b, "길이_m": l, "폭_m": w, "종류": t, "메모": m} for a, b, l, w, t, m in links],
        ["출발점", "도착점", "길이_m", "폭_m", "종류", "메모"],
    )
    params = {
        "_설명": "기준값은 설계서 4장의 기본값. 데이터 입력값 담당이 출처를 확인하면 여기만 고칩니다.",
        "dt_s": 5,
        "specific_flow": {"평지": 1.3, "문": 1.3, "계단": 1.0},
        "boundary_m": 0.15,
        "speed_mps": {"평지": 1.0, "문": 1.0, "계단": 0.7},
        "premove_min": [0, 10],
        "민감도_문_폭_m": [2.35, 2.0, 1.8],
        "scenarios": {
            "S0": {"설명": "기본: 가까운 게이트(같은 거리면 나눠 감), 종료 후 0~10분에 고르게 출발"},
            "S1": {"설명": "게이트 1곳 폐쇄: 2-1문(서쪽) 방풍실 3곳 폐쇄", "닫는_문": ["E-1", "E-2", "E-3"]},
            "S2": {"설명": "시차 퇴장: 2층·플로어 먼저, 3층은 3분 뒤 출발", "구역_출발_지연_분": {"Z-3": 3}},
            "T4": {"설명": "손계산 시험 T4와 같은 조건: 동시 출발", "동시_출발": True},
        },
    }
    (OUT_DIR / "params.json").write_text(json.dumps(params, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"임시 입력 파일을 만들었습니다: {OUT_DIR}")


if __name__ == "__main__":
    main()
