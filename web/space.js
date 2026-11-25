// 돔을 공간으로 본 흐름 그림. 미리 정한 길 없이, 층마다 걸을 수 있는 곳과 벽을 격자로 만들고
// 사람(입자)은 벽을 통과하지 못한 채 "밖까지 걸어서 가장 가까워지는 쪽"으로 움직인다.
//   1층: 플로어, 객석 아래 통로(계단실 6곳 방향), 1층 복도, 1층 문(1-1·1-2·1-3문)
//   2층: 2층 객석, 객석 뒷벽(관중석 출입구 13곳만 열림), 2층 복도, 바깥벽(방풍실 9곳만 열림)
//   3층: 3층 객석. 밖으로 나가는 문이 없어 계단(도면 위치)으로 2층 복도에 내려온다
// 층 사이는 계단으로만 이어진다. 닫은 문은 벽이 된다.
// 벽과 열린 곳의 위치는 1·2·3층 평면도에서 읽은 방위각·거리(id_map.csv)와 아래 반지름으로 만든 개략 형상이다.
// 이 그림은 흐름의 모양을 보여 주는 표현이고, 퇴장 시간과 문별 인원은 계산 모델(egress.js)의 값이다.
// 어디로 나갈지는 계산 모델을 따른다: 입자마다 모델이 그 구역에 정한 첫 출입구·계단(·플로어 계단실)과 나갈 문을 배정받아,
// 먼저 그 출입구·계단까지, 그다음 그 문까지 걸어서 가까워지는 쪽으로 움직인다. 그래서 문별 입자 비율이 모델의 문별 인원 비율과 같다.
// (줄 서기와 걷는 시간은 그리지 않는다. 줄은 혼잡 원으로 따로 표시한다.)
import { PX_PER_M, LEVEL, flowStyle, inBlock } from "./flow.js";
import { OUT } from "./egress.js";

export const CELL = 6; // 격자 한 칸(도면 픽셀, 약 0.7m)
// 건물 중심에서의 거리(도면 픽셀). 평면도와 3D 모델에서 잰 값
const R = {
  floor: 195, // 플로어 가장자리
  standIn: 215, standOut: 372, // 2층 객석
  hallIn: 396, hallOut: 532, // 2층 복도(객석 뒷벽 372~396, 바깥벽 532~)
  upperIn: 380, upperOut: 470, // 3층 객석
  ring: 455, ringHalf: 14, // 1층 복도
  exit: 566, far: 600, // 이보다 바깥은 건물 밖
};
const OPENING = 12; // 열린 곳의 반폭(도면 픽셀, 약 1.4m)
const STAIR_PX = { core: 12 * PX_PER_M, upper: 15 * PX_PER_M }; // 계단을 걷는 거리: 1층↔2층 계단실, 3층→2층 계단
const SPEED = 80; // 입자 속도(도면 픽셀/초). 보기 좋게 빠르게 한 값

