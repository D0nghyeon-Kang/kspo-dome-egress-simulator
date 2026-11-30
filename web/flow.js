// 퇴장 흐름 그림: 좌석 구역 → 관중석 출입구·계단 → 2층 복도 → 게이트 홀 → 외부 문 → 밖.
// 원자료는 모델이 계산한 선(길)별 직전 60초 통과 인원이다. 그 값대로 입자가 좌석에서 문 밖까지 흘러간다.
// 출구는 층마다 따로 있다: 1층 문(1-1·1-2·1-3문)은 플로어 높이, 2층 문(2-1·2-2·2-3문)은 관람석 복도 높이,
// 3층은 밖으로 나가는 문이 없어 계단으로 2층 복도에 내려온다. 1층과 2층은 계단실로 이어진다.
// 출입구·계단·문의 위치는 1·2·3층 평면도에서 읽은 방위각과 거리(id_map.csv)이고, 객석 구역과 복도는 아래 반지름으로 잡은
// 개략 위치다. 점마다 층 높이를 함께 갖고 있어 3D에서는 그 높이를 따라 그린다.
export const FLOW_SCALE = [
  { value: 0, rgb: [39, 54, 153] },
  { value: 10, rgb: [23, 112, 218] },
  { value: 20, rgb: [0, 193, 214] },
  { value: 30, rgb: [64, 210, 120] },
  { value: 40, rgb: [250, 218, 54] },
  { value: 50, rgb: [220, 60, 39] },
];
const MAX = FLOW_SCALE.at(-1).value;
export const PX_PER_M = 8.36; // 평면도 그림 1m
export const LEVEL = { floor: .3, concourse: 5.5, upperStair: 6.2 }; // 층 높이(m): 1층 플로어·1층 문, 2층 복도·2층 문, 3층 계단 아래쪽
export const FLOOR_CUT = .42; // 플로어 귀퉁이 블록의 깎은 모서리 크기(블록 폭에 대한 비율, 예매처 좌석도 그림)
export const THRUST_M = 3.2; // 플로어 한가운데 하트 모양 돌출 무대의 반폭(m, 예매처 좌석도 그림)
export const MIN_RATE = .2;
// 하트 모양 돌출 무대. 중심 (0, 0), 반폭 약 1. 볼록한 쪽이 위(-y). 곡선 두 개의 조절점: 아래 끝 → 왼쪽 → 가운데 홈 → 오른쪽 → 아래 끝
const HEART = [[0, .95], [-1.45, .05], [-.8, -1.15], [0, -.42], [.8, -1.15], [1.45, .05], [0, .95]]; // 이보다 적게 지나는 길은 그리지 않는다(명/분)

// 통과량 → 띠의 굵기(도면 픽셀)와 색. 3D에서도 같은 값을 쓴다.
export function flowStyle(rate) {
  const value = Math.max(0, Math.min(MAX, rate));
  const j = Math.min(FLOW_SCALE.length - 2, Math.floor(value / 10));
  const lo = FLOW_SCALE[j], hi = FLOW_SCALE[j + 1];
  const t = (value - lo.value) / (hi.value - lo.value);
  return { width: Math.min(26, 5 + 2.7 * Math.sqrt(Math.max(0, rate))), rgb: lo.rgb.map((v, k) => Math.round(v + t * (hi.rgb[k] - v))) };
}

// ---------------------------------------------------------------- 길의 위치
// 건물 중심에서의 거리(도면 픽셀). 평면도와 3D 모델에서 잰 값: 플로어 ~195, 2층 객석 215~372, 3층 객석 402~
const R = {
  floorEdge: 195, floorRing: 207, // 플로어 가장자리와 그 바깥을 도는 1층 통로
  lower: [200, 361], lowerMid: 290, // 2층 객석(S01~S22). 안쪽 끝은 FLOOR_R
  upper: [402, 468], upperMid: 440, // 3층 객석(S23~S52) 가운데 3D 모델에서 보이는 부분
  corridor: 490, // 2층 복도(객석 뒤 방들과 바깥벽 사이)
  gate: 520, // 게이트 홀
  outside: 120, // 외부 문 밖으로 그리는 거리
};
const LOWER_SECTIONS = 22, UPPER_SECTIONS = 30;

