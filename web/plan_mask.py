"""2층 평면도 그림(web/img/plan2f.png)에서 객석·통로·플로어 구역을 읽어 흐름 그림용 격자(web/data/plan_mask.json)를 만듭니다.

흐름 그림(web/space.js)은 이 격자로 벽과 길을 정합니다. 그림에 그려진 구조를 그대로 따르게 하려는 것입니다.
  1 = 객석(좌석이 그려진 곳 가운데 3D 모델과 같은 범위, 반지름 200px 바깥. 사람이 줄을 따라 천천히 빠져나옴)
  2 = 플로어와, 객석 네 덩어리(북·동·남·서) 사이 모서리 네 곳의 통로(플로어에서 객석 밖으로 나가는 길)
  3 = 객석 구역 사이의 세로 통로와 객석 뒤 가로 통로
  0 = 그 밖
세로 통로의 방위각과 객석 덩어리의 범위는 그림의 안쪽 줄(반지름 230~290px)과 바깥 줄(300~350px)에서 좌석 점이
끊기는 곳을 재서 두 줄에 모두 있는 것만 넣었습니다(2026-11-26).

실행: python3 web/plan_mask.py  (Pillow·numpy 필요. 그림이나 격자 크기를 바꿨을 때만 다시 만듭니다)
"""
import json
import math
from pathlib import Path

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parent
CELL = 6  # web/space.js CELL과 같아야 함
CENTER = (770, 790)  # web/app.js PLAN.center
BOWL_OUT = 372  # 객석 뒷벽(도면 픽셀). web/space.js R.standOut
SEAT_IN = 200  # 객석의 안쪽 끝 = 플로어 반지름. web/flow.js FLOOR_R(3D 모델에서 잰 값)
WALKWAY_IN = 361  # 객석 뒤 가로 통로의 안쪽
AISLES = [12.75, 26.5, 40.5, 64, 77.5, 90.75, 104.25, 136.5, 144, 151.5, 166.5, 173.75, 181, 196, 211, 225.25,
          256.25, 269.5, 282.5, 295, 318, 331.5, 345, 359]  # 세로 통로의 방위각(북 0도, 시계 방향)
AISLE_HALF = 4.5  # 세로 통로 반폭(도면 픽셀)


def build() -> dict:
    image = Image.open(ROOT / "img/plan2f.png").convert("RGBA")
    pixels = np.asarray(image).astype(float)
    dark = ((255 - pixels[..., :3].mean(axis=2)) * (pixels[..., 3] / 255) / 255) > .25
    height, width = dark.shape
    w, h = math.ceil(width / CELL), math.ceil(height / CELL)
    cx, cy = CENTER
    # 칸마다 둘레 18px 안의 어두운 점 비율: 좌석은 점이 촘촘해 높고, 통로·플로어는 0에 가깝다
    density = np.zeros((h, w))
    for j in range(h):
        for i in range(w):
            y0, x0 = max(0, j * CELL - CELL), max(0, i * CELL - CELL)
            density[j, i] = dark[y0:(j + 2) * CELL, x0:(i + 2) * CELL].mean()
    ys, xs = np.mgrid[0:h, 0:w]
    px, py = (xs + .5) * CELL, (ys + .5) * CELL
    r = np.hypot(px - cx, py - cy)
    # 그림의 객석은 동·서·남쪽이 3D 모델보다 조금 더 안쪽까지 그려져 있다. 3D 모델과 같게 SEAT_IN 바깥만 객석으로 본다
    seat = (density > .13) & (r >= SEAT_IN) & (r <= WALKWAY_IN)
    # 플로어: 한가운데에서 좌석이 아닌 칸으로 이어진 곳(모서리 네 곳의 통로까지). 객석 뒤 가로 통로(2층)로는 번지지 않게 그 안쪽에서 끊는다
    floor = np.zeros((h, w), bool)
    stack = [(int(cy // CELL), int(cx // CELL))]
    while stack:
        j, i = stack.pop()
        if not (0 <= j < h and 0 <= i < w) or floor[j, i] or seat[j, i] or r[j, i] > WALKWAY_IN:
            continue
        floor[j, i] = True
        stack += [(j + 1, i), (j - 1, i), (j, i + 1), (j, i - 1)]
    code = np.zeros((h, w), np.uint8)
    code[seat] = 1
    # 세로 통로: 객석을 방위각 방향의 띠로 가른다
    for bearing in AISLES:
        t = math.radians(bearing)
        ux, uy = math.sin(t), -math.cos(t)
        along = (px - cx) * ux + (py - cy) * uy
        across = np.abs((px - cx) * uy - (py - cy) * ux)
        code[seat & (along > 0) & (across <= AISLE_HALF)] = 3
    code[(r > WALKWAY_IN) & (r <= BOWL_OUT) & ~floor] = 3  # 객석 뒤 가로 통로
    code[floor] = 2
    runs, flat = [], code.ravel()
    start = 0
    for k in range(1, len(flat) + 1):
        if k == len(flat) or flat[k] != flat[start]:
            runs += [int(flat[start]), k - start]
            start = k
    return {"_설명": "web/plan_mask.py가 web/img/plan2f.png에서 만든 격자. 왼쪽 위부터 줄 단위, runs = [값, 개수, 값, 개수, ...]. 1 객석, 2 플로어·모서리 통로, 3 객석 사이 통로, 0 그 밖",
            "cell": CELL, "w": w, "h": h, "runs": runs}


def decode(mask: dict) -> np.ndarray:
    values = []
    for value, count in zip(mask["runs"][::2], mask["runs"][1::2]):
        values += [value] * count
    return np.array(values, np.uint8).reshape(mask["h"], mask["w"])


if __name__ == "__main__":
    made = build()
    dest = ROOT / "data/plan_mask.json"
    dest.write_text(json.dumps(made, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
    grid = decode(made)
    print(f"저장: {dest.relative_to(ROOT.parent)} ({dest.stat().st_size:,}바이트) · 객석 {int((grid == 1).sum())}칸, 플로어·모서리 통로 {int((grid == 2).sum())}칸, 객석 사이 통로 {int((grid == 3).sum())}칸")
