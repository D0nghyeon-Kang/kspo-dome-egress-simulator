"""실제 좌석 수로 모델 입력(data/processed/real/)을 만듭니다.

원본: data/raw/seats_exits_v1/ (데이터 입력값 담당 이승원, 2026-11-18). 원본 CSV는 고치지 않습니다.

확인된 값 (원본 그대로)
- 좌석 수: S01~S22(2층), S23~S52(3층), 장애인석 82(2층), BOX 121(3층) → 합계 14,151
- 외부 문: 방풍실 N207~N215 = E-1~E-9 (게이트 묶음 동일, id_map.csv)
- 관중석 출입구 후보 P2-C01~13, 3층 계단 S3-01~27의 도면 위치(pt 좌표)

가정값 (원본에 없음, 기관 확인 전까지 '가정'으로 표시)
- [가정 A] 외부 문 폭 2.35m: 실명표의 '2,350'이 문 폭인지 확인되지 않음 → 시나리오 W180·W200으로 민감도 확인
- [판독 추정] 구역 → 출입구·계단 배정: data/raw/data_inputs_v2/zone_exit_links.csv (이승원, 11/19).
  좌석배치도 구역 경계 각도로 가장 가까운 관중석 출입구(2층)·계단(3층)에 비율대로 나눔. 도면 판독 추정이며 실제 동선은 미확인.
  (이 파일이 없으면 [가정 B]: 2층은 출입구 13곳, 3층은 S3-14~16을 뺀 계단 24곳에 똑같이 나눔)
- [가정 E] 장애인석 82석은 인접 출입구 후보 3곳에, BOX 121석은 가장 가까운 계단 2곳에 나눔
- [가정 C] 출입구·계단 폭 미확정 → 임시 데이터와 같은 값(관중석 출입구 2.4m, 계단 2.4m)
- [가정 D] 복도·게이트 길이와 폭은 임시 데이터와 같은 추정값 (복도 반지름 48m, 한 구간 25m, 폭 5m)
- [가정 F] 플로어(1층)는 공연마다 까는 의자석이라 seats.csv에 넣지 않고 시나리오의 '플로어'로 넣음.
  플로어는 한 점에 모으지 않고, 블록 위치에서 둘레 계단실까지의 거리로 길을 고름(아래 FLOOR_EXIT_ROUTES 설명).
  블록 → 플로어 출구 통로는 model/egress.py FLOOR_AISLE_M.
  블록 배치가 없는 조건에서 플로어 인원만 직접 넣으면(플로어_인원) 2-1문·2-3문 게이트 홀로 절반씩, 경로 60m·폭 4.8m 계단으로 가정(플로어_기본경로)
- [공연별] 로이킴 좌석 배치(플로어 F1~F8, 예매 1F 12열 이상, 예매 2F)는 아래 ROYKIM_* 참고. 조용필 좌석 배치(플로어 A~J, 예매 1층 1~15구역, 예매 2층 24~43구역, 합계 10,951석)는
  data/raw/cho_yongpil_seats/seat_sections.csv(예매 화면 캡처에서 센 값)를 읽음. 아래 CHO_* 참고
- [가정 G] 1층 문(1-1·1-2·1-3문)과 1층↔2층 계단실: 위치는 1·2층 평면도, 문짝 수·폭·통로 길이는 가정. 아래 GATES_1F 설명 참고
- [제외] N101 신설피난통로와 공연차량진입구는 넣지 않음(비상·차량용)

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


def radius_m(x: float, y: float, c: tuple[float, float]) -> float:
    """도면 pt 좌표 → 건물 중심에서의 거리(m). 흐름 그림에서 위치를 잡는 데 씁니다."""
    return round(math.hypot(x - c[0], y - c[1]) * M_PER_PT, 1)


def nearest_corridor(deg: float) -> tuple[str, float]:
    """가장 가까운 복도 점 C-2-k (k-1)*30도와 호 길이(m)."""
    k = round(deg / 30) % 12
    diff = abs((deg - k * 30 + 180) % 360 - 180)
    return f"C-2-{k + 1:02d}", CORRIDOR_R_M * math.radians(diff)


def split(total: int, n: int) -> list[int]:
    """total을 n곳에 정수로 고르게 나눔 (나머지는 앞에서부터 1명씩)."""
    q, r = divmod(total, n)
    return [q + (1 if i < r else 0) for i in range(n)]


# 출구는 층마다 따로 있습니다(1·2·3층 평면도, 한국체육산업개발 누리집).
#   1층(플로어 높이): 1-1문(남쪽, 방위 180°), 1-2문(남서쪽 237°), 1-3문(남동쪽 123°)
#   2층(관람석 높이): 2-1문(서쪽 286°), 2-2문(북쪽 0°), 2-3문(동쪽 74°) — 방풍실 3곳씩
#   3층: 밖으로 바로 나가는 문 없음 → 계단으로 2층 복도에 내려와 나감
# 층 사이는 1층↔2층 계단실 6곳(S21-01~06)으로 이어집니다.
# [가정 G] 1층 문의 문짝 수는 도면의 문 묶음 수(1-1문 3, 1-2문 2, 1-3문 2), 폭은 2층 방풍실과 같은 2.35m로 둡니다.
#          플로어에서 1층 문까지의 통로(길이 45~50m, 폭 4m)와 계단실(폭 4.8m = 2.4m 계단 2곳)도 도면에서 폭을 읽지 못한 가정값입니다.
GATES_1F = {"G-1-1": (180, (10, 11, 12)), "G-1-2": (237, (13, 14)), "G-1-3": (123, (15, 16))}  # 게이트 홀: (방위각, 외부 문 번호)
GATE_1F_R_M = 66.0  # 1층 문도 바깥벽에 있음(2층 방풍실과 같은 거리)
# 플로어는 넓게 트인 공간이라 한 점에 모으지 않습니다. 객석 뒤쪽에 1층↔2층 계단실 6곳(S21-01~06)이 있고, 플로어에서는
# 객석 덩어리 사이 모서리 통로로 나가 그 계단실에 닿습니다(아래 floor_passage). 블록마다 자기 위치에서 각 통로 입구까지의 거리에
# 통로 길이를 더해(model/egress.py show_layout) 가장 가까운 길로 나갑니다.
# 계단실에서는 1층 복도로 1층 문에 가거나, 계단으로 2층에 올라가 2층 문으로 나갑니다. 2·3층 관객도 같은 계단실로 1층에 내려올 수 있습니다.
# 계단실 → 갈 수 있는 곳: (도착점, 종류, 길이 m, 폭 m). 도착점이 복도(C-2-xx)나 2층 게이트 홀이면 계단으로 2층에 올라가는 길.
FLOOR_EXIT_ROUTES = {
    "S21-01": [("G-2-3", "계단", 20.0, 4.8), ("G-1-3", "평지", 52.0, 3.0)],
    "S21-02": [("G-1-3", "평지", 8.0, 4.0), ("C-2-05", "계단", 12.0, 4.8)],
    "S21-03": [("G-1-1", "평지", 8.0, 4.0), ("C-2-07", "계단", 12.0, 4.8)],
    "S21-04": [("G-1-1", "평지", 8.0, 4.0), ("C-2-07", "계단", 12.0, 4.8)],
    "S21-05": [("G-1-2", "평지", 8.0, 4.0), ("C-2-09", "계단", 12.0, 4.8)],
    "S21-06": [("G-2-1", "계단", 20.0, 4.8), ("G-1-2", "평지", 52.0, 3.0)],
}
FLOOR_EDGE_M = 24.0  # 플로어 가장자리까지의 거리(평면도·3D 모델에서 잰 값)
FLOOR_TUNNEL_M = 28.0  # 플로어 가장자리에서 계단실까지의 기본 길이(floor_passages가 없는 자료에서만 씀)
# 플로어에서 나가는 길은 2층 객석 네 덩어리(북·동·남·서) 사이 모서리 네 곳의 통로입니다(객석을 뚫고 지나가는 길은 없음).
# 방위각은 평면도 그림에서 객석이 끊기는 곳을 잰 값(web/flow.js LOWER_GROUPS의 빈틈과 같음): 북동·남동·남서·북서.
FLOOR_PASSAGE_DEG = [52.75, 120.0, 240.75, 306.5]
PASSAGE_TOP_M = 43.2  # 모서리 통로의 끝 = 객석 뒤 가로 통로 안쪽(도면 361px)
BACK_WALK_M = 46.4  # 통로 끝에서 계단실 방위까지 객석 뒤로 돌아갈 때의 반지름(도면 388px)


def floor_passage(deg: float, r_m: float) -> dict:
    """계단실(방위 deg, 중심에서 r_m) 하나에 대해, 플로어 가장자리에서 그 계단실까지 가는 길.

    가장 가까운 모서리 통로의 입구(플로어 가장자리) → 통로 끝 → (방위가 10도 넘게 다르면 객석 뒤를 따라 돌아서) → 계단실.
    반환: {"방위": 통로 방위, "길": [[동쪽 m, 북쪽 m], ...], "길이_m": 길의 전체 길이}. [가정 G] 통로와 계단실의 연결은 도면 미확인.
    """
    gap = min(FLOOR_PASSAGE_DEG, key=lambda g: abs((g - deg + 180) % 360 - 180))
    turn = (deg - gap + 180) % 360 - 180
    n = max(1, math.ceil(abs(turn) / 10))
    polar_pts = [(gap, FLOOR_EDGE_M), (gap, PASSAGE_TOP_M)] + [(gap + turn * i / n, BACK_WALK_M) for i in range(1, n)] + [(deg, r_m)]
    pts = [[round(r * math.sin(math.radians(b)), 2), round(r * math.cos(math.radians(b)), 2)] for b, r in polar_pts]
    length = sum(math.dist(a, b) for a, b in zip(pts, pts[1:]))
    return {"방위": gap, "길": pts, "길이_m": round(length, 1)}
STAGE_SOUTH_CLOSED = ["E-10", "E-11", "E-12"]  # 무대를 남쪽에 세우는 공연에서는 무대 바로 뒤의 1-1문을 관객이 쓰지 않음
M_PER_PT = 0.2525  # 도면 pt → m. 외부 문 9곳의 반지름(도면 평균 260pt)을 평면도 그림·3D 모델의 65.6m에 맞춘 값

# 로이킴 11/20~22 좌석 배치. 예매처(NOL) 좌석 선택 화면 캡처에서 센 값입니다(2026-11-25, 정의석).
ROYKIM_EXCLUDED = (
    [f"S{n}" for n in range(16, 24)] + [f"S{n}" for n in range(44, 53)]  # 무대 뒤: 좌석도에 없음
    + ["S24", "S43"]  # 좌석도에서 회색(미판매)
    + ["BOX"]  # 좌석도에 없음
)
# 플로어 F1~F8 의자석 2,040석. F2·F3·F4·F6·F7·F8은 좌석을 셌고, F1·F5는 반대편 블록과 대칭으로 봤습니다.
# 블록 위치(건물 중심에서 동쪽·북쪽 m)는 예매처 좌석도의 배치를 그대로 옮긴 것입니다: 무대(남쪽) 쪽 줄이 F1~F4,
# 뒤쪽 줄이 F5~F8이고 F1·F5가 동쪽 끝입니다(공식 입장 안내의 FLOOR 1·2·5·6 → 동쪽 2-3문과 같은 방향).
# 블록 크기(동서 7.6m × 남북 10.0m, 사이 통로 0.6m)는 좌석도 그림의 블록 비율입니다. 여덟 블록이 같은 크기로 4열 2줄로 붙어 있고,
# 네 귀퉁이 블록(F1·F4·F5·F8)은 바깥쪽 모서리가 비스듬히 깎여 있으며, 한가운데에는 하트 모양 돌출 무대가 있습니다.
# 계산할 때 블록을 3×3 칸으로 나눠 칸마다 거리를 잽니다(깎인 모서리와 돌출 무대는 그림에만 반영).
# 무대가 남쪽이라 남쪽 계단실 2곳(S21-03·04, 무대 뒤)은 플로어 관객이 쓰지 않는 것으로 뒀습니다.
ROYKIM_FLOOR = {
    "F1": (284, (12.3, -5.3)), "F2": (237, (4.1, -5.3)), "F3": (237, (-4.1, -5.3)), "F4": (284, (-12.3, -5.3)),
    "F5": (165, (12.3, 5.3)), "F6": (334, (4.1, 5.3)), "F7": (334, (-4.1, 5.3)), "F8": (165, (-12.3, 5.3)),
}
ROYKIM_FLOOR_SIZE_M = [7.6, 10.0]  # 블록 크기(동서, 남북)
ROYKIM_FLOOR_CUT = {"F1": "남동", "F4": "남서", "F5": "북동", "F8": "북서"}  # 비스듬히 깎인 모서리(그림용)
# 예매 1F(건축 2층, S01~S15)는 좌석도에 12열부터만 있습니다(1~11열 없음). 8구역 146석(12~20열), 2구역 168석(12~22열)은 센 값이고
# 나머지 구역은 열 수에 맞춰 보간했습니다. 합계 2,454석.
ROYKIM_LOWER = {
    **{f"S{n:02d}": 168 for n in (1, 2, 3, 13, 14, 15)},
    **{f"S{n:02d}": 165 for n in (4, 5, 11, 12)},
    **{f"S{n:02d}": 160 for n in (6, 7, 9, 10)},
    "S08": 146,
}
ROYKIM_LAYOUT = {
    "제외_구역": ROYKIM_EXCLUDED,
    "닫는_문": STAGE_SOUTH_CLOSED,
    "플로어": {
        block: {"좌석": seats, "위치": list(pos), "크기": ROYKIM_FLOOR_SIZE_M, **({"깎은_모서리": ROYKIM_FLOOR_CUT[block]} if block in ROYKIM_FLOOR_CUT else {})}
        for block, (seats, pos) in ROYKIM_FLOOR.items()
    },
    "플로어_무대": "하트",  # 한가운데 하트 모양 돌출 무대(그림용)
    "플로어_출구": ["S21-01", "S21-02", "S21-05", "S21-06"],
    "구역_인원": dict(sorted(ROYKIM_LOWER.items())),
    "관객_수": 8000,
}
# 조용필 11/27~29 좌석 배치. 예매 화면 캡처(2026-11-25 15:11~15:15, 정의석)에서 좌석 칸을 센 값이며
# 구역별 좌석 수는 data/raw/cho_yongpil_seats/seat_sections.csv에서 읽습니다(45개 구역 10,951석 = 플로어 A~J 2,116 +
# 예매 1층 1~15구역 4,154 + 예매 2층 24~43구역 4,681). 무대 뒤 S16~S23·S44~S52와, 캡처·안내도에 없는 BOX는 0명.
# 휠체어석은 캡처에는 없지만 공식 좌석 안내도(official_seat_guide.png)의 예매 1층 5~11구역 뒤에 있어, 도면의 장애인석 82석을
# 만석으로 넣습니다(판매 수·동반석 포함 여부 미확인). 합계 11,033명.
# 11/25 예매 화면에서 3회 모두 매진을 확인해(정의석, 11/26 공유) 회색 좌석 전부를 판매로 봅니다. 노쇼 등 실입장 인원은
# 미확인입니다(기록: data/raw/cho_yongpil_seats/notion_기록.md). 시나리오 입력_근거 문구는 고정 예측의 입력 지문에
# 들어가므로 공연 전에는 바꾸지 않습니다(바꾸면 validation/predictions/조용필.json과 지문이 달라짐).
CHO_SEATS = ROOT / "data" / "raw" / "cho_yongpil_seats" / "seat_sections.csv"
CHO_EXCLUDED = [f"S{n}" for n in range(16, 24)] + [f"S{n}" for n in range(44, 53)] + ["BOX"]
# 플로어 블록 위치·크기·모양 [가정]: 공식 좌석 안내도(예매 페이지 '좌석 안내' 그림, 2026-11-25 확인,
# data/raw/cho_yongpil_seats/official_seat_guide.png)의 모양을 옮긴 것입니다.
# 무대(남쪽) 쪽 줄이 A~E, 뒤쪽 줄이 F~J이고 A·F가 동쪽 끝(예매 1층 15구역 쪽)입니다. 열 개 블록의 폭이 같고, 앞줄은 길이가 같으며,
# 뒷줄은 F·J가 짧고 H가 가장 깁니다. A·E는 바깥쪽 변이 가운데로 볼록하게 두 번 꺾이고, F·J는 바깥쪽 뒤 모서리가 크게, G·I는 조금 깎여 있습니다.
# 크기는 앞줄 16열 × 열 간격 0.85m = 13.6m를 기준으로 그림의 비율을 곱했습니다(블록 폭 7.4m, 블록 사이 0.75m). 실측이 아닙니다.
# 캡처에서 센 열 수는 G·I 18열, H 17열로 그림(H가 더 김)과 한 열쯤 다르지만, 그림은 개략도라 모양은 그림을 따랐습니다.
# 블록 → (중심의 동쪽·북쪽 m, 동서·남북 크기 m, 깎은 모서리 {모서리: [동서 m, 남북 m]}). 모서리 이름은 방위(남 = 무대 쪽)
CHO_FLOOR_BLOCKS = {
    "A": ((16.3, -7.2), (7.4, 13.6), {"남동": [2.7, 7.9], "북동": [1.5, 5.7]}),
    "B": ((8.15, -7.2), (7.4, 13.6), None), "C": ((0.0, -7.2), (7.4, 13.6), None), "D": ((-8.15, -7.2), (7.4, 13.6), None),
    "E": ((-16.3, -7.2), (7.4, 13.6), {"남서": [2.7, 7.9], "북서": [1.5, 5.7]}),
    "F": ((16.3, 5.3), (7.4, 9.8), {"북동": [4.7, 7.0]}), "G": ((8.15, 6.35), (7.4, 11.9), {"북동": [1.6, 2.6]}),
    "H": ((0.0, 7.65), (7.4, 14.5), None),
    "I": ((-8.15, 6.35), (7.4, 11.9), {"북서": [1.6, 2.6]}), "J": ((-16.3, 5.3), (7.4, 9.8), {"북서": [4.7, 7.0]}),
}


def cho_layout() -> dict:
    """조용필 공연 배치(시나리오 C1127·R1127 공통 부분)."""
    rows = read_csv(CHO_SEATS)
    wheelchair = next(int(r["좌석 수"]) for r in read_csv(RAW / "seats.csv") if r["구역ID"] == "ACCESSIBLE")  # 도면의 장애인석 수
    floor = {r["구역ID"].split("-", 1)[1]: int(r["캡처좌석수"]) for r in rows if r["구역ID"].startswith("FL-")}
    stands = {r["구역ID"]: int(r["캡처좌석수"]) for r in rows if not r["구역ID"].startswith("FL-")}
    if set(floor) != set(CHO_FLOOR_BLOCKS):
        raise ValueError(f"조용필 플로어 블록이 좌석 자료와 다릅니다: {sorted(floor)}")
    return {
        "제외_구역": CHO_EXCLUDED,
        "닫는_문": STAGE_SOUTH_CLOSED,
        "플로어": {
            block: {"좌석": floor[block], "위치": list(pos), "크기": list(size), **({"깎은_모서리": cut} if cut else {})}
            for block, (pos, size, cut) in CHO_FLOOR_BLOCKS.items()
        },
        "플로어_출구": ["S21-01", "S21-02", "S21-05", "S21-06"],
        "구역_인원": {**dict(sorted(stands.items())), "ACC": wheelchair},
        "관객_수": sum(floor.values()) + sum(stands.values()) + wheelchair,
    }


CHO_LAYOUT_NOTE = (
    "예매 화면 캡처(2026-11-25)의 좌석 10,951칸과 휠체어석 82석을 모두 판매·입장으로 본 11,033명(만석 가정, 실입장 미확인) = 플로어 A~J 2,116 + "
    "예매 1층 1~15구역 4,154 + 예매 2층 24~43구역 4,681 + 휠체어석 82(공식 좌석 안내도에 있음, 좌석 수는 도면 기준이고 판매 수 미확인). "
    "무대 뒤 S16~S23·S44~S52와 BOX는 0명. "
    "캡처 회차 미상이라 3회 모두 같다고 봄. 플로어 블록 위치와 게이트로 가는 경로는 가정"
)
# 정체 모델(선택형 계산, model/egress.py simulate의 '정체_모델'). 기존 시나리오는 그대로 두고 J로 시작하는 시나리오에만 씁니다.
# 생각: 관객은 공연이 끝나고 몇 분 안에 일어나고(0~5분), 건물 안에서는 좌석 통로·계단·복도·문에서 밀리며, 역 쪽 문으로 쏠린다.
# 문을 나선 뒤에도 공원 안에 한동안 머문다(걷기·대기). 아래 값은 모두 가정이고 도면·현장 확인 전입니다.
JAM_PREMOVE_MIN = [0, 5]  # 자리에서 일어나는 시간대
JAM_AISLE_PER_S = {"1": 3.1, "2": 0.8, "3": 0.75}  # 구역 하나에서 통로로 나오는 인원(명/초). 근거: data/raw/seat_dims_v1/README.md
#   2·3층: 구역마다 세로 통로가 가운데 한 곳(자리어때 좌석 배열), 폭 약 1.1m(사이버투어 사진 비교, 유효 0.8m).
#   2층은 줄마다 단차 20cm라 계단 1.0명/초/m → 0.8, 3층은 줄마다 45cm로 가팔라 0.94명/초/m → 0.75
#   플로어 블록: 폭 1.5m 평지 통로 2곳(유효 1.2m × 1.3 × 2, 가정)
JAM_DENSITY = 3.0  # 줄 선 사람의 밀도(명/㎡). 점으로 들어오는 선의 넓이 × 이 값까지 설 수 있고, 꽉 차면 앞 구간이 막힘
JAM_OUTSIDE_WEIGHT = 0.25  # 문을 고를 때 문 밖 도보 거리를 따지는 정도(0 = 건물 안 거리만, 1 = 문 밖 거리도 똑같이)
OUTSIDE_M_PER_MIN = 80.0  # 문 밖 도보 1분을 거리로 바꾸는 값(분속 80m)
JAM_PARK_DWELL_MIN = [5, 35]  # 문을 나선 뒤 공원을 벗어나기까지(분, 고르게). 로이킴 11/21·22의 공원 인구 감소에 맞춘 값이라 다른 공연에서는 검증 전


def jam_model() -> dict:
    """정체 모델 설정. 목적지별 비율과 문 밖 도보 시간은 web/data/outside.json(지하철 승차·주차 자료로 정한 값)을 씁니다."""
    outside = json.loads((ROOT / "web" / "data" / "outside.json").read_text(encoding="utf-8"))
    return {
        "좌석_통로_명_초": JAM_AISLE_PER_S, "대기_밀도_명_m2": JAM_DENSITY, "문밖_가중": JAM_OUTSIDE_WEIGHT,
        "목적지": [
            {"이름": d["id"], "비율": d["비율"], "문밖_m": {door: d["도보_분_게이트"][gate] * OUTSIDE_M_PER_MIN for door, gate in outside["문_게이트"].items()}}
            for d in outside["destinations"]
        ],
    }


JAM_NOTE = (
    "정체 모델: 관객이 종료 후 0~5분에 일어난다고 두고, 좌석 통로에서 나오는 속도 제한(구역당 2층 0.8명/초·3층 0.75명/초: 구역마다 통로 1곳, 폭 약 1.1m), "
    "대기 공간 제한(3명/㎡, 꽉 차면 앞 구간이 막힘), 목적지(역·주차장 등)에 따른 문 고르기(문 밖 거리의 25% 반영)를 계산. "
    "공원 인구와 비교할 때는 문을 나선 뒤 5~35분에 걸쳐 공원을 벗어난다고 봄. 값은 모두 가정이며 5~35분은 로이킴 두 회차에 맞춘 값"
)
ROYKIM_LAYOUT_NOTE = (
    "플로어 F1~F8 2,040석과 예매 1F(S01~S15) 12열 이상 2,454석을 채우고, 관객 약 8,000명(연합뉴스)의 나머지 3,506명을 "
    "예매 2F(S25~S42)와 장애인석에 좌석 수 비례로 나눔. 무대 뒤 S16~S23·S44~S52, 회색 S24·S43, BOX는 제외. "
    "무대 바로 뒤 1층 1-1문은 닫음. 플로어는 블록 위치에서 둘레 계단실 4곳까지의 거리로 나갈 길을 고름"
)

ZONE_LINKS = ROOT / "data" / "raw" / "data_inputs_v2" / "zone_exit_links.csv"
# 판독표에 배정이 없는 좌석의 가정 배정 [가정 E]
ACCESSIBLE_TO = ["P2-C13", "P2-C01", "P2-C02"]  # 판독표의 인접 출입구 후보에 똑같이 나눔
BOX_TO = {"S3-24": "BOX 1~4 (북서 약 280°~320°)", "S3-06": "BOX 5~8 (북동 약 40°~85°)"}  # 각 묶음 가운데에 가장 가까운 계단


def zone_assignments(seats_raw, portals, stairs_used, floor2, floor3):
    """(구역ID, 층, 좌석 수, 가는 곳, 메모) 목록.
    판독표(이승원 zone_exit_links.csv, 11/19)가 있으면 구역별로 나누고, 없으면 출입구·계단에 똑같이 나눕니다."""
    out = []
    if ZONE_LINKS.exists():
        seats = {r["구역ID"]: int(r["좌석 수"]) for r in seats_raw if r["좌석 수"]}
        by_zone: dict[str, list[dict]] = {}
        for r in read_csv(ZONE_LINKS):
            if r["배분좌석수"] and r["구역ID"].startswith("S"):
                by_zone.setdefault(r["구역ID"], []).append(r)
        for zone, rows in by_zone.items():
            # 비율대로 나누되 합이 구역 좌석 수와 정확히 같게 (큰 나머지부터 1석씩)
            total = seats[zone]
            raw = [total * float(r["배분비율"]) for r in rows]
            counts = [int(x) for x in raw]
            for i in sorted(range(len(rows)), key=lambda i: raw[i] - counts[i], reverse=True)[: total - sum(counts)]:
                counts[i] += 1
            for r, n in zip(rows, counts):
                fl, target = int(r["층"]), r["출입구ID"]
                if fl == 3 and target not in stairs_used:
                    raise ValueError(f"{zone}가 쓰지 않는 계단 {target}로 배정됨")
                out.append((f"Z{fl}-{zone}-{target}", fl, n, target, f"[판독 추정] {zone} 좌석의 {float(r['배분비율']):.0%} → {target} (좌석배치도 각도 기준)"))
        for target, n in zip(ACCESSIBLE_TO, split(seats["ACCESSIBLE"], len(ACCESSIBLE_TO))):
            out.append((f"Z2-ACC-{target}", 2, n, target, "[가정 E] 장애인석: 판독표의 인접 출입구 후보 3곳에 똑같이 나눔(휠체어 동선 미확인)"))
        for (target, label), n in zip(BOX_TO.items(), split(seats["BOX_ALL"], len(BOX_TO))):
            out.append((f"Z3-BOX-{target}", 3, n, target, f"[가정 E] {label} → 가장 가까운 계단 (전용 동선 미확인)"))
        assigned = sum(x[2] for x in out)
        if assigned != floor2 + floor3:
            raise ValueError(f"배정 좌석 {assigned} ≠ 좌석 수 {floor2 + floor3}")
        return out
    for p, n in zip(portals, split(floor2, len(portals))):
        out.append((f"Z2-{p}", 2, n, p, "[가정 B] 2층 좌석을 관중석 출입구 13곳에 똑같이 나눔"))
    for s, n in zip(stairs_used, split(floor3, len(stairs_used))):
        out.append((f"Z3-{s}", 3, n, s, "[가정 B] 3층 좌석을 계단 24곳에 똑같이 나눔"))
    return out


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
    layout = {"_설명": "외부 문·게이트 각도(북쪽 0도·시계 방향). 2층 문은 이승원 exits_evidence.csv 좌표, 1층 문(E-10~16)은 1층 평면도에서 읽은 값.", "gates": {}, "doors": {}, "floor_exits": {}}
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
            idmap.append({"모델ID": f"E-{n}", "원본ID": nid, "종류": "외부 문(방풍실)", "각도_도": round(deg), "반지름_m": radius_m(*evid[nid], c2), "붙는_복도": seg, "확인": "위치 확인 / 폭 미확인"})
        layout["gates"][f"{gate[2:]}문".replace("G-", "")] = round(angles[1])
    # 1층 외부 문: 게이트 홀에서 문짝마다 하나씩
    for gate, (deg, doors) in GATES_1F.items():
        name = f"{gate[2:]}문"
        layout["gates"][name] = deg
        for i, n in enumerate(doors):
            door_deg = (deg + (i - (len(doors) - 1) / 2) * 4) % 360
            layout["doors"][f"E-{n}"] = round(door_deg)
            links.append((gate, f"E-{n}", 5.0, 3.0, "평지", "[가정 D]"))
            links.append((f"E-{n}", "OUT", 3.0, DOOR_W_M, "문", f"1층 {name}. 위치는 1층 평면도, [가정 G] 문짝 수·폭 미확인"))
            idmap.append({"모델ID": f"E-{n}", "원본ID": name, "종류": "외부 문(1층)", "각도_도": round(door_deg), "반지름_m": GATE_1F_R_M, "붙는_복도": "-", "확인": "위치 확인(1층 평면도) / 문짝 수·폭 미확인"})
    # 플로어 둘레의 계단실: 1층 복도로 1층 문에 가거나 계단으로 2층에 올라감. 2·3층 관객이 1층으로 내려오는 길이기도 함
    floor_exits = {}
    for s in sorted(k for k in evid if k.startswith("S21-")):
        deg = bearing(*evid[s], c2)
        node = f"FX-{round(deg):03d}"
        floor_exits[s] = node
        # 플로어 출구 = 이 계단실로 이어지는 모서리 통로의 입구(플로어 가장자리). 블록에서 입구까지의 거리에 통로 길이를 더해 길을 고름
        layout.setdefault("floor_passages", {})[node] = floor_passage(deg, radius_m(*evid[s], c2))
        layout["floor_exits"][node] = [round(v, 1) for v in layout["floor_passages"][node]["길"][0]]
        for target, kind, length, width in FLOOR_EXIT_ROUTES[s]:
            where = f"1층 복도→{target[2:]}문" if target.startswith("G-1-") else f"계단으로 2층 {target[2:] + '문 게이트 홀' if target.startswith('G-') else '복도 ' + target}"
            links.append((node, target, length, width, kind, f"계단실 {s}(플로어 둘레)→{where}. 위치는 1·2층 평면도, [가정 G] 길이·폭 미확인"))
        idmap.append({"모델ID": node, "원본ID": s, "종류": "1층↔2층 계단실", "각도_도": round(deg), "반지름_m": radius_m(*evid[s], c2),
                      "붙는_복도": "-", "확인": "플로어 둘레 출구. " + ", ".join(f"{k} {tg}" for tg, k, _, _ in FLOOR_EXIT_ROUTES[s])})

    for p in portals:
        deg = bearing(*evid[p], c2)
        seg, arc = nearest_corridor(deg)
        links.append((p, seg, round(5.0 + arc, 1), PORTAL_W_M, "평지", "출입구 위치는 도면 좌표, 거리는 복도 반지름 48m 기준"))
        idmap.append({"모델ID": p, "원본ID": p, "종류": "관중석 출입구 후보", "각도_도": round(deg), "반지름_m": radius_m(*evid[p], c2), "붙는_복도": seg, "확인": "위치 후보 / 폭 미확인"})
    for s in stairs3:
        deg = bearing(*evid[s], c3)
        seg, arc = nearest_corridor(deg)
        used = s in stairs_used
        idmap.append({"모델ID": s if used else "-", "원본ID": s, "종류": "3층 계단", "각도_도": round(deg), "반지름_m": radius_m(*evid[s], c3), "붙는_복도": seg if used else "-",
                      "확인": "하부 연결 추정" if used else "하부 미확인 → 뺌"})
        if used:
            links.append((s, seg, round(15.0 + arc, 1), STAIR_W_M, "계단", "[가정 C] 3층→2층 복도 계단, 층고 기준 15m"))

    # 좌석 → 출입구·계단 배정
    for zid, fl, n, target, note in zone_assignments(seats_raw, portals, stairs_used, floor2, floor3):
        zones.append({"구역ID": zid, "층": fl, "좌석수": n, "플로어여부": "N", "판매여부": "Y"})
        links.append((zid, target, 15.0, PORTAL_W_M if fl == 2 else STAIR_W_M, "평지", note))

    def write(name, rows, fields):
        with (OUT_DIR / name).open("w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=fields)
            w.writeheader()
            w.writerows(rows)

    write("seats.csv", zones, ["구역ID", "층", "좌석수", "플로어여부", "판매여부"])
    write("links.csv", [{"출발점": a, "도착점": b, "길이_m": l, "폭_m": w, "종류": t, "메모": m} for a, b, l, w, t, m in links],
          ["출발점", "도착점", "길이_m", "폭_m", "종류", "메모"])
    write("id_map.csv", idmap, ["모델ID", "원본ID", "종류", "각도_도", "반지름_m", "붙는_복도", "확인"])
    (OUT_DIR / "layout.json").write_text(json.dumps(layout, ensure_ascii=False, indent=2), encoding="utf-8")
    cho = cho_layout()
    jam = jam_model()
    params = {
        "_설명": "실제 좌석 수(14,151석, 플로어는 공연별 시나리오) + 가정 경로. 가정 A~F는 model/make_real.py 맨 위 설명 참고.",
        "dt_s": 5,
        "specific_flow": {"평지": 1.3, "문": 1.3, "계단": 1.0},
        "boundary_m": 0.15,
        "speed_mps": {"평지": 1.0, "문": 1.0, "계단": 0.7},
        "premove_min": [0, 10],
        "민감도_문_폭_m": [2.35, 2.0, 1.8],
        # 플로어 블록에서 둘레 출구(계단실)까지: 출구별 플로어 가장자리 좌표(동쪽·북쪽 m)와 그 뒤 객석 아래 통로 길이
        "floor_exits": {floor_exits[s]: layout["floor_exits"][floor_exits[s]] for s in floor_exits},
        "floor_tunnel_m": FLOOR_TUNNEL_M,
        # 출구별로 플로어 가장자리(모서리 통로 입구)에서 계단실까지 가는 길과 그 길이. 흐름 그림도 이 길을 그린다
        "floor_passages": {floor_exits[s]: layout["floor_passages"][floor_exits[s]] for s in floor_exits},
        "플로어_기본경로": {
            "_설명": "[가정 F] 블록 배치 없이 플로어 인원만 넣었을 때 쓰는 경로. 로이킴 입장 안내대로 2-1문(서)·2-3문(동) 게이트 홀로 절반씩 나감. "
            "플로어→게이트 홀 경로(1층 통로·계단)는 길이 60m, 폭 4.8m(계단 2곳) 가정.",
            "구역": {"Z1-FL-W": "G-2-1", "Z1-FL-E": "G-2-3"},
            "길이_m": 60,
            "폭_m": 4.8,
            "종류": "계단",
        },
        "scenarios": {
            "S0": {"설명": "기본: 1·2층 문 모두 개방, 가까운 게이트로 퇴장 (종료 후 0~10분에 고르게 출발)"},
            "S1": {"설명": "게이트 1곳 폐쇄: 2-1문(서쪽) 방풍실 3곳 폐쇄", "닫는_문": ["E-1", "E-2", "E-3"]},
            "S2": {"설명": "구역별 시차 퇴장: 2층 먼저, 3층은 5분 뒤 출발", "구역_출발_지연_분": {"Z3": 5}},
            "S3": {"설명": f"무대·관객 변화: 로이킴 공연 배치. {ROYKIM_LAYOUT_NOTE}", **ROYKIM_LAYOUT},
            "W200": {"설명": "민감도(S0 조건): 외부 문 폭 2.0m", "문_폭_m": 2.0},
            "W180": {"설명": "민감도(S0 조건): 외부 문 폭 1.8m", "문_폭_m": 1.8},
            "Q092": {"설명": "민감도(S0 조건): 문 통과량 0.92명/초/m (경기장 관찰 평균, Gwynne 외 2009)", "문_통과량": 0.92},
            "R1120": {
                "설명": f"로이킴 11/20~22 실제 배치: {ROYKIM_LAYOUT_NOTE}",
                **ROYKIM_LAYOUT,
                "공연_프리셋": "로이킴 공연 배치 (11/20~22)",
                "premove_min": [0, 38],
                "입력_근거": "11/21·22 올림픽공원 인구 감소와 비교한 출발 범위 0~38분. 공원 밖 도보 5분을 가정했으며, 좌석에서 일어선 시각은 실측하지 않았다. "
                "플로어·예매 1F 좌석 수는 예매처 좌석 선택 화면에서 센 값이다(F1·F5는 반대편 블록과 대칭 가정, 예매 1F 일부 구역은 보간). 플로어에서 게이트로 가는 경로와 폭은 가정이다.",
            },
            "C1127": {
                "설명": f"조용필 11/27~29 배치: {CHO_LAYOUT_NOTE}",
                **cho,
                "공연_프리셋": "조용필 공연 배치 (11/27~29)",
                "입력_근거": f"{CHO_LAYOUT_NOTE}.",
            },
            "R1127": {
                "설명": "조용필 배치에 로이킴에서 정한 출발 범위 0~38분을 그대로 적용(다른 공연에도 맞는지 검증용)",
                **cho,
                "premove_min": [0, 38],
                "입력_근거": f"출발 범위는 로이킴 11/21·22 보정값을 그대로 썼다. {CHO_LAYOUT_NOTE}.",
            },
            "T4": {"설명": "동시 출발 (손계산 비교용)", "동시_출발": True},
            "J1120": {
                "설명": f"로이킴 배치 · {JAM_NOTE}", **ROYKIM_LAYOUT, "premove_min": JAM_PREMOVE_MIN,
                "정체_모델": jam, "공원_체류_분": JAM_PARK_DWELL_MIN, "입력_근거": JAM_NOTE + ".",
            },
            "J1127": {
                "설명": f"조용필 배치 · {JAM_NOTE}", **cho, "premove_min": JAM_PREMOVE_MIN,
                "정체_모델": jam, "공원_체류_분": JAM_PARK_DWELL_MIN, "입력_근거": JAM_NOTE + ".",
            },
        },
    }
    # 구역별 출구 배정(model/assign.py 결과)이 있으면 시나리오 S4로 넣음
    assign_path = OUT_DIR / "assignment.json"
    if assign_path.exists():
        a = json.loads(assign_path.read_text(encoding="utf-8"))
        moved = {k: a["배정"][k] for k in a["옮긴_구역"]}
        params["scenarios"]["S4"] = {
            "설명": f"구역별 출구 배정: {len(moved)}개 구역을 옆 게이트로 안내하고 모두 따른다고 계산(나머지는 가까운 게이트)",
            "구역_게이트": moved,
            "입력_근거": "model/assign.py가 구역 하나씩 옮겨 보며 가장 긴 대기를 줄인 결과. 원래보다 80m 이내로 더 걷는 게이트만, 전원 퇴장이 1분 넘게 늦어지지 않게.",
        }
    # 1층 문은 관객 퇴장에 실제로 여는지 확인되기 전까지 모든 시나리오에서 닫아 둡니다(화면의 출입문 선택에서 열 수 있음)
    low_doors = {f"E-{n}" for _, doors in GATES_1F.values() for n in doors}
    for sc in params["scenarios"].values():
        sc["닫는_문"] = sorted(set(sc.get("닫는_문", [])) | low_doors, key=lambda d: int(d[2:]))
    for sc in params["scenarios"].values():
        if "플로어_출구" in sc:
            sc["플로어_출구"] = [floor_exits[s] for s in sc["플로어_출구"]]
    (OUT_DIR / "params.json").write_text(json.dumps(params, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"2층 {floor2}석 → 출입구 {len(portals)}곳, 3층 {floor3}석 → 계단 {len(stairs_used)}곳, 합계 {floor2 + floor3}석")
    print(f"문 각도: {layout['doors']}")
    print(f"저장: {OUT_DIR}")


if __name__ == "__main__":
    main()