const polar = (plan, r, deg) => {
  const a = (deg * Math.PI) / 180;
  return [plan.center[0] + r * Math.sin(a), plan.center[1] - r * Math.cos(a)];
};
const bearingOf = (plan, [x, y]) => ((Math.atan2(x - plan.center[0], -(y - plan.center[1])) * 180) / Math.PI + 360) % 360;
// 같은 반지름에서 from → to 방위각으로 가는 짧은 쪽 호
function arc(plan, r, from, to) {
  const turn = ((to - from + 540) % 360) - 180;
  const n = Math.max(1, Math.ceil(Math.abs(turn) / 5));
  return Array.from({ length: n + 1 }, (_, i) => polar(plan, r, from + (turn * i) / n));
}
// 2층 객석은 네 덩어리(북·동·남·서)이고 그 사이 모서리 네 곳은 비어 있다(플로어에서 나가는 통로). 평면도 그림에서 잰 값:
// [첫 구역 번호, 구역 수, 시작 방위각, 끝 방위각]. 덩어리 안의 구역은 같은 폭으로 나눈다.
// 객석의 안쪽 끝은 3D 모델에 맞춘다(FLOOR_R). 3D 모델의 표면 높이로 재면 190~208px이고, 평면도 그림은 북쪽 약 205,
// 동·서 약 180, 남쪽 약 165px로 조금 더 안쪽까지 그려져 있다. 구역 범위가 모델의 객석보다 넓게 칠해지지 않게 모델 쪽을 따른다.
export const FLOOR_R = 200; // 플로어 반지름 = 2층 객석의 안쪽 끝(도면 픽셀, 약 24m)
const LOWER_GROUPS = [
  [5, 7, -48.25, 48.25], // 북: S05~S11 (2-2문 쪽)
  [12, 4, 57.5, 111], // 동: S12~S15
  [16, 7, 128.25, 231.75], // 남: S16~S22 (무대 뒤)
  [1, 4, 249.5, 301.5], // 서: S01~S04
];
// 좌석 구역이 평면도에서 차지하는 범위 {a0, a1: 방위각(북쪽 0도·시계 방향), r0, r1: 반지름, upper: 3층 여부}. 번호 없는 구역은 null.
// 3층(S23~S52)은 한 바퀴를 같은 폭으로 나눈다. S08과 S33·S34 사이가 북쪽(2-2문), S19와 S48·S49 사이가 남쪽(무대 뒤).
export function sectionSpan(section) {
  const found = /^S(\d+)$/.exec(section);
  if (!found) return null;
  const k = Number(found[1]);
  if (k > LOWER_SECTIONS) {
    const mid = (k - 33.5) * (360 / UPPER_SECTIONS), half = 180 / UPPER_SECTIONS - .7;
    return { a0: mid - half, a1: mid + half, r0: R.upper[0], r1: R.upper[1], upper: true };
  }
  const [first, count, from, to] = LOWER_GROUPS.find(([f, c]) => k >= f && k < f + c);
  const width = (to - from) / count, mid = from + (k - first + .5) * width;
  return { a0: mid - width / 2 + .6, a1: mid + width / 2 - .6, r0: FLOOR_R, r1: R.lower[1], upper: false };
}
// 좌석 구역 번호 → 가운데 방위각
export function sectionBearing(section) {
  const span = sectionSpan(section);
  return span ? (span.a0 + span.a1) / 2 : null;
}