// 층별 공간과 "밖까지 걸어가는 거리"를 만든다.
// plan: {w, h, center, doors: {문: [x, y]}, levels: {1층 문: 높이}}, nodes: {점ID: {deg, r}}
// closed: 닫은 문, floorExits: 플로어 관객이 쓸 수 있는 둘레 계단실(없으면 전부)
export function makeSpace(plan, nodes, { closed = new Set(), floorExits = null } = {}) {
  const W = Math.ceil(plan.w / CELL), H = Math.ceil(plan.h / CELL), N = W * H;
  const [cx, cy] = plan.center;
  const walk = new Uint8Array(3 * N), exit = new Uint8Array(3 * N), jump = new Int32Array(3 * N).fill(-1);
  const polar = (r, deg) => [cx + r * Math.sin((deg * Math.PI) / 180), cy - r * Math.cos((deg * Math.PI) / 180)];
  const cellOf = ([x, y]) => Math.floor(y / CELL) * W + Math.floor(x / CELL);
  const bearing = ([x, y]) => ((Math.atan2(x - cx, -(y - cy)) * 180) / Math.PI + 360) % 360;
  // 중심에서 deg 방향으로 뻗은 띠(r0~r1, 반폭 half) 안인지
  const onRay = (x, y, deg, r0, r1, half) => {
    const a = (deg * Math.PI) / 180, ux = Math.sin(a), uy = -Math.cos(a), dx = x - cx, dy = y - cy, along = dx * ux + dy * uy;
    return along >= r0 && along <= r1 && Math.abs(dx * uy - dy * ux) <= half;
  };
  const named = (pattern) => Object.entries(nodes).filter(([id]) => pattern.test(id));
  const portals = named(/^P2-/).map(([, n]) => n.deg);
  const cores = named(/^FX-/);
  const floorCores = cores.filter(([id]) => !floorExits || floorExits.includes(id));
  const doors = Object.entries(plan.doors).map(([id, p]) => ({ id, deg: bearing(p), low: plan.levels?.[id] != null, open: !closed.has(id) }));
  const exitOf = new Map(); // 출구 칸 → 그 칸이 속한 문
  const leave = (c, id) => { exit[c] = 1; exitOf.set(c, id); };

  for (let j = 0; j < H; j++) for (let i = 0; i < W; i++) {
    const x = (i + .5) * CELL, y = (j + .5) * CELL, r = Math.hypot(x - cx, y - cy), c = j * W + i;
    // 1층: 플로어, 객석 아래 통로, 1층 복도, 열린 1층 문
    if (r <= R.floor || Math.abs(r - R.ring) <= R.ringHalf
        || floorCores.some(([, n]) => onRay(x, y, n.deg, R.floor, Math.max(n.r, R.ring), OPENING))
        || cores.some(([, n]) => onRay(x, y, n.deg, Math.min(n.r, R.ring) - 2, Math.max(n.r, R.ring) + 2, OPENING))) walk[c] = 1;
    for (const d of doors) if (d.low && d.open && onRay(x, y, d.deg, R.ring, R.far, OPENING)) { walk[c] = 1; if (r > R.exit) leave(c, d.id); }
    // 2층: 객석, 뒷벽의 관중석 출입구, 복도, 바깥벽의 열린 방풍실
    if ((r >= R.standIn && r <= R.standOut) || (r >= R.hallIn && r <= R.hallOut)
        || (r > R.standOut && r < R.hallIn && portals.some((deg) => onRay(x, y, deg, R.standOut - 4, R.hallIn + 4, OPENING)))) walk[N + c] = 1;
    for (const d of doors) if (!d.low && d.open && onRay(x, y, d.deg, R.hallOut - 6, R.far, OPENING)) { walk[N + c] = 1; if (r > R.exit) leave(N + c, d.id); }
    // 3층: 객석
    if (r >= R.upperIn && r <= R.upperOut) walk[2 * N + c] = 1;
  }
  // 층 사이 계단: 그 칸에 서면 다른 층의 칸으로 넘어갈 수 있다
  const cost = new Float32Array(3 * N);
  const link = (from, to, px) => { if (walk[from] && walk[to]) { jump[from] = to; cost[from] = px; } };
  for (const [, n] of named(/^S3-/)) {
    link(2 * N + cellOf(polar(Math.min(Math.max(n.r, R.upperIn + 4), R.upperOut - 4), n.deg)), N + cellOf(polar(Math.max(n.r, R.hallIn + 6), n.deg)), STAIR_PX.upper);
  }
  for (const [, n] of cores) {
    const at = cellOf(polar(n.r, n.deg));
    link(at, N + at, STAIR_PX.core); // 1층 → 2층
    link(N + at, at, STAIR_PX.core); // 2층 → 1층
  }
  // 걸어가는 거리: 도착 칸(seeds)에서 거꾸로 퍼뜨린다(벽은 건너지 못하고, 계단은 계단 길이만큼).
  // only에 층(0·1·2)을 주면 그 층 안에서만 퍼뜨리고 그 층 크기(N)의 배열을 돌려준다.
  const into = new Map(); // 도착 칸 → 그 칸으로 넘어오는 계단 칸들
  jump.forEach((to, from) => { if (to >= 0) { if (!into.has(to)) into.set(to, []); into.get(to).push(from); } });
  const DIAGONAL = CELL * Math.SQRT2;
  function spread(seeds, only = -1) {
    const base = only < 0 ? 0 : only * N, f = new Float32Array(only < 0 ? 3 * N : N).fill(Infinity);
    const heap = []; // [거리, 칸] 최소 힙. 넣는 거리는 배열에 담기는 값과 똑같게 단정밀도로 맞춘다
    const push = (d, c) => { heap.push([d, c]); let i = heap.length - 1; while (i > 0) { const p = (i - 1) >> 1; if (heap[p][0] <= heap[i][0]) break; [heap[p], heap[i]] = [heap[i], heap[p]]; i = p; } };
    const pop = () => {
      const top = heap[0], last = heap.pop();
      if (heap.length) {
        heap[0] = last;
        for (let i = 0; ;) { const l = 2 * i + 1, r = l + 1; let m = i; if (l < heap.length && heap[l][0] < heap[m][0]) m = l; if (r < heap.length && heap[r][0] < heap[m][0]) m = r; if (m === i) break; [heap[m], heap[i]] = [heap[i], heap[m]]; i = m; }
      }
      return top;
    };
    for (const c of seeds) { f[c - base] = 0; push(0, c); }
    while (heap.length) {
      const [d, c] = pop();
      if (d > f[c - base]) continue;
      const level = Math.floor(c / N), local = c - level * N, i = local % W, j = (local - i) / W;
      const relax = (to, step) => { const nd = Math.fround(d + step); if (nd < f[to - base]) { f[to - base] = nd; push(nd, to); } };
      for (let dj = -1; dj <= 1; dj++) for (let di = -1; di <= 1; di++) {
        if (!di && !dj) continue;
        const ni = i + di, nj = j + dj;
        if (ni < 0 || nj < 0 || ni >= W || nj >= H) continue;
        const to = level * N + nj * W + ni;
        if (!walk[to]) continue;
        // 대각선으로 벽 모서리를 스쳐 지나가지 못하게 한다
        if (di && dj && (!walk[level * N + j * W + ni] || !walk[level * N + nj * W + i])) continue;
        relax(to, di && dj ? DIAGONAL : CELL);
      }
      if (only < 0) for (const from of into.get(c) ?? []) relax(from, cost[from]);
    }
    return f;
  }
  const dist = spread(exitOf.keys()); // 어느 문이든 밖까지
  // 문 하나까지 걸어가는 거리(세 층 전체). 처음 쓸 때 만든다. 닫혔거나 도면에 없는 문은 null
  const toDoor = new Map();
  function fieldTo(door) {
    if (!toDoor.has(door)) {
      const cells = [...exitOf].filter(([, id]) => id === door).map(([c]) => c);
      toDoor.set(door, cells.length ? spread(cells) : null);
    }
    return toDoor.get(door);
  }
  // 계산 모델에서 좌석 구역이 처음 가는 점(2층 관중석 출입구·3층 계단·플로어 둘레 계단실)까지, 같은 층 안에서 걸어가는 거리.
  // {f: 그 층 크기의 거리 배열, level: 층, stair: 닿으면 반드시 계단으로 내려가야 하는지}. 갈 수 없는 점은 null
  const toNode = new Map();
  function fieldNear(id) {
    if (!toNode.has(id)) {
      const n = nodes[id], level = !n ? -1 : /^P2-/.test(id) ? 1 : /^S3-/.test(id) ? 2 : /^FX-/.test(id) ? 0 : -1;
      const at = level < 0 ? -1 : level * N + cellOf(
        level === 1 ? polar((R.standOut + R.hallIn) / 2, n.deg) // 객석 뒷벽의 열린 곳 한가운데
          : level === 2 ? polar(Math.min(Math.max(n.r, R.upperIn + 4), R.upperOut - 4), n.deg) // 위에서 계단을 놓은 칸
            : polar(n.r, n.deg));
      toNode.set(id, at >= 0 && walk[at] ? { f: spread([at], level), level, stair: level === 2 } : null);
    }
    return toNode.get(id);
  }
  return { W, H, N, walk, exit, exitOf, jump, dist, plan, fieldTo, fieldNear };
}

