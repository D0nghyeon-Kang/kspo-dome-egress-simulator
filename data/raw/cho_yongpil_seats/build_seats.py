"""조용필(KSPO DOME) 예매 화면 캡처 28장 → 시뮬레이션용 좌석 구조.

사용: python3 build_seats.py <캡처 폴더> <팀 저장소 폴더>
필요: Pillow. 원본 캡처와 팀 저장소는 읽기만 합니다.

- 캡처에는 좌석 번호가 없습니다. '순번'은 화면에서 왼쪽→오른쪽(측면 구역은 위→아래) 순서입니다.
- 예매 화면 1층/2층 = 건축 도면 2층/3층, 플로어 = 건축 1층. 모델은 건축 층을 씁니다.
"""
import csv, json, sys, unicodedata
from collections import Counter, defaultdict, deque
from pathlib import Path
from PIL import Image

HERE = Path(__file__).resolve().parent
SEAT = (18, 20)  # 모든 캡처에서 좌석 한 칸의 크기(px)

# 캡처 시각 → (방식, 구역 배치)
# front: 가로줄이 열 / side: 세로줄이 열 (asc=왼쪽이 1열, desc=오른쪽이 1열)
CAP = {
    "3.12.06": ("desc", [("S43", "all")]),
    "3.12.18": ("desc", [("S42", "top"), ("S41", "bot")]),
    "3.12.25": ("desc", [("S40", "top"), ("S39", "bot")]),
    "3.12.34": ("front", [("S38", (0, 690)), ("S37", (690, 9999))]),
    "3.12.41": ("front", [("S36", (0, 690)), ("S35", (690, 9999))]),
    "3.12.54": ("front", [("S34", (0, 690)), ("S33", (690, 9999))]),
    "3.13.00": ("front", [("S32", (0, 690)), ("S31", (690, 9999))]),
    "3.13.07": ("front", [("S30", (0, 690)), ("S29", (690, 9999))]),
    "3.13.18": ("asc", [("S27", "top"), ("S28", "bot")]),
    "3.13.25": ("asc", [("S25", "top"), ("S26", "bot")]),
    "3.13.33": ("asc", [("S24", "all")]),
    "3.13.39": ("desc", [("S15", "top"), ("S14", "bot")]),
    "3.13.44": ("desc", [("S13", "top"), ("S12", "bot")]),
    "3.13.51": ("front", [("S11", (0, 690)), ("S10", (690, 9999))]),
    "3.14.02": ("front", [("S09", (0, 440)), ("S08", (440, 900)), ("S07", (900, 9999))]),
    "3.14.09": ("front", [("S06", (0, 690)), ("S05", (690, 9999))]),
    "3.14.16": ("asc", [("S03", "top"), ("S04", "bot")]),
    "3.14.23": ("asc", [("S01", "top"), ("S02", "bot")]),
    "3.14.29": ("front", [("A", "all")]), "3.14.34": ("front", [("F", "all")]),
    "3.14.39": ("front", [("B", "all")]), "3.14.43": ("front", [("G", "all")]),
    "3.14.48": ("front", [("C", "all")]), "3.14.53": ("front", [("H", "all")]),
    "3.14.59": ("front", [("D", "all")]), "3.15.04": ("front", [("I", "all")]),
    "3.15.08": ("front", [("E", "all")]), "3.15.13": ("front", [("J", "all")]),
}
FIRST_ROW = {"A": 2, "E": 2, "S08": 12}  # 1열부터 시작하지 않는 구역(캡처의 열 표시)
ROW_COUNT = {"S38": 18, "S30": 18, "S29": 18, "S33": 14, "S34": 14,  # 화면에서 읽은 열 수
             **{f"S{n}": 17 for n in (31, 32, 35, 36, 37)}, **{f"S{n:02d}": 21 for n in (5, 6, 7, 9, 10, 11)},
             "S08": 9, "A": 15, "E": 15, "B": 16, "C": 16, "D": 16, "F": 12, "J": 12, "G": 18, "I": 18, "H": 17}