// 플로어 배치를 도면 픽셀로 옮긴다: 블록 모양들, 무대(개략), 돌출 무대. 블록 위치가 없는 배치면 null.
// floor: 시나리오의 플로어 {블록: {좌석, 위치: [동쪽 m, 북쪽 m], 크기, 깎은_모서리}}, thrust: 시나리오의 플로어_무대
// 무대는 자료에 없어 블록 남쪽 끝에서 STAGE_GAP_M 띄우고 블록 전체 폭의 STAGE_WIDTH만큼, 깊이 STAGE_DEPTH_M로 그린다.
const STAGE_GAP_M = 1.5, STAGE_DEPTH_M = 9, STAGE_WIDTH = .72;
export function floorLayout(plan, floor, thrust = null) {
  const blocks = Object.entries(floor ?? {}).filter(([, spec]) => spec?.["위치"]).map(([id, spec]) => {
    const [bw, bh] = spec["크기"] ?? [7.6, 10];
    return {
      id, seats: Number(spec["좌석"]), kind: "rect",
      x: plan.center[0] + (spec["위치"][0] - bw / 2) * PX_PER_M, y: plan.center[1] - (spec["위치"][1] + bh / 2) * PX_PER_M, w: bw * PX_PER_M, h: bh * PX_PER_M,
      cuts: blockCuts(spec).map((c) => ({ corner: c.corner, sx: c.sx * PX_PER_M, sy: c.sy * PX_PER_M })),
      hole: thrust ? { x: plan.center[0], y: plan.center[1], r: .8 * THRUST_M * PX_PER_M } : null, // 돌출 무대가 있는 공연만
    };
  });
  if (!blocks.length) return null;
  const west = Math.min(...blocks.map((b) => b.x)), east = Math.max(...blocks.map((b) => b.x + b.w)), south = Math.max(...blocks.map((b) => b.y + b.h));
  const width = (east - west) * STAGE_WIDTH;
  return {
    blocks,
    stage: { x: (west + east) / 2 - width / 2, y: south + STAGE_GAP_M * PX_PER_M, w: width, h: STAGE_DEPTH_M * PX_PER_M },
    thrust: thrust ? { x: plan.center[0], y: plan.center[1], r: .8 * THRUST_M * PX_PER_M, size: THRUST_M * PX_PER_M } : null,
  };
}
// 계산 모델의 플로어 통로(params.floor_passages: {출구: {길: [[동쪽 m, 북쪽 m], ...]}})를 도면 픽셀의 꺾은선으로 옮긴다.
// 모서리 통로 입구(플로어 가장자리) → 통로 끝 → 계단실. 흐름 그림이 모델이 거리를 재는 길과 같은 길을 그리게 한다.
export function passagePaths(plan, passages) {
  return Object.fromEntries(Object.entries(passages ?? {}).map(([id, passage]) =>
    [id, passage["길"].map(([east, north]) => [plan.center[0] + east * PX_PER_M, plan.center[1] - north * PX_PER_M])]));
}
// 하트 모양 돌출 무대의 SVG 경로. 볼록한 쪽이 무대(남쪽 = y가 큰 쪽)를 향한다
export function heartPath(x, y, size) {
  const [p0, a1, a2, p1, b1, b2, p2] = HEART.map(([hx, hy]) => `${(x - hx * size).toFixed(1)},${(y - hy * size).toFixed(1)}`);
  return `M${p0}C${a1} ${a2} ${p1}C${b1} ${b2} ${p2}Z`;
}