// 좌석 구역 모양 안의 임의의 한 점
function pointIn(shape, plan) {
  if (shape.kind === "rect") {
    // 플로어 블록: 깎은 모서리와 가운데 돌출 무대 자리는 피한다
    for (let k = 0; ; k++) {
      const p = [shape.x + Math.random() * shape.w, shape.y + Math.random() * shape.h];
      if (k >= 20 || inBlock(shape, p[0], p[1])) return p;
    }
  }
  if (shape.kind === "dot") return [shape.x + (Math.random() - .5) * shape.r, shape.y + (Math.random() - .5) * shape.r];
  const r = Math.sqrt(shape.r0 ** 2 + Math.random() * (shape.r1 ** 2 - shape.r0 ** 2)), a = ((shape.a0 + Math.random() * (shape.a1 - shape.a0)) * Math.PI) / 180;
  return [plan.center[0] + r * Math.sin(a), plan.center[1] - r * Math.cos(a)];
}

// 계산 모델의 갈 곳 비율(hops: 점 → [[다음 점, 비율], ...])을 끝까지 따라가, 어느 점에서 출발하면 어느 문으로 얼마씩 나가는지 구한다
export function doorShares(hops) {
  const memo = new Map();
  const visit = (node) => {
    if (memo.has(node)) return memo.get(node);
    const out = new Map();
    memo.set(node, out);
    for (const [next, share] of hops[node] ?? []) {
      if (next === OUT) out.set(node, (out.get(node) ?? 0) + share);
      else for (const [door, part] of visit(next)) out.set(door, (out.get(door) ?? 0) + share * part);
    }
    return out;
  };
  return visit;
}
// [값, 무게, ...] 목록에서 무게에 비례해 한 항목을 고른다
function pickBy(pairs) {
  let total = 0;
  for (const p of pairs) total += p[1];
  let at = Math.random() * total;
  for (const p of pairs) { at -= p[1]; if (at <= 0) return p; }
  return pairs.at(-1);
}