SIDE_COLS = {"3.12.06": 14, "3.13.33": 14, "3.12.18": 15, "3.12.25": 15, "3.13.18": 15, "3.13.25": 15,
             "3.13.39": 22, "3.13.44": 22, "3.14.16": 22, "3.14.23": 22}
MID_Y = 610  # 측면 캡처에서 위·아래 구역을 나누는 열 번호 줄 높이
PRICE = {"VIP": 176000, "R": 165000, "S": 143000, "A": 110000}


def grade(z):
    if not z.startswith("S"): return "VIP"
    n = int(z[1:])
    if 5 <= n <= 11: return "VIP"
    if n <= 15 or 31 <= n <= 36: return "R"
    return "S" if 27 <= n <= 30 or 37 <= n <= 40 else "A"


def find_seats(path):
    im = Image.open(path).convert("RGB"); w, h = im.size; px = im.load()
    ok = lambda x, y: 215 <= px[x, y][0] <= 232 and max(px[x, y]) - min(px[x, y]) < 6
    seen, out = bytearray(w * h), []
    for y in range(h):
        for x in range(w):
            if seen[y * w + x] or not ok(x, y): continue
            q = deque([(x, y)]); seen[y * w + x] = 1; x0 = x1 = x; y0 = y1 = y
            while q:
                a, b = q.popleft(); x0, x1, y0, y1 = min(x0, a), max(x1, a), min(y0, b), max(y1, b)
                for c, d in ((a+1, b), (a-1, b), (a, b+1), (a, b-1)):
                    if 0 <= c < w and 0 <= d < h and not seen[d * w + c] and ok(c, d):
                        seen[d * w + c] = 1; q.append((c, d))
            if (x1 - x0 + 1, y1 - y0 + 1) == SEAT: out.append((x0, y0))
    return out


def clusters(vals):
    groups = []
    for v in sorted(set(vals)):
        if groups and v - groups[-1][-1] <= 6: groups[-1].append(v)
        else: groups.append([v])
    return {v: i for i, g in enumerate(groups) for v in g}, len(groups)


def extract(cap_dir):
    files = {}
    for p in cap_dir.glob("*.png"):
        name = unicodedata.normalize("NFC", p.stem)
        files[name.split()[-1]] = p
    assert len(files) == 29, f"캡처 {len(files)}장 (29장이어야 함)"
    seats = []
    for t, (mode, parts) in CAP.items():
        pts = find_seats(files[t]); used = 0
        if mode != "front":
            idx, n = clusters([x for x, _ in pts])
            assert n == SIDE_COLS[t], (t, n)
        for z, where in parts:
            if where == "all": mine = pts
            elif where == "top": mine = [p for p in pts if p[1] < MID_Y]
            elif where == "bot": mine = [p for p in pts if p[1] >= MID_Y]
            else: mine = [p for p in pts if where[0] <= p[0] < where[1]]
            used += len(mine)
            if mode == "front":
                ri, rn = clusters([y for _, y in mine]); assert rn == ROW_COUNT[z], (z, rn)
                rows = {p: ri[p[1]] + FIRST_ROW.get(z, 1) for p in mine}
            else:
                rows = {p: idx[p[0]] + 1 if mode == "asc" else n - idx[p[0]] for p in mine}
            by = defaultdict(list)
            for p in mine: by[rows[p]].append(p)
            x0, y0 = min(p[0] for p in mine), min(p[1] for p in mine)
            for r in sorted(by):
                for k, p in enumerate(sorted(by[r], key=lambda p: p[0] if mode == "front" else p[1]), 1):
                    seats.append(dict(구역=z, 열=r, 순번=k, 화면x_px=p[0]-x0, 화면y_px=p[1]-y0,
                                      열방향="가로" if mode == "front" else "세로", 캡처=t))
        assert used == len(pts), (t, used, len(pts))
    return seats


def write(name, rows):
    with (HERE / name).open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0])); w.writeheader(); w.writerows(rows)