// 선(key = "출발점|도착점")마다 도면 위의 꺾은선을 만든다.
// 점: {x, y, h, w}. h는 높이(m)이고 null이면 그 자리의 객석 표면 높이를 따른다(3D에서 모델을 재서 정함). w는 흐름의 반폭(px).
// 좌석 구역에서 시작하는 선에는 shape(구역 모양)과 group(같은 구역끼리 묶는 이름)이 붙는다.
// plan.levels: {문ID: 높이} — 1층 문은 플로어 높이. info: { nodes: {점ID: {deg, r}}, floor: {블록: {위치: [동쪽 m, 북쪽 m], 크기}}, thrust: 돌출 무대(시나리오의 플로어_무대), passages: 플로어 통로(passagePaths) }
// 위치를 알 수 없는 선은 건너뛴다.
export function flowPaths(plan, info, keys) {
  const nodes = info?.nodes ?? {}, floor = info?.floor ?? {};
  const blockOf = Object.fromEntries((floorLayout(plan, floor, info?.thrust)?.blocks ?? []).map((block) => [block.id, block]));
  const pairs = keys.map((k) => k.split("|"));
  const gateBearing = (gate) => {
    const doors = pairs.filter(([a, b]) => a === gate && plan.doors[b]).map(([, b]) => plan.doors[b]);
    if (!doors.length) return null;
    return bearingOf(plan, [0, 1].map((axis) => doors.reduce((s, d) => s + d[axis], 0) / doors.length));
  };
  const corridorBearing = (id) => {
    const k = /^C-2-(\d+)$/.exec(id)?.[1];
    return k == null ? null : (Number(k) - 1) * 30;
  };
  const F = LEVEL.floor, C = LEVEL.concourse;
  const gateLevel = (id) => (/^G-1-/.test(id) ? F : C);
  const doorLevel = (id) => plan.levels?.[id] ?? C;
  const pt = ([x, y], h, w) => ({ x, y, h, w });
  const at = (id) => nodes[id] && polar(plan, nodes[id].r, nodes[id].deg);
  const out = [];
  for (const [a, b] of pairs) {
    const key = `${a}|${b}`;
    const zone = /^Z(\d)-([^-]+)-(.+)$/.exec(a);
    const ca = corridorBearing(a), cb = corridorBearing(b);
    let path = null;
    if (zone) {
      const [, level, section] = zone;
      const span = sectionSpan(section), deg = span && (span.a0 + span.a1) / 2;
      if (level === "1") {
        // 플로어 블록(1층 높이): 블록을 나눈 칸의 위치에서 플로어 가장자리를 지나 둘레 계단실로
        const spec = floor[section], exit = nodes[b];
        if (!spec?.["위치"] || !exit) continue;
        const [bw, bh] = spec["크기"] ?? [7.6, 10], cell = /^FX(\d)(\d)$/.exec(zone[3]), n = 3;
        const px = (x, y) => [plan.center[0] + x * PX_PER_M, plan.center[1] - y * PX_PER_M]; // 동쪽·북쪽 m → 도면 픽셀
        const start = px(spec["위치"][0] + (cell ? ((+cell[1] + .5) / n - .5) * bw : 0), spec["위치"][1] + (cell ? ((+cell[2] + .5) / n - .5) * bh : 0));
        path = {
          // 블록 칸 → 모서리 통로 입구 → 통로 끝 → 계단실(통로 자료가 없으면 계단실 방위의 플로어 가장자리를 거쳐 곧게)
          points: info?.passages?.[b]?.length > 1
            ? [pt(start, F, 10), ...info.passages[b].map((p, k, all) => pt(p, F, k === all.length - 1 ? 7 : 8))]
            : [pt(start, F, 10), pt(polar(plan, R.floorEdge, exit.deg), F, 8), pt(at(b), F, 7)],
          shape: { ...blockOf[section], level: F, tier: 1 }, group: section,
        };
      } else {
        const end = at(b);
        if (!end) continue;
        const upper = level === "3", [r0, r1] = span ? [span.r0, span.r1] : upper ? R.upper : R.lower, mid = upper ? R.upperMid : R.lowerMid;
        const endH = upper ? LEVEL.upperStair : C;
        if (deg == null) {
          // 장애인석·BOX처럼 번호가 없는 구역: 가는 곳 바로 앞의 객석에서 시작
          const start = polar(plan, upper ? mid + 12 : r1 - 14, nodes[b].deg);
          path = { points: [pt(start, null, 10), pt(end, endH, 6)], shape: { kind: "dot", x: start[0], y: start[1], r: 13, tier: upper ? 3 : 2 }, group: a };
        } else {
          path = {
            points: [pt(polar(plan, mid, deg), null, upper ? 26 : 34), pt(polar(plan, upper ? r0 + 6 : r1 - 6, deg), null, 14), pt(end, endH, 6)],
            shape: { kind: "sector", r0, r1, a0: span.a0, a1: span.a1, tier: upper ? 3 : 2 }, group: section,
          };
        }
      }
    } else if (b === "OUT") {
      const door = plan.doors[a];
      if (!door) continue;
      const dx = door[0] - plan.center[0], dy = door[1] - plan.center[1], len = Math.hypot(dx, dy) || 1, h = doorLevel(a);
      path = { points: [pt(door, h, 6), pt([door[0] + (dx / len) * R.outside, door[1] + (dy / len) * R.outside], h, 22)], fade: true };
    } else if (/^FX-/.test(a) && nodes[a]) {
      // 플로어 둘레 계단실에서: 1층 복도를 돌아 1층 문으로, 또는 계단으로 2층(게이트 홀·복도)에 올라간다
      const core = at(a), deg = nodes[a].deg;
      if (/^G-1-/.test(b)) {
        const gate = gateBearing(b);
        if (gate == null) continue;
        path = { points: [pt(core, F, 7), ...arc(plan, nodes[a].r, deg, gate).slice(1).map((p) => pt(p, F, 8)), pt(polar(plan, R.gate, gate), F, 9)] };
      } else if (/^G-2-/.test(b)) {
        const gate = gateBearing(b);
        if (gate == null) continue;
        path = { points: [pt(core, F, 7), pt(polar(plan, nodes[a].r + 28, deg), C, 7), pt(polar(plan, R.gate, gate), C, 9)] };
      } else if (cb != null) {
        path = { points: [pt(core, F, 7), pt(polar(plan, R.corridor, cb), C, 9)] };
      } else continue;
    } else if (ca != null && /^FX-/.test(b) && nodes[b]) {
      // 2층 복도에서 계단실로 1층에 내려가는 길(2·3층 관객이 1층 문을 쓸 때)
      path = { points: [pt(polar(plan, R.corridor, ca), C, 9), pt(at(b), F, 7)] };
    } else if (ca != null && cb != null) {
      path = { points: arc(plan, R.corridor, ca, cb).map((p) => pt(p, C, 11)) };
    } else if (cb != null && nodes[a]) {
      // 출입구·계단 → 복도: 복도까지 곧게 나온 뒤 복도를 따라 붙는 점으로
      const startH = /^S3-/.test(a) ? LEVEL.upperStair : C;
      path = { points: [pt(at(a), startH, 6), ...arc(plan, R.corridor, nodes[a].deg, cb).map((p) => pt(p, C, 9))] };
    } else {
      const spot = (id) => {
        if (plan.doors[id]) return [plan.doors[id], doorLevel(id), 6];
        if (/^G-/.test(id)) { const g = gateBearing(id); return g == null ? null : [polar(plan, R.gate, g), gateLevel(id), 10]; }
        const c = corridorBearing(id);
        return c == null ? null : [polar(plan, R.corridor, c), C, 10];
      };
      const from = spot(a), to = spot(b);
      if (!from || !to) continue;
      path = { points: [pt(...from), pt(...to)] };
    }
    out.push({ key, ...path });
  }
  return out;
}