// 공간 안을 움직이는 사람 입자. 좌석 구역에서 그 구역의 출발량에 비례해 생기고, 밖에 닿으면 사라진다.
// 입자 수는 흐름의 상대적 크기를 보여 주는 표현이며 입자 하나가 한 사람은 아니다.
// hops(계산 모델의 routes)를 주면 입자마다 모델대로 첫 출입구·계단과 나갈 문을 배정한다. 없으면 가장 가까운 출구로 간다.
// assigned({routesBy, zoneGate}: 모델의 구역별 출구 배정)를 주면 배정된 구역의 입자는 배정 게이트로 가는 길을 따른다
// (배정을 따르는 비율이 1보다 작은 조건도 그림에서는 모두 따르는 것으로 그린다).
export function makeCrowd(space, max = 6000, hops = null, assigned = null) {
  const { W, H, N, walk, exit, exitOf, jump, dist } = space, plan = space.plan;
  const x = new Float32Array(max), y = new Float32Array(max), tx = new Float32Array(max), ty = new Float32Array(max);
  const level = new Uint8Array(max), credit = new Map();
  // 입자별 갈 곳: via는 먼저 닿을 점(nears의 번호, 닿았거나 없으면 -1), goal은 나갈 문(goals의 번호, 없으면 -1 = 가장 가까운 출구)
  const via = new Int16Array(max), goal = new Int16Array(max);
  const nears = [], goals = [], nearAt = new Map(), goalAt = new Map(), sharesOf = hops && doorShares(hops), doorsFrom = new Map();
  const sharesBy = Object.fromEntries(Object.entries(assigned?.routesBy ?? {}).map(([gate, route]) => [gate, doorShares(route)]));
  const gateOf = (zone) => { // 구역ID에 맞는 가장 긴 접두어의 배정 게이트(없으면 "")
    let best = "";
    for (const prefix of Object.keys(assigned?.zoneGate ?? {})) if (zone?.startsWith(prefix) && prefix.length > best.length) best = prefix;
    return best ? assigned.zoneGate[best] : "";
  };
  const indexIn = (list, memo, id, make) => {
    if (!memo.has(id)) { const made = make(id); memo.set(id, made ? list.push(made) - 1 : -1); }
    return memo.get(id);
  };
  const outBy = {}; // 문 → 그 문으로 나간 입자 수
  let count = 0, made = 0; // 지금 있는 입자 수, 지금까지 만든 입자 수
  const cellAt = (i) => level[i] * N + Math.floor(y[i] / CELL) * W + Math.floor(x[i] / CELL);
  const hop = (i, to) => { // 계단: 다른 층의 이어진 자리로
    const tl = Math.floor(to / N), tlocal = to - tl * N;
    level[i] = tl;
    x[i] = tx[i] = (tlocal % W + .5) * CELL;
    y[i] = ty[i] = (Math.floor(tlocal / W) + .5) * CELL;
    return true;
  };
  // 지금 칸에서 갈 곳에 더 가까운 이웃 칸을 고른다. 비슷하게 가까운 칸이 여럿이면 나눠 가서 공간에 퍼진다
  function aim(i) {
    const c = cellAt(i), lv = level[i], local = c - lv * N, ci = local % W, cj = (local - ci) / W;
    if (exit[c]) { const door = exitOf.get(c); outBy[door] = (outBy[door] ?? 0) + 1; return false; }
    let f = null, base = 0;
    if (via[i] >= 0) {
      // 1단계: 모델이 정한 첫 출입구·계단까지(같은 층 안에서)
      const near = nears[via[i]], here = near.level === lv ? near.f[local] : Infinity;
      if (here > 0 && here < Infinity) { f = near.f; base = lv * N; }
      else {
        via[i] = -1;
        if (here === 0 && near.stair && jump[c] >= 0) return hop(i, jump[c]); // 3층 계단에 닿으면 그 계단으로 내려간다
      }
    }
    if (!f) f = goal[i] >= 0 ? goals[goal[i]] : dist; // 2단계: 배정받은 문까지
    const here = f[c - base];
    if (here === Infinity) return false;
    if (!base && jump[c] >= 0 && f[jump[c]] < here) return hop(i, jump[c]);
    let best = Infinity, total = 0;
    const options = [];
    for (let dj = -1; dj <= 1; dj++) for (let di = -1; di <= 1; di++) {
      if (!di && !dj) continue;
      const ni = ci + di, nj = cj + dj;
      if (ni < 0 || nj < 0 || ni >= W || nj >= H) continue;
      const to = lv * N + nj * W + ni, d = f[to - base];
      if (!walk[to] || d >= here) continue;
      if (di && dj && (!walk[lv * N + cj * W + ni] || !walk[lv * N + nj * W + ci])) continue;
      options.push(to);
      if (d < best) best = d;
    }
    if (!options.length) return false;
    const weights = options.map((to) => { const w = Math.exp(-(f[to - base] - best) / (CELL * .8)); total += w; return w; });
    let pick = Math.random() * total, chosen = options[0];
    for (let k = 0; k < options.length; k++) { pick -= weights[k]; if (pick <= 0) { chosen = options[k]; break; } }
    const tlocal = chosen - lv * N;
    tx[i] = (tlocal % W + .5 + (Math.random() - .5) * .6) * CELL;
    ty[i] = (Math.floor(tlocal / W) + .5 + (Math.random() - .5) * .6) * CELL;
    return true;
  }
  const drop = (i) => { count--; x[i] = x[count]; y[i] = y[count]; tx[i] = tx[count]; ty[i] = ty[count]; level[i] = level[count]; via[i] = via[count]; goal[i] = goal[count]; };
  // 새 입자의 갈 곳: 그 구역에서 지금 나가는 양에 비례해 첫 점을 고르고, 그 점에서 모델이 문별로 나누는 비율대로 문을 고른다
  function assign(i, source) {
    via[i] = goal[i] = -1;
    if (!sharesOf || !source.outs?.length) return;
    const [first, , zone] = pickBy(source.outs), gate = gateOf(zone), from = `${gate}|${first}`;
    if (!doorsFrom.has(from)) doorsFrom.set(from, [...(sharesBy[gate] ?? sharesOf)(first)]);
    const door = pickBy(doorsFrom.get(from))?.[0];
    via[i] = indexIn(nears, nearAt, first, space.fieldNear);
    goal[i] = door == null ? -1 : indexIn(goals, goalAt, door, space.fieldTo);
  }
  return {
    space, x, y, level, outBy,
    get count() { return count; },
    get made() { return made; },
    // sources: [{shape, rate, outs}] — shape.tier(1·2·3층)에 있는 구역에서 분당 rate명이 출발, dt: 지난 시간(초).
    // outs: [[그 구역에서 처음 가는 점, 분당 인원], ...] (sourceRates가 만든다)
    step(sources, dt) {
      const stride = SPEED * dt;
      for (let i = 0; i < count; i++) {
        const dx = tx[i] - x[i], dy = ty[i] - y[i], d = Math.hypot(dx, dy);
        if (d > stride) { x[i] += (dx / d) * stride; y[i] += (dy / d) * stride; continue; }
        x[i] = tx[i]; y[i] = ty[i];
        if (!aim(i)) { drop(i); i--; }
      }
      let all = 0;
      for (const s of sources) all += s.rate;
      const perRate = Math.min(.9, (max * .07) / Math.max(1, all)); // 입자가 넘치지 않게
      for (const s of sources) {
        let c = Math.min(3, (credit.get(s.shape) ?? 0) + s.rate * perRate * dt);
        while (c >= 1 && count < max) {
          c--;
          for (let attempt = 0; attempt < 4; attempt++) {
            const [px, py] = pointIn(s.shape, plan), lv = s.shape.tier - 1;
            const at = lv * N + Math.floor(py / CELL) * W + Math.floor(px / CELL);
            if (!walk[at] || dist[at] === Infinity) continue;
            x[count] = tx[count] = px; y[count] = ty[count] = py; level[count] = lv;
            assign(count, s);
            count++; made++;
            break;
          }
        }
        credit.set(s.shape, c);
      }
    },
    // i번째 입자가 서 있는 칸(층 포함)
    cell: cellAt,
  };
}

