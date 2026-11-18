"""실제 좌석 수로 모델 입력(data/processed/real/)을 만듭니다.

원본: data/raw/seats_exits_v1/ (데이터 입력값 담당 이승원, 2026-11-18). 원본 CSV는 고치지 않습니다.

확인된 값 (원본 그대로)
- 좌석 수: S01~S22(2층), S23~S52(3층), 장애인석 82(2층), BOX 121(3층) → 합계 14,151
- 외부 문: 방풍실 N207~N215 = E-1~E-9 (게이트 묶음 동일, id_map.csv)
- 관중석 출입구 후보 P2-C01~13, 3층 계단 S3-01~27의 도면 위치(pt 좌표)

가정값 (원본에 없음, 기관 확인 전까지 '가정'으로 표시)
- [가정 A] 외부 문 폭 2.35m: 실명표의 '2,350'이 문 폭인지 확인되지 않음 → 시나리오 W180·W200으로 민감도 확인
- [가정 B] 구역별 퇴장 경로 미확정 → 2층 좌석은 관중석 출입구 13곳에, 3층 좌석은 하부 연결이 확인되지 않은
  S3-14~16을 뺀 계단 24곳에 똑같이 나눔. (원본 README: '인접좌석' 열로 자동 경로를 만들지 말 것)
- [가정 C] 출입구·계단 폭 미확정 → 임시 데이터와 같은 값(관중석 출입구 2.4m, 계단 2.4m)
- [가정 D] 복도·게이트 길이와 폭은 임시 데이터와 같은 추정값 (복도 반지름 48m, 한 구간 25m, 폭 5m)
- [제외] 플로어 인원(행사별 자료 없음)과 1층 게이트·N101 신설피난통로는 v1에서 뺌

실행: python3 -m model.make_real
"""

import csv
import json
import math
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RAW = ROOT / "data" / "raw" / "seats_exits_v1"
OUT_DIR = ROOT / "data" / "processed" / "real"

CORRIDOR_R_M = 48.0
CORRIDOR_SEG_M = 25.0
CORRIDOR_W_M = 5.0
DOOR_W_M = 2.35  # [가정 A]
PORTAL_W_M = 2.4  # [가정 C]
STAIR_W_M = 2.4  # [가정 C]
UNCONFIRMED_STAIRS = {"S3-14", "S3-15", "S3-16"}  # 원본: 하부 미확인
GATES = {"G-2-1": ("C-2-11", (1, 2, 3)), "G-2-2": ("C-2-01", (4, 5, 6)), "G-2-3": ("C-2-03", (7, 8, 9))}
DOOR_IDS = {f"N{206 + n}": f"E-{n}" for n in range(1, 10)}  # N207 → E-1 ...