function lengthsOf(path) {
  if (!path.lengths) {
    path.lengths = [0];
    for (let i = 1; i < path.points.length; i++) {
      path.lengths.push(path.lengths[i - 1] + Math.hypot(path.points[i].x - path.points[i - 1].x, path.points[i].y - path.points[i - 1].y));
    }
  }
  return path.lengths;
}
// 길을 따라 distance만큼 간 곳: 위치, 진행 방향, 반폭. target에 써서 돌려준다
function locate(path, distance, target) {
  const lengths = lengthsOf(path), points = path.points;
  let i = 1;
  while (i < lengths.length - 1 && lengths[i] < distance) i++;
  const a = points[i - 1], b = points[i], span = lengths[i] - lengths[i - 1] || 1;
  const t = Math.max(0, Math.min(1, (distance - lengths[i - 1]) / span));
  target.x = a.x + t * (b.x - a.x);
  target.y = a.y + t * (b.y - a.y);
  target.ux = (b.x - a.x) / span;
  target.uy = (b.y - a.y) / span;
  target.w = a.w + t * (b.w - a.w);
  return target;
}

// 같은 구역(group)의 출발량을 합친다: {group → {shape, rate}}
export function sourceRates(paths, rates) {
  const groups = new Map();
  for (const p of paths) {
    if (!p.shape) continue;
    const g = groups.get(p.group) ?? { shape: p.shape, rate: 0, outs: [] }; // outs: [[그 구역에서 처음 가는 점, 분당 인원, 모델의 구역ID], ...]
    const rate = rates[p.key] ?? 0;
    g.rate += rate;
    if (rate > 0) g.outs.push([p.key.split("|")[1], rate, p.key.split("|")[0]]);
    groups.set(p.group, g);
  }
  return groups;
}

// ---------------------------------------------------------------- 흐르는 입자
// 좌석 구역에서 그 구역의 출발량에 비례해 입자가 생기고, 길을 따라가다 갈림길에서는 다음 길들의 통과량에 비례해 나뉜다.
// 문 밖에서 사라진다. 입자 수는 흐름의 상대적 크기를 보여 주는 표현이며 입자 하나가 한 사람은 아니다.
const SPEED = 80; // 입자 속도(도면 픽셀/초). 보기 좋게 빠르게 한 값
const SPAWN = .9; // 통과량 1명/분당 1초에 만드는 입자 수(상한)
export function makeFlowParticles(paths, max = 6000) {
  const starts = paths.map((p) => p.key.split("|")[0]), ends = paths.map((p) => p.key.split("|")[1]);
  const byStart = new Map();
  starts.forEach((s, i) => { if (!byStart.has(s)) byStart.set(s, []); byStart.get(s).push(i); });
  const next = paths.map((p, i) => (p.fade ? [] : byStart.get(ends[i]) ?? []));
  const total = paths.map((p) => lengthsOf(p).at(-1));
  const sources = paths.map((p, i) => (p.shape ? i : -1)).filter((i) => i >= 0);
  const path = new Int16Array(max), dist = new Float32Array(max), side = new Float32Array(max), pace = new Float32Array(max);
  const credit = new Float32Array(paths.length), spot = {};
  let count = 0;
  return {
    paths, path, dist, side,
    get count() { return count; },
    // rates: {선 key: 직전 60초 통과 인원}, dt: 지난 시간(초)
    step(rates, dt) {
      const rate = (i) => rates[paths[i].key] ?? 0;
      for (let i = 0; i < count; i++) {
        dist[i] += SPEED * pace[i] * dt;
        let p = path[i];
        while (p >= 0 && dist[i] >= total[p]) {
          const options = next[p];
          let sum = 0;
          for (const j of options) sum += rate(j);
          if (sum <= 0) { p = -1; break; }
          let pick = Math.random() * sum, chosen = options[0];
          for (const j of options) { pick -= rate(j); if (pick <= 0) { chosen = j; break; } }
          dist[i] -= total[p];
          p = chosen;
        }
        if (p < 0) { // 문 밖으로 나갔거나 갈 길이 없음: 마지막 입자를 이 자리로 옮기고 수를 줄인다
          count--;
          path[i] = path[count]; dist[i] = dist[count]; side[i] = side[count]; pace[i] = pace[count];
          i--;
        } else path[i] = p;
      }
      let all = 0;
      for (const i of sources) all += rate(i);
      const perRate = Math.min(SPAWN, (max * .1) / Math.max(1, all)); // 입자가 넘치지 않게
      for (const i of sources) {
        credit[i] = Math.min(3, credit[i] + rate(i) * perRate * dt);
        while (credit[i] >= 1 && count < max) {
          credit[i]--;
          path[count] = i; dist[count] = Math.random() * total[i] * .55; side[count] = Math.random() * 2 - 1; pace[count] = .75 + Math.random() * .5;
          count++;
        }
      }
    },
    // i번째 입자의 도면 위치와 반폭
    locate(i) {
      const s = locate(paths[path[i]], dist[i], spot), off = side[i] * s.w;
      s.x += -s.uy * off;
      s.y += s.ux * off;
      return s;
    },
    widthAt(i) { return locate(paths[path[i]], dist[i], spot).w; },
  };
}