// 입자가 몰린 정도 → 색. 한 칸 주변에 많이 모일수록 붉다(0~50 눈금을 그대로 쓴다)
const crowdColors = Array.from({ length: 9 }, (_, n) => flowStyle(9 + n * 5.5).rgb); // 옅은 파랑에서 시작(너무 짙지 않게)
const BLOCK = CELL * 4; // 몰림을 세는 칸(약 2.9m). 넓게 세야 입자 색이 장면마다 깜빡이지 않는다
function densities(crowd, counts) {
  counts.fill(0);
  const { W, N } = crowd.space;
  for (let i = 0; i < crowd.count; i++) counts[crowd.level[i] * N + Math.floor(crowd.y[i] / BLOCK) * W + Math.floor(crowd.x[i] / BLOCK)]++;
  return (i) => crowdColors[Math.min(8, counts[crowd.level[i] * N + Math.floor(crowd.y[i] / BLOCK) * W + Math.floor(crowd.x[i] / BLOCK)] >> 2)];
}

const BLOB = 13; // 얼룩 반지름(도면 픽셀)
const blobs = new Map();
function blob(rgb) {
  if (!blobs.has(rgb)) {
    const c = document.createElement("canvas");
    c.width = c.height = 32;
    const g = c.getContext("2d"), fill = g.createRadialGradient(16, 16, 0, 16, 16, 16);
    fill.addColorStop(0, `rgba(${rgb[0]},${rgb[1]},${rgb[2]},.2)`);
    fill.addColorStop(.5, `rgba(${rgb[0]},${rgb[1]},${rgb[2]},.09)`);
    fill.addColorStop(1, `rgba(${rgb[0]},${rgb[1]},${rgb[2]},0)`);
    g.fillStyle = fill;
    g.fillRect(0, 0, 32, 32);
    blobs.set(rgb, c);
  }
  return blobs.get(rgb);
}