def main():
    cap, repo = Path(sys.argv[1]), Path(sys.argv[2])
    seats = extract(cap)
    raw = {r["구역ID"]: r for r in csv.DictReader((repo / "data/raw/seats_exits_v1/seats.csv").open(encoding="utf-8-sig"))}
    cnt = Counter(s["구역"] for s in seats)
    ids = [f"S{n:02d}" for n in (*range(1, 16), *range(24, 44))]
    assert set(cnt) == set(ids) | set("ABCDEFGHIJ")
    zid = lambda z: z if z.startswith("S") else f"FL-{z}"
    bf = lambda z: 1 if not z.startswith("S") else 2 if int(z[1:]) <= 15 else 3  # 건축 층

    write("seats_detail.csv", [dict(좌석ID=f"{zid(s['구역'])}-{s['열']:02d}-{s['순번']:02d}", 구역ID=zid(s["구역"]),
          건축층=bf(s["구역"]), 열=s["열"], 순번_좌석번호아님=s["순번"], 등급=grade(s["구역"]),
          화면x_px=s["화면x_px"], 화면y_px=s["화면y_px"], 화면_열방향=s["열방향"], 캡처=s["캡처"]) for s in seats])
    rc = Counter((s["구역"], s["열"]) for s in seats)
    write("seat_rows.csv", [dict(구역ID=zid(z), 건축층=bf(z), 열=r, 좌석수=n, 등급=grade(z)) for (z, r), n in rc.items()])
    secs = []
    for z in [*"ABCDEFGHIJ", *ids]:
        plan = int(raw[z]["좌석 수"]) if z in raw else None
        secs.append(dict(구역ID=zid(z), 예매표기="플로어 " + z if bf(z) == 1 else f"{bf(z)-1}층 {int(z[1:])}구역", 건축층=bf(z),
                         등급=grade(z), 가격_원=PRICE[grade(z)], 캡처좌석수=cnt[z],
                         도면좌석수="" if plan is None else plan, 차이_캡처빼기도면="" if plan is None else cnt[z]-plan,
                         열수=len({r for (zz, r) in rc if zz == z})))
    write("seat_sections.csv", secs)

    floor = sum(cnt[z] for z in "ABCDEFGHIJ")
    total = len(seats)
    common = {"제외_구역": [f"S{n}" for n in (*range(16, 24), *range(44, 53))], "관객_수": total,
              "구역군_인원": {z: cnt[z] for z in ids}, "플로어_인원": floor}
    basis = (f"예매 화면 캡처(2026-11-25 15:11~15:15) 좌석 {total:,}칸을 모두 판매·입장으로 본 값(만석 가정, 실입장 미확인). "
             "캡처 회차 미상이라 3회 모두 같다고 봄. 캡처에 없는 장애인석·BOX는 0명. 플로어 퇴장 경로는 가정 F.")
    sc = {"C1127": {"설명": f"조용필 배치: 무대 뒤 S16~S23·S44~S52 제외, 만석 {total:,}명 = 플로어 {floor:,} + 1층 1~15구역 "
                    f"{sum(cnt[z] for z in ids[:15]):,} + 2층 24~43구역 {sum(cnt[z] for z in ids[15:]):,}",
                    **common, "공연_프리셋": "조용필 공연 배치 (11/27~29)", "입력_근거": basis},
          "R1127": {"설명": "조용필 배치에 로이킴에서 정한 출발 범위 0~38분을 그대로 적용(다른 공연에도 맞는지 검증용)",
                    **common, "premove_min": [0, 38], "입력_근거": "출발 범위는 로이킴 11/21·22 보정값을 그대로 썼다. " + basis}}
    (HERE / "scenarios_1127.json").write_text(json.dumps(sc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    assert sum(common["구역군_인원"].values()) + floor == total
    print("합계", total, "플로어", floor, {g: sum(cnt[z] for z in cnt if grade(z) == g) for g in PRICE})
    for s in secs:
        if s["차이_캡처빼기도면"] not in ("", 0): print(s["구역ID"], s["캡처좌석수"], s["도면좌석수"], s["차이_캡처빼기도면"])


if __name__ == "__main__":
    main()