// ---------------------------------------------------------------- 평면도 그리기
// 블록 자료의 깎은 모서리를 [{corner, sx, sy}](m)로 풀어 준다. 자료는 "남동"처럼 모서리 하나(블록 폭의 FLOOR_CUT만큼 45도로)이거나
// {"남동": [동서 m, 남북 m], "북동": [...]}처럼 모서리마다 깎는 크기를 준 것
export function blockCuts(spec) {
  const cut = spec?.["깎은_모서리"], bw = spec?.["크기"]?.[0] ?? 7.6;
  if (!cut) return [];
  if (typeof cut === "string") return [{ corner: cut, sx: FLOOR_CUT * bw, sy: FLOOR_CUT * bw }];
  return Object.entries(cut).map(([corner, [sx, sy]]) => ({ corner, sx, sy }));
}
// 플로어 블록의 테두리(북서 → 북동 → 남동 → 남서, 북 = y가 작은 쪽·서 = x가 작은 쪽). 좌석도처럼 깎은 모서리(cuts)는 비스듬한 변이 된다
export function blockOutline({ x, y, w, h, cuts }) {
  const at = (name) => cuts?.find((c) => c.corner === name);
  const nw = at("북서"), ne = at("북동"), se = at("남동"), sw = at("남서");
  return [
    ...(nw ? [[x, y + nw.sy], [x + nw.sx, y]] : [[x, y]]),
    ...(ne ? [[x + w - ne.sx, y], [x + w, y + ne.sy]] : [[x + w, y]]),
    ...(se ? [[x + w, y + h - se.sy], [x + w - se.sx, y + h]] : [[x + w, y + h]]),
    ...(sw ? [[x + sw.sx, y + h], [x, y + h - sw.sy]] : [[x, y + h]]),
  ];
}
// 테두리(꼭짓점 목록)의 무게중심. 크게 깎인 블록에서도 이름이 블록 안쪽에 놓이게 하는 데 쓴다
export function outlineCenter(rim) {
  let area = 0, cx = 0, cy = 0;
  rim.forEach(([x0, y0], i) => {
    const [x1, y1] = rim[(i + 1) % rim.length], cross = x0 * y1 - x1 * y0;
    area += cross; cx += (x0 + x1) * cross; cy += (y0 + y1) * cross;
  });
  return area ? [cx / (3 * area), cy / (3 * area)] : rim[0];
}
// 점이 블록 안에 있는지: 깎은 모서리와 가운데 돌출 무대 자리(hole)는 블록 밖
export function inBlock({ x, y, w, h, cuts, hole }, px, py) {
  if (px < x || px > x + w || py < y || py > y + h) return false;
  for (const c of cuts ?? []) {
    const dx = /동$/.test(c.corner) ? x + w - px : px - x, dy = /^남/.test(c.corner) ? y + h - py : py - y;
    if (dx / c.sx + dy / c.sy < 1) return false;
  }
  return !hole || Math.hypot(px - hole.x, py - hole.y) > hole.r;
}