def read_csv(path: Path) -> list[dict]:
    with path.open(encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def fit_center(points: list[tuple[float, float]]) -> tuple[float, float]:
    """원 위의 점들로 중심을 구합니다 (최소제곱, Kasa 방법)."""
    n = len(points)
    sx = sum(x for x, _ in points); sy = sum(y for _, y in points)
    sxx = sum(x * x for x, _ in points); syy = sum(y * y for _, y in points); sxy = sum(x * y for x, y in points)
    sz = [x * x + y * y for x, y in points]
    b1 = sum(z * x for z, (x, _) in zip(sz, points)); b2 = sum(z * y for z, (_, y) in zip(sz, points)); b3 = sum(sz)
    # [sxx sxy sx; sxy syy sy; sx sy n] [D E F]^T = [b1 b2 b3]
    a = [[sxx, sxy, sx, b1], [sxy, syy, sy, b2], [sx, sy, n, b3]]
    for i in range(3):
        p = max(range(i, 3), key=lambda r: abs(a[r][i])); a[i], a[p] = a[p], a[i]
        for r in range(3):
            if r != i:
                f = a[r][i] / a[i][i]
                a[r] = [v - f * w for v, w in zip(a[r], a[i])]
    d, e = a[0][3] / a[0][0], a[1][3] / a[1][1]
    return d / 2, e / 2


def bearing(x: float, y: float, c: tuple[float, float]) -> float:
    """도면 pt 좌표(아래쪽이 +y) → 북쪽 0도·시계 방향 각도."""
    return math.degrees(math.atan2(x - c[0], -(y - c[1]))) % 360


def nearest_corridor(deg: float) -> tuple[str, float]:
    """가장 가까운 복도 점 C-2-k (k-1)*30도와 호 길이(m)."""
    k = round(deg / 30) % 12
    diff = abs((deg - k * 30 + 180) % 360 - 180)
    return f"C-2-{k + 1:02d}", CORRIDOR_R_M * math.radians(diff)


def split(total: int, n: int) -> list[int]:
    """total을 n곳에 정수로 고르게 나눔 (나머지는 앞에서부터 1명씩)."""
    q, r = divmod(total, n)
    return [q + (1 if i < r else 0) for i in range(n)]


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    seats_raw = read_csv(RAW / "seats.csv")
    evid = {r["출입구ID"]: (float(r["위치x_pt"]), float(r["위치y_pt"])) for r in read_csv(RAW / "exits_evidence.csv")}

    floor2 = sum(int(r["좌석 수"]) for r in seats_raw if r["층"] == "2" and r["좌석 수"])
    floor3 = sum(int(r["좌석 수"]) for r in seats_raw if r["층"] == "3" and r["좌석 수"])

    # 각도: 2층 도면 좌표는 관중석 출입구 13곳, 3층 도면 좌표는 계단 27곳으로 중심을 맞춤
    portals = sorted(k for k in evid if k.startswith("P2-C"))
    stairs3 = sorted(k for k in evid if k.startswith("S3-"))
    c2 = fit_center([evid[k] for k in portals])
    c3 = fit_center([evid[k] for k in stairs3])
    stairs_used = [s for s in stairs3 if s not in UNCONFIRMED_STAIRS]

    links, zones, idmap = [], [], []
    c = lambda k: f"C-2-{k:02d}"  # noqa: E731
    for k in range(1, 13):
        links.append((c(k), c(k % 12 + 1), CORRIDOR_SEG_M, CORRIDOR_W_M, "평지", "[가정 D] 복도 구간"))
    layout = {"_설명": "외부 문·게이트 각도(북쪽 0도·시계 방향). 이승원 exits_evidence.csv 좌표로 계산.", "gates": {}, "doors": {}}
    for gate, (seg, doors) in GATES.items():
        links.append((seg, gate, 22.0, 8.0, "평지", "[가정 D] 복도→게이트 홀"))
        angles = []
        for n in doors:
            nid = f"N{206 + n}"
            deg = bearing(*evid[nid], c2)
            angles.append(deg)
            layout["doors"][f"E-{n}"] = round(deg)
            links.append((gate, f"E-{n}", 5.0, 3.0, "평지", "[가정 D]"))
            links.append((f"E-{n}", "OUT", 3.0, DOOR_W_M, "문", f"{nid} 방풍실. [가정 A] 폭 2.35m(실명표 2,350, 문 폭 미확인)"))
            idmap.append({"모델ID": f"E-{n}", "원본ID": nid, "종류": "외부 문(방풍실)", "각도_도": round(deg), "붙는_복도": seg, "확인": "위치 확인 / 폭 미확인"})
        layout["gates"][f"{gate[2:]}문".replace("G-", "")] = round(angles[1])

    for p, n_seats in zip(portals, split(floor2, len(portals))):
        deg = bearing(*evid[p], c2)
        seg, arc = nearest_corridor(deg)
        z = f"Z2-{p}"
        zones.append({"구역ID": z, "층": 2, "좌석수": n_seats, "플로어여부": "N", "판매여부": "Y"})
        links.append((z, p, 15.0, PORTAL_W_M, "평지", "[가정 B·C] 2층 좌석 → 관중석 출입구"))
        links.append((p, seg, round(5.0 + arc, 1), PORTAL_W_M, "평지", "출입구 위치는 도면 좌표, 거리는 복도 반지름 48m 기준"))
        idmap.append({"모델ID": p, "원본ID": p, "종류": "관중석 출입구 후보", "각도_도": round(deg), "붙는_복도": seg, "확인": "위치 후보 / 폭·좌석 연결 미확인"})

    stair_seats = dict(zip(stairs_used, split(floor3, len(stairs_used))))
    for s in stairs3:
        deg = bearing(*evid[s], c3)
        seg, arc = nearest_corridor(deg)
        used = s in stairs_used
        idmap.append({"모델ID": s if used else "-", "원본ID": s, "종류": "3층 계단", "각도_도": round(deg), "붙는_복도": seg if used else "-",
                      "확인": "하부 연결 추정" if used else "하부 미확인 → v1에서 뺌"})
        if not used:
            continue
        z = f"Z3-{s}"
        zones.append({"구역ID": z, "층": 3, "좌석수": stair_seats[s], "플로어여부": "N", "판매여부": "Y"})
        links.append((z, s, 15.0, STAIR_W_M, "평지", "[가정 B·C] 3층 좌석 → 계단 입구"))
        links.append((s, seg, round(15.0 + arc, 1), STAIR_W_M, "계단", "[가정 C] 3층→2층 복도 계단, 층고 기준 15m"))

    def write(name, rows, fields):
        with (OUT_DIR / name).open("w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=fields)
            w.writeheader()
            w.writerows(rows)

    write("seats.csv", zones, ["구역ID", "층", "좌석수", "플로어여부", "판매여부"])
    write("links.csv", [{"출발점": a, "도착점": b, "길이_m": l, "폭_m": w, "종류": t, "메모": m} for a, b, l, w, t, m in links],
          ["출발점", "도착점", "길이_m", "폭_m", "종류", "메모"])
    write("id_map.csv", idmap, ["모델ID", "원본ID", "종류", "각도_도", "붙는_복도", "확인"])
    (OUT_DIR / "layout.json").write_text(json.dumps(layout, ensure_ascii=False, indent=2), encoding="utf-8")
    params = {
        "_설명": "실제 좌석 수(14,151석, 플로어 제외) + 가정 경로. 가정 A~D는 model/make_real.py 맨 위 설명 참고.",
        "dt_s": 5,
        "specific_flow": {"평지": 1.3, "문": 1.3, "계단": 1.0},
        "boundary_m": 0.15,
        "speed_mps": {"평지": 1.0, "문": 1.0, "계단": 0.7},
        "premove_min": [0, 10],
        "민감도_문_폭_m": [2.35, 2.0, 1.8],
        "scenarios": {
            "S0": {"설명": "기본: 모든 문 개방, 가까운 게이트로 퇴장 (종료 후 0~10분에 고르게 출발)"},
            "S1": {"설명": "게이트 1곳 폐쇄: 2-1문(서쪽) 방풍실 3곳 폐쇄", "닫는_문": ["E-1", "E-2", "E-3"]},
            "S2": {"설명": "시차 퇴장: 2층 먼저, 3층은 3분 뒤 출발", "구역_출발_지연_분": {"Z3": 3}},
            "W200": {"설명": "민감도(S0 조건): 외부 문 폭 2.0m", "문_폭_m": 2.0},
            "W180": {"설명": "민감도(S0 조건): 외부 문 폭 1.8m", "문_폭_m": 1.8},
            "T4": {"설명": "동시 출발 (손계산 비교용)", "동시_출발": True},
        },
    }
    (OUT_DIR / "params.json").write_text(json.dumps(params, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"2층 {floor2}석 → 출입구 {len(portals)}곳, 3층 {floor3}석 → 계단 {len(stairs_used)}곳, 합계 {floor2 + floor3}석")
    print(f"문 각도: {layout['doors']}")
    print(f"저장: {OUT_DIR}")


if __name__ == "__main__":
    main()