// 평면도 위 입자 그림판: 매 장면 앞 장면을 조금씩 지워 꼬리가 남게 한다(물줄기처럼 보임). 세 층을 겹쳐 그린다.
export function drawCrowdOn(canvas, plan, scale = .5) {
  canvas.width = Math.ceil(plan.w * scale);
  canvas.height = Math.ceil(plan.h * scale);
  const ctx = canvas.getContext("2d");
  let shown = null, counts = null;
  return (crowd) => {
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    if (shown !== crowd) { ctx.clearRect(0, 0, canvas.width, canvas.height); shown = crowd; counts = new Uint16Array(3 * crowd.space.N); }
    ctx.globalCompositeOperation = "destination-out";
    ctx.fillStyle = "rgba(0,0,0,.13)"; // 천천히 지워 물줄기가 이어져 보이게
    ctx.fillRect(0, 0, canvas.width, canvas.height);
    ctx.globalCompositeOperation = "source-over";
    ctx.setTransform(scale, 0, 0, scale, 0, 0);
    const colorOf = densities(crowd, counts);
    // 점 하나하나가 아니라 부드럽게 번지는 얼룩을 겹쳐, 사람이 많은 곳일수록 짙은 물결처럼 보이게 한다
    for (let i = 0; i < crowd.count; i++) ctx.drawImage(blob(colorOf(i)), crowd.x[i] - BLOB, crowd.y[i] - BLOB, BLOB * 2, BLOB * 2);
  };
}

// 3D용: i번째 입자의 높이(m)와 색. heightAt은 3D 모델 표면 높이(객석)를 돌려주는 함수
export function crowdLook(crowd) {
  const counts = new Uint16Array(3 * crowd.space.N), [cx, cy] = crowd.space.plan.center;
  return (heightAt) => {
    const colorOf = densities(crowd, counts);
    return (i) => {
      const lv = crowd.level[i], px = crowd.x[i], py = crowd.y[i];
      const h = lv === 0 ? LEVEL.floor : lv === 1 && Math.hypot(px - cx, py - cy) > R.standOut + 10 ? LEVEL.concourse : Math.max(LEVEL.floor, heightAt(px, py));
      return { h, rgb: colorOf(i) };
    };
  };
}