// 같은 하트의 테두리 점 목록(곡선마다 n칸). 3D에서 무대를 세울 때 쓴다
export function heartOutline(s, n = 14) {
  const out = [];
  for (const k of [0, 3]) {
    const [p0, c1, c2, p1] = HEART.slice(k, k + 4);
    for (let i = 0; i < n; i++) {
      const t = i / n, u = 1 - t;
      out.push([0, 1].map((axis) => s * (u ** 3 * p0[axis] + 3 * u * u * t * c1[axis] + 3 * u * t * t * c2[axis] + t ** 3 * p1[axis])));
    }
  }
  return out;
}
function traceShape(ctx, plan, shape) {
  ctx.beginPath();
  if (shape.kind === "rect") {
    blockOutline(shape).forEach(([x, y], i) => (i ? ctx.lineTo(x, y) : ctx.moveTo(x, y)));
    ctx.closePath();
  } else if (shape.kind === "dot") ctx.arc(shape.x, shape.y, shape.r, 0, 2 * Math.PI);
  else {
    // 방위각(북쪽 0도·시계 방향) → 캔버스 각도(동쪽 0도·시계 방향)
    const a0 = ((shape.a0 - 90) * Math.PI) / 180, a1 = ((shape.a1 - 90) * Math.PI) / 180;
    ctx.arc(plan.center[0], plan.center[1], shape.r1, a0, a1);
    ctx.arc(plan.center[0], plan.center[1], shape.r0, a1, a0, true);
    ctx.closePath();
  }
}
// 평면도를 180도 돌려 보여 주므로(무대가 위), 그림판에 쓰는 글자는 미리 180도 돌려 써야 바로 보인다
const upright = (ctx, x, y, draw) => { ctx.save(); ctx.translate(x, y); ctx.rotate(Math.PI); draw(); ctx.restore(); };
const rgba = (rgb, alpha) => `rgba(${rgb[0]},${rgb[1]},${rgb[2]},${alpha})`;
const SCALE = .5, MARK_GAP = 64, MARK_MIN_RATE = 2; // 그림판 배율, 방향 표식 간격(도면 픽셀)과 표식을 그리는 최소 통과량

// 바탕 그림판: 출발하는 좌석 구역과 길. soft이면 입자가 흐를 물길처럼 옅게, 아니면 띠와 화살촉으로 진하게 그린다.
export function drawFlowOn(canvas, plan) {
  canvas.width = Math.ceil(plan.w * SCALE);
  canvas.height = Math.ceil(plan.h * SCALE);
  const ctx = canvas.getContext("2d"), spot = {}, back = {};
  return (paths, rates, elapsedSeconds, { soft = false } = {}) => {
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    ctx.setTransform(SCALE, 0, 0, SCALE, 0, 0);
    ctx.lineCap = "round";
    ctx.lineJoin = "round";
    // 1) 출발하는 좌석 구역: 그 구역에서 지금 나오는 인원의 색으로 칠한다
    for (const { shape, rate } of sourceRates(paths, rates).values()) {
      if (rate < MIN_RATE) continue;
      const { rgb } = flowStyle(rate);
      traceShape(ctx, plan, shape);
      ctx.fillStyle = rgba(rgb, soft ? .26 : .42);
      ctx.fill();
      ctx.lineWidth = 2;
      ctx.strokeStyle = rgba(rgb, soft ? .5 : .9);
      ctx.stroke();
    }
    if (soft) return; // 사람 입자가 공간을 따라 흐를 때는 출발 구역만 칠하고, 미리 정한 길은 그리지 않는다
    // 2) 길: 통과량이 많을수록 굵고 붉다. 많은 쪽을 위에 그린다
    const live = paths.map((p) => [p, rates[p.key] ?? 0]).filter(([, rate]) => rate >= MIN_RATE).sort((x, y) => x[1] - y[1]);
    for (const [path, rate] of live) {
      const { width, rgb } = flowStyle(rate), first = path.points[0], last = path.points.at(-1);
      ctx.beginPath();
      ctx.moveTo(first.x, first.y);
      for (const p of path.points.slice(1)) ctx.lineTo(p.x, p.y);
      const paint = (alpha) => {
        if (!path.fade) return rgba(rgb, alpha);
        const g = ctx.createLinearGradient(first.x, first.y, last.x, last.y); // 문 밖으로 갈수록 옅어진다
        g.addColorStop(0, rgba(rgb, alpha));
        g.addColorStop(1, rgba(rgb, 0));
        return g;
      };
      ctx.lineWidth = width * (soft ? 1.5 : 2);
      ctx.strokeStyle = paint(soft ? .16 : .2);
      ctx.stroke();
      if (soft) continue;
      ctx.lineWidth = width;
      ctx.strokeStyle = paint(.93);
      ctx.stroke();
    }
    if (soft) return;
    // 3) 방향 표식(화살촉): 출발점에서 도착점 쪽을 가리킨다
    const phase = (elapsedSeconds % 60) / 60;
    ctx.beginPath();
    for (const [path, rate] of live) {
      if (rate < MARK_MIN_RATE) continue;
      const total = lengthsOf(path).at(-1), size = Math.max(4.5, flowStyle(rate).width * .36);
      const gap = total < MARK_GAP ? total : total / Math.round(total / MARK_GAP);
      for (let d = phase * gap; d < total - 2; d += gap) {
        if (d < 6) continue;
        const { x, y } = locate(path, d, spot), tail = locate(path, d - 6, back);
        const len = Math.hypot(x - tail.x, y - tail.y) || 1, ux = (x - tail.x) / len, uy = (y - tail.y) / len;
        ctx.moveTo(x - size * ux - size * .8 * uy, y - size * uy + size * .8 * ux);
        ctx.lineTo(x, y);
        ctx.lineTo(x - size * ux + size * .8 * uy, y - size * uy - size * .8 * ux);
      }
    }
    ctx.lineWidth = 2;
    ctx.strokeStyle = "rgba(255,255,255,.92)";
    ctx.stroke();
  };
}

// 입자 그림판: 매 장면 앞 장면을 조금씩 지워 입자 뒤로 꼬리가 남게 한다(물줄기처럼 보임).
export function drawParticlesOn(canvas, plan) {
  canvas.width = Math.ceil(plan.w * SCALE);
  canvas.height = Math.ceil(plan.h * SCALE);
  const ctx = canvas.getContext("2d");
  let shown = null;
  return (particles, rates) => {
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    if (shown !== particles) { ctx.clearRect(0, 0, canvas.width, canvas.height); shown = particles; }
    ctx.globalCompositeOperation = "destination-out";
    ctx.fillStyle = "rgba(0,0,0,.2)";
    ctx.fillRect(0, 0, canvas.width, canvas.height);
    ctx.globalCompositeOperation = "source-over";
    ctx.setTransform(SCALE, 0, 0, SCALE, 0, 0);
    const colors = particles.paths.map((p) => rgba(flowStyle(rates[p.key] ?? 0).rgb, .95));
    let last = -1;
    for (let i = 0; i < particles.count; i++) {
      const p = particles.path[i];
      if (p !== last) { ctx.fillStyle = colors[p]; last = p; }
      const { x, y } = particles.locate(i);
      ctx.fillRect(x - 2.6, y - 2.6, 5.2, 5.2);
    }
  };
}

// ---------------------------------------------------------------- 혼잡 표시
// 계산 모델에서 줄이 선 곳을 찾는다. queues: {선 key: 지금 기다리는 인원}. 줄은 그 선의 들머리(출입구·계단·문 앞)에 선다.
export const JAM_MIN = 5; // 이 인원 이상 기다리는 곳만 표시
export function jamSpots(paths, queues) {
  const spots = new Map(); // 같은 자리의 줄은 합친다
  for (const p of paths) {
    const q = queues[p.key] ?? 0;
    if (q < JAM_MIN) continue;
    const at = p.shape ? p.points[1] ?? p.points[0] : p.points[0]; // 좌석 구역의 줄은 객석에서 나가는 곳 쪽에
    const id = `${Math.round(at.x / 12)},${Math.round(at.y / 12)},${at.h == null ? "s" : at.h}`;
    const spot = spots.get(id) ?? { x: at.x, y: at.y, h: at.h, people: 0 };
    spot.people += q;
    spots.set(id, spot);
  }
  return [...spots.values()].sort((a, b) => a.people - b.people);
}
export const jamRadius = (people) => 10 + 3.2 * Math.sqrt(people); // 원의 반지름(도면 픽셀)
// 평면도 그림판에 붉은 원으로 그린다(크기 = 기다리는 인원). 바탕 그림(drawFlowOn)을 그린 뒤에 부른다.
export function drawJamsOn(canvas, spots) {
  const ctx = canvas.getContext("2d");
  ctx.setTransform(SCALE, 0, 0, SCALE, 0, 0);
  for (const s of spots) {
    const r = jamRadius(s.people), fill = ctx.createRadialGradient(s.x, s.y, r * .15, s.x, s.y, r);
    fill.addColorStop(0, "rgba(214,40,40,.82)");
    fill.addColorStop(.7, "rgba(230,70,40,.5)");
    fill.addColorStop(1, "rgba(240,120,60,0)");
    ctx.fillStyle = fill;
    ctx.beginPath();
    ctx.arc(s.x, s.y, r, 0, 2 * Math.PI);
    ctx.fill();
    ctx.lineWidth = 2.5;
    ctx.strokeStyle = "rgba(160,20,20,.85)";
    ctx.beginPath();
    ctx.arc(s.x, s.y, r * .72, 0, 2 * Math.PI);
    ctx.stroke();
    if (s.people >= 30) {
      ctx.font = "700 22px system-ui, sans-serif";
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";
      ctx.lineWidth = 5;
      ctx.strokeStyle = "rgba(120,10,10,.9)";
      upright(ctx, s.x, s.y, () => { ctx.strokeText(String(Math.round(s.people)), 0, 0); ctx.fillStyle = "#fff"; ctx.fillText(String(Math.round(s.people)), 0, 0); });
    }
  }
}
