// KSPO DOME 퇴장 계산 모델 v1 (브라우저용).
// model/egress.py와 같은 계산입니다. 둘 중 하나를 고치면 다른 쪽도 같이 고치고
// `node web/egress.test.mjs`로 결과가 같은지 확인하세요.

export const OUT = "OUT";

export const DEFAULT_PARAMS = {
  dt_s: 5,
  specific_flow: { 평지: 1.3, 문: 1.3, 계단: 1.0 },
  boundary_m: 0.15,
  speed_mps: { 평지: 1.0, 문: 1.0, 계단: 0.7 },
  premove_min: [0, 10],
  scenarios: { S0: { 설명: "기본" } },
};

// ---------------------------------------------------------------- 입력

export function parseCSV(text) {
  const lines = text.replace(/^﻿/, "").trim().split(/\r?\n/);
  const header = lines[0].split(",").map((h) => h.trim());
  return lines.slice(1).filter(Boolean).map((line) => {
    const cells = line.split(",");
    return Object.fromEntries(header.map((h, i) => [h, (cells[i] ?? "").trim()]));
  });
}

export function readSeats(rows) {
  const zones = {};
  for (const r of rows) {
    const sold = !["N", "0", "아니오", "미판매"].includes((r["판매여부"] ?? "Y").toUpperCase());
    zones[r["구역ID"]] = sold ? Number(r["좌석수"]) : 0;
  }
  return zones;
}

export function readLinks(rows) {
  return rows.map((r) => {
    if (!["평지", "계단", "문"].includes(r["종류"])) throw new Error(`links.csv 종류 오류: ${r["종류"]}`);
    return { a: r["출발점"], b: r["도착점"], length_m: Number(r["길이_m"]), width_m: Number(r["폭_m"]), kind: r["종류"] };
  });
}

export function mergeParams(user) {
  const p = structuredClone(DEFAULT_PARAMS);
  for (const [k, v] of Object.entries(user ?? {})) {
    if (v && typeof v === "object" && !Array.isArray(v) && typeof p[k] === "object" && !Array.isArray(p[k]) && k !== "scenarios") {
      Object.assign(p[k], v);
    } else {
      p[k] = v;
    }
  }
  return p;
}

// ---------------------------------------------------------------- 경로

export const ROUTE_TOLERANCE_M = 5.0; // 이 거리 차이 안의 길은 똑같이 가까운 길로 보고 나눠 감

// 점마다 OUT 쪽 다음 점과 나눠 가는 비율 (model/egress.py next_hops와 같음)
export function nextHops(net, closed, params) {
  const adj = new Map();
  const add = (x, y, link) => {
    if (!adj.has(x)) adj.set(x, []);
    adj.get(x).push([y, link]);
  };
  for (const l of net.links) {
    add(l.a, l.b, l);
    add(l.b, l.a, l);
  }
  const dist = new Map([[OUT, 0]]);
  const done = new Set();
  while (true) {
    let node = null;
    let best = Infinity;
    for (const [n, d] of dist) {
      if (!done.has(n) && (d < best || (d === best && node !== null && n < node))) {
        best = d;
        node = n;
      }
    }
    if (node === null) break;
    done.add(node);
    for (const [other, link] of adj.get(node) ?? []) {
      if (closed.has(other)) continue;
      const nd = best + link.length_m;
      if (nd < (dist.get(other) ?? Infinity)) dist.set(other, nd);
    }
  }
  for (const zone of Object.keys(net.zones)) {
    if (!dist.has(zone)) throw new Error(`${zone}에서 OUT까지 갈 수 있는 길이 없습니다 (닫힌 문: ${[...closed].join(", ")})`);
  }
  const capacity = (l) => params.specific_flow[l.kind] * Math.max(l.width_m - 2 * params.boundary_m, 0);
  const hops = {};
  for (const [node, d] of dist) {
    if (node === OUT) continue;
    const cands = (adj.get(node) ?? [])
      .filter(([o, l]) => dist.has(o) && dist.get(o) < d && dist.get(o) + l.length_m <= d + ROUTE_TOLERANCE_M)
      .map(([o, l]) => [o, capacity(l)]);
    const total = cands.reduce((s, c) => s + c[1], 0);
    hops[node] = cands
      .map(([o, c]) => [o, total > 0 ? c / total : 1 / cands.length])
      .sort((x, y) => (x[0] < y[0] ? -1 : x[0] > y[0] ? 1 : 0));
  }
  return hops;
}

// ---------------------------------------------------------------- 계산

export function departureWeights(steps, profile = "uniform") {
  if (profile === "uniform") return Array(steps).fill(1);
  if (profile !== "centered") throw new Error(`알 수 없는 출발 분포: ${profile}`);
  const cdf = (x) => x <= 0.5 ? 2 * x * x : 1 - 2 * (1 - x) ** 2;
  return Array.from({ length: steps }, (_, i) => steps * (cdf((i + 1) / steps) - cdf(i / steps)));
}

export const FLOOR_GRID = 3; // 플로어 블록을 가로·세로 몇 칸으로 나눠 칸마다 출구까지 거리를 잴지
export const FLOOR_AISLE_M = [20.0, 4.0]; // [가정 F] 플로어 블록 → 플로어 출구까지 평지 통로의 길이·폭(m)

// 'S01~S15' → S01…S15
function sectionsOf(spec) {
  if (!spec.includes("~")) return new Set([spec]);
  const [a, b] = spec.split("~").map((x) => Number(x.slice(1)));
  const out = new Set();
  for (let n = a; n <= b; n++) out.add(`S${String(n).padStart(2, "0")}`);
  return out;
}

// 공연별 좌석 배치를 구역 인원과 선에 반영 (model/egress.py show_layout과 같음)
// - 제외_구역: 구역ID 둘째 칸(S16)이나 플로어 블록 이름(F1)이 목록에 있으면 0명
// - 구역_인원 {구역: 명}: 그 공연에서 해당 구역에 앉은 인원. 출입구별 배분 비율은 seats.csv를 따름.
//   'S01~S15'처럼 묶음으로 주면 그 묶음의 좌석 수에 비례해 나눔(구역군_인원이라는 이름으로 줘도 같음)
// - 플로어 {블록: {좌석, 위치: [동쪽 m, 북쪽 m]}}: 플로어는 공간으로 본다. 블록 위치에서 쓸 수 있는 둘레 출구
//   (플로어_출구, 없으면 params.floor_exits 전부)마다 실제 거리(+그 출구의 통로 길이 floor_passages[출구].길이_m, 없으면 floor_tunnel_m)만큼의 길을 놓음. 구역 이름 'Z1-블록-FX'
//   "위치" 대신 "출구": 점 하나만 주면 그 점으로 가는 통로 하나만 놓음(구역 이름 'Z1-블록-출구')
// - 플로어_인원: 플로어 관객 수를 직접 줄 때. 플로어 블록이 있으면 블록 좌석 수에 비례해 이 인원으로 맞추고,
//   블록이 없으면 params.플로어_기본경로의 플로어 구역(게이트 홀로 바로 이어지는 가정 경로)에 똑같이 나눔
// - 관객_수: 구역_인원·플로어 인원을 먼저 채우고 남은 인원을 나머지 판매 좌석에 좌석 수 비례로 나눔
export function showLayout(net, scenario, params = null) {
  const excl = new Set(scenario["제외_구역"] ?? []);
  const sectionOf = (z) => z.split("-")[1];
  let zones = Object.fromEntries(Object.entries(net.zones).map(([z, n]) => [z, excl.has(sectionOf(z)) ? 0 : n]));
  let links = net.links;
  const fixed = new Set();
  for (const [section, people] of Object.entries({ ...(scenario["구역군_인원"] ?? {}), ...(scenario["구역_인원"] ?? {}) })) {
    const wanted = sectionsOf(section);
    if (!Object.keys(net.zones).some((z) => wanted.has(sectionOf(z)))) throw new Error(`구역_인원의 ${section} 구역이 좌석 자료에 없습니다.`);
    const members = Object.keys(net.zones).filter((z) => wanted.has(sectionOf(z)) && !excl.has(sectionOf(z)));
    if (!members.length) continue;
    const seats = members.reduce((s, z) => s + net.zones[z], 0);
    for (const z of members) {
      zones[z] = Number(people) * (seats ? net.zones[z] / seats : 1 / members.length);
      fixed.add(z);
    }
  }
  const floorN = scenario["플로어_인원"] == null || scenario["플로어_인원"] === "" ? null : Number(scenario["플로어_인원"]);
  const blocks = Object.entries(scenario["플로어"] ?? {}).filter(([block]) => !excl.has(block));
  if (blocks.length) {
    const nodes = new Set(net.links.flatMap((l) => [l.a, l.b]));
    links = [...net.links];
    const exits = params?.floor_exits ?? {}, tunnel = Number(params?.floor_tunnel_m ?? 0);
    const passages = params?.floor_passages ?? {}; // 출구별 통로 길이(없으면 floor_tunnel_m)
    const blockSeats = blocks.reduce((sum, [, spec]) => sum + Number(spec["좌석"]), 0);
    const scale = floorN != null && blockSeats ? floorN / blockSeats : 1; // 플로어 인원을 직접 준 경우
    for (const [block, spec] of blocks) {
      if (spec["위치"]) {
        // 블록 크기가 있으면 칸으로 나눠, 칸마다 자기 위치에서 출구까지의 거리를 잰다(같은 블록 안에서도 갈 곳이 갈림)
        const [width, depth] = spec["크기"] ?? [0, 0], n = width || depth ? FLOOR_GRID : 1;
        for (let i = 0; i < n; i++) for (let j = 0; j < n; j++) {
          const zone = n > 1 ? `Z1-${block}-FX${i}${j}` : `Z1-${block}-FX`;
          const x = spec["위치"][0] + ((i + .5) / n - .5) * width, y = spec["위치"][1] + ((j + .5) / n - .5) * depth;
          for (const exit of scenario["플로어_출구"]?.length ? scenario["플로어_출구"] : Object.keys(exits)) {
            if (!nodes.has(exit) || !exits[exit]) throw new Error(`플로어 출구 ${exit}가 연결망에 없습니다.`);
            const dx = exits[exit][0] - x, dy = exits[exit][1] - y;
            const beyond = Number(passages[exit]?.["길이_m"] ?? tunnel);
            links.push({ a: zone, b: exit, length_m: Math.sqrt(dx * dx + dy * dy) + beyond, width_m: FLOOR_AISLE_M[1], kind: "평지" });
          }
          zones[zone] = (Number(spec["좌석"]) * scale) / (n * n);
          fixed.add(zone);
        }
      } else {
        if (!nodes.has(spec["출구"])) throw new Error(`플로어 ${block}의 출구 ${spec["출구"]}가 연결망에 없습니다.`);
        const zone = `Z1-${block}-${spec["출구"]}`;
        links.push({ a: zone, b: spec["출구"], length_m: FLOOR_AISLE_M[0], width_m: FLOOR_AISLE_M[1], kind: "평지" });
        zones[zone] = Number(spec["좌석"]) * scale;
        fixed.add(zone);
      }
    }
  } else if (floorN) {
    const route = params?.["플로어_기본경로"];
    if (!route) throw new Error("params에 '플로어_기본경로' 설정이 없습니다.");
    links = [...net.links];
    const names = Object.keys(route["구역"]);
    for (const name of names) {
      zones[name] = floorN / names.length;
      links.push({ a: name, b: route["구역"][name], length_m: Number(route["길이_m"]), width_m: Number(route["폭_m"]), kind: route["종류"] ?? "평지" });
      fixed.add(name);
    }
  }
  if (scenario["관객_수"] != null) {
    const audience = Number(scenario["관객_수"]);
    if (!Number.isSafeInteger(audience) || audience <= 0) throw new Error("실제 관객 수는 1명 이상의 정수로 입력하세요.");
    let held = 0, rest = 0;
    for (const [z, n] of Object.entries(zones)) fixed.has(z) ? (held += n) : (rest += n);
    if (!(held + rest)) throw new Error("관객을 배정할 판매 좌석을 선택하세요.");
    const [kFixed, kRest] = audience <= held || !rest ? [audience / held, 0] : [1, (audience - held) / rest];
    zones = Object.fromEntries(Object.entries(zones).map(([z, n]) => [z, n * (fixed.has(z) ? kFixed : kRest)]));
  }
  return { zones, links };
}

class PassageQueue {
  constructor() {
    this.batches = [];
    this.size = 0;
  }
  enter(step, route, amount) {
    if (amount <= 0) return;
    let batch = this.batches.at(-1);
    if (!batch || batch.step !== step) {
      batch = { step, routes: new Map(), total: 0 };
      this.batches.push(batch);
    }
    batch.routes.set(route, (batch.routes.get(route) ?? 0) + amount);
    batch.total += amount;
    this.size += amount;
  }
  serve(capacity) {
    const released = new Map();
    let oldest = null;
    while (capacity > 0 && this.batches.length) {
      const batch = this.batches[0];
      const take = Math.min(batch.total, capacity);
      const complete = take === batch.total;
      if (oldest === null && take > 1e-9) oldest = batch.step;
      for (const [route, amount] of batch.routes) {
        const part = complete ? amount : amount * (take / batch.total);
        released.set(route, (released.get(route) ?? 0) + part);
        batch.routes.set(route, amount - part);
      }
      batch.total -= take;
      if (complete) this.batches.shift();
      this.size -= take;
      capacity -= take;
    }
    if (!this.batches.length) this.size = 0;
    return { released, oldest };
  }
}

export function simulate(net, params, scenario = {}, maxHours = 6, { recordQueues = false } = {}) {
  if (scenario["문_폭_m"] != null) {
    // 확인 안 된 외부 문 폭을 바꿔 보는 민감도 시나리오: 종류가 '문'인 선의 폭을 모두 이 값으로
    const w = Number(scenario["문_폭_m"]);
    net = { zones: net.zones, links: net.links.map((l) => (l.kind === "문" ? { ...l, width_m: w } : l)) };
  }
  const has = (k) => Object.keys(scenario[k] ?? {}).length > 0;
  if ((scenario["제외_구역"]?.length ?? 0) > 0 || has("구역_인원") || has("구역군_인원") || has("플로어") || Number(scenario["플로어_인원"] ?? 0) || scenario["관객_수"] != null) {
    net = showLayout(net, scenario, params);
  }
  if (scenario["문_통과량"] != null) {
    // 문 통과량(명/초/m) 민감도: 0.92 경기장 관찰 평균 ~ 1.3 SFPE·IMO 최대
    params = { ...params, specific_flow: { ...params.specific_flow, 문: Number(scenario["문_통과량"]) } };
  }
  const dt = Number(params.dt_s);
  const closed = new Set(scenario["닫는_문"] ?? []);
  const zoneDelay = scenario["구역_출발_지연_분"] ?? {};
  const hops = nextHops(net, closed, params);
  // 정체 모델(선택, model/egress.py와 같음). 없으면 아래 값들이 모두 비어 기존 계산과 똑같다.
  const jam = scenario["정체_모델"] ?? {};
  const aisleRate = jam["좌석_통로_명_초"] ?? {}; // {층: 구역 하나에서 통로로 나올 수 있는 인원(명/초)}
  const hasAisle = Object.keys(aisleRate).length > 0;
  const density = Number(jam["대기_밀도_명_m2"] ?? 0); // 점의 넓이 × 이 값까지만 줄을 설 수 있음
  const dests = jam["목적지"] ?? []; // [{이름, 비율, 문밖_m: {문: 문 밖에서 걸을 거리}}]
  const outsideW = Number(jam["문밖_가중"] ?? 1); // 문을 고를 때 문 밖 거리를 얼마나 따지는지
  // 구역별 출구 배정: {구역 접두어(예: 'Z2-S05'): 게이트 홀(예: 'G-2-2')}. 배정된 관객은 다른 게이트 홀을 닫은 길로만 갑니다.
  const zoneGate = scenario["구역_게이트"] ?? {};
  const halls = [...new Set(net.links.flatMap((l) => [l.a, l.b]).filter((n) => n.startsWith("G-")))].sort();
  const hopsBy = { "": hops };
  for (const gate of [...new Set(Object.values(zoneGate))].sort()) {
    if (!halls.includes(gate)) throw new Error(`배정한 게이트 ${gate}가 연결망에 없습니다`);
    hopsBy[gate] = nextHops(net, new Set([...closed, ...halls.filter((h) => h !== gate)]), params);
  }
  const gateOf = (zone) => {
    let best = "";
    for (const prefix of Object.keys(zoneGate)) if (zone.startsWith(prefix) && prefix.length > best.length) best = prefix;
    return best ? zoneGate[best] : "";
  };
  // 문 고르기: 목적지마다 '건물 안 거리 + 문밖_가중 × 문 밖 거리'가 짧은 문으로 가는 길을 따로 구한다(이동 시간은 원래 길이로 계산)
  const destShare = [];
  const destinationByRoute = new Map();
  const shareSum = dests.reduce((sum, d) => sum + Number(d["비율"] ?? 0), 0);
  dests.forEach((d, k) => {
    if (shareSum <= 0 || !(Number(d["비율"] ?? 0) > 0)) return;
    const far = d["문밖_m"] ?? {};
    const biased = { zones: net.zones, links: net.links.map((l) => (l.a === OUT || l.b === OUT ? { ...l, length_m: l.length_m + outsideW * Number(far[l.b === OUT ? l.a : l.b] ?? 0) } : l)) };
    hopsBy[`D${k}`] = nextHops(biased, closed, params);
    if (d.이름) destinationByRoute.set(`D${k}`, d.이름);
    destShare.push([`D${k}`, Number(d["비율"]) / shareSum]);
  });

  const linkByPair = new Map();
  for (const l of net.links) {
    linkByPair.set(`${l.a}|${l.b}`, l);
    linkByPair.set(`${l.b}|${l.a}`, l);
  }
  const cap = (l) => params.specific_flow[l.kind] * Math.max(l.width_m - 2 * params.boundary_m, 0) * dt;
  const travel = (l) => Math.max(1, Math.ceil(l.length_m / params.speed_mps[l.kind] / dt));
  const key = (pair) => `${pair[0]}|${pair[1]}`;
  const label = (k) => k.replace("|", "→");

  const [p0, p1] = scenario["동시_출발"] ? [0, 0] : scenario.premove_min ?? params.premove_min;
  if (!(p0 >= 0 && p1 >= p0)) throw new Error("출발 범위는 0 이상이고 시작이 끝보다 늦을 수 없습니다.");
  const n = Math.max(1, Math.round(60 * (p1 - p0) / dt));
  const weights = departureWeights(n, scenario.premove_profile);
  const mode = scenario.시차_방식 ?? "개별지연";
  if (!["개별지연", "안내방송"].includes(mode)) throw new Error("시차_방식은 개별지연 또는 안내방송입니다.");
  const readyStart = Math.round(60 * p0 / dt);
  const departures = new Map();
  const push = (m, k, v) => {
    if (!m.has(k)) m.set(k, []);
    m.get(k).push(v);
  };
  const compliance = Number(scenario.시차_안내_준수율 ?? 1);
  if (!(compliance >= 0 && compliance <= 1)) throw new Error("시차 안내 준수율은 0~1입니다.");
  for (const [zone, people] of Object.entries(net.zones)) {
    if (people <= 0) continue;
    let delayS = 0;
    for (const [prefix, v] of Object.entries(zoneDelay)) if (zone.startsWith(prefix)) delayS += 60 * v;
    const firstStep = Math.round((delayS + 60 * p0) / dt);
    const cueStep = Math.ceil(delayS / dt);
    const perStep = people / n;
    const g = gateOf(zone);
    // 배정을 따르는 비율(기본 1). 나머지는 배정 없이 가까운 길로 감
    const follow = g ? Number(scenario["배정_따름_비율"] ?? 1) : 1;
    // 배정이 없는 관객은 목적지 비율대로 나뉘어 각자 문을 고름(정체 모델). 목적지가 없으면 가까운 길로
    const free = destShare.length ? destShare : [["", 1]], rest = g ? 1 - follow : 1;
    for (let i = 0; i < n; i++) {
      const amount = perStep * weights[i];
      const ready = readyStart + i;
      const leave = mode === "안내방송" ? Math.max(ready, cueStep) : firstStep + i;
      const depart = (route, part) => {
        if (delayS && compliance < 1) {
          push(departures, ready, [zone, part * (1 - compliance), route]);
          part *= compliance;
        }
        if (part > 0) push(departures, leave, [zone, part, route]);
      };
      if (g) depart(g, amount * follow);
      if (rest > 0) for (const [route, share] of free) depart(route, amount * rest * share);
    }
  }

  const queues = new Map();
  let queuedSteps = 0;
  const arrivals = new Map(); // 스텝 → [[선, 인원, 배정 게이트]]
  const enqueue = (node, amount, route, step) => {
    for (const [nxt, share] of hopsBy[route][node]) {
      const k = node + "|" + nxt;
      if (!queues.has(k)) queues.set(k, new PassageQueue());
      queues.get(k).enter(step, route, amount * share);
    }
  };
  // 대기 공간(정체 모델): 점에 설 수 있는 인원 = 그 점으로 들어오는 선들의 넓이 × 대기 밀도. 좌석 구역과 OUT은 제한 없음
  const room = new Map();
  if (density > 0) {
    const inflow = new Map();
    for (const table of Object.values(hopsBy)) for (const [node, nexts] of Object.entries(table)) for (const [nxt] of nexts) {
      if (!inflow.has(nxt)) inflow.set(nxt, new Set());
      inflow.get(nxt).add(node);
    }
    for (const [node, sources] of inflow) {
      if (node === OUT || node in net.zones) continue;
      let area = 0;
      for (const a of sources) { const l = linkByPair.get(`${a}|${node}`); area += l.length_m * l.width_m; }
      room.set(node, density * area);
    }
  }
  const transit = new Map(); // 점 → 그 점으로 걸어오는 중인 인원
  const sectionOf = (zone) => zone.split("-").slice(0, 2).join("-");
  const passedMinute = new Map();
  const maxQueue = {};
  const maxWait = {};
  const doorCounts = {};
  const outByStep = [];
  const doorOutByDestination = {};
  const doorOutByStep = {}; // 외부 문 → 스텝별 나간 인원 (공연장 밖 연결에 씀)
  const doorQueueByStep = {}; // 문 앞에서 이 스텝 처리가 끝난 뒤 기다리는 인원
  const linkQueues = recordQueues ? {} : null; // 운영안을 나란히 재생할 때만 모든 통로의 스텝 종료 대기열을 기록
  const linkPassByStep = {}; // 선(출발점|도착점) → 스텝별로 그 선에 들어선 인원 (흐름 그림에 씀)
  const total = Object.values(net.zones).reduce((s, v) => s + v, 0);
  let doneCount = 0;
  const timeline = [];
  const limit = Math.floor((maxHours * 3600) / dt);
  let finished = false;

  for (let step = 0; step < limit; step++) {
    let outNow = 0;
    for (const [k, amount, g] of arrivals.get(step) ?? []) {
      const [a, b] = k.split("|");
      if (room.size) transit.set(b, (transit.get(b) ?? 0) - amount);
      if (b === OUT) {
        outNow += amount;
        doorCounts[a] = (doorCounts[a] ?? 0) + amount;
        const destination = destinationByRoute.get(g);
        if (destination) {
          const byDoor = doorOutByDestination[destination] ??= {};
          const counts = byDoor[a] ??= [];
          counts[step] = (counts[step] ?? 0) + amount;
        }
        (doorOutByStep[a] ??= [])[step] = (doorOutByStep[a][step] ?? 0) + amount;
      } else {
        enqueue(b, amount, g, step);
      }
    }
    arrivals.delete(step);
    for (const [zone, amount, g] of departures.get(step) ?? []) enqueue(zone, amount, g, step);
    departures.delete(step);

    // 정체 모델에서는 '얼마나 보낼 수 있는지'를 먼저 한꺼번에 정한다(선을 보는 순서와 상관없이 같은 결과가 나오게)
    let limitOf = null;
    if (hasAisle || room.size) {
      const want = new Map();
      for (const [k, q] of queues) { const w = q.size; if (w > 1e-9) want.set(k, Math.min(w, cap(linkByPair.get(k)))); }
      if (hasAisle) { // 좌석 통로: 같은 구역에서 나오는 양의 합이 구역의 한도를 넘지 않게 같은 비율로 줄임
        const bySection = new Map();
        for (const [k, v] of want) { const a = k.split("|")[0]; if (a in net.zones) bySection.set(sectionOf(a), (bySection.get(sectionOf(a)) ?? 0) + v); }
        for (const [k, v] of want) {
          const a = k.split("|")[0], total = a in net.zones ? bySection.get(sectionOf(a)) : 0;
          if (total > 0 && aisleRate[a[1]] != null) want.set(k, v * Math.min(1, (Number(aisleRate[a[1]]) * dt) / total));
        }
      }
      if (room.size) { // 대기 공간: 도착할 점에 남은 자리만큼만, 같은 비율로 줄여 보냄. 복도 구간끼리 오가는 것은 막지 않음
        const standing = new Map(), heading = new Map(), blockable = [];
        for (const [k, q] of queues) { const a = k.split("|")[0]; standing.set(a, (standing.get(a) ?? 0) + q.size); }
        for (const k of want.keys()) {
          const [a, b] = k.split("|");
          if (room.has(b) && !(a.startsWith("C-") && b.startsWith("C-"))) { blockable.push(k); heading.set(b, (heading.get(b) ?? 0) + want.get(k)); }
        }
        for (const k of blockable) {
          const b = k.split("|")[1], space = Math.max(0, room.get(b) - (standing.get(b) ?? 0) - (transit.get(b) ?? 0));
          if (heading.get(b) > space) want.set(k, want.get(k) * (space / heading.get(b)));
        }
      }
      limitOf = want;
    }
    let hasLine = false;
    for (const [k, queue] of queues) {
      const waiting = queue.size;
      if (waiting <= 1e-9) continue;
      const l = linkByPair.get(k);
      const c = cap(l);
      const name = label(k);
      const take = limitOf ? limitOf.get(k) ?? 0 : Math.min(waiting, c);
      const remaining = waiting - take;
      const arrive = step + travel(l);
      const { released, oldest } = queue.serve(take);
      if (oldest !== null && oldest < step) maxWait[name] = Math.max(maxWait[name] ?? 0, (step - oldest) * dt);
      for (const [route, amount] of released) push(arrivals, arrive, [k, amount, route]);
      if (queue.size >= 1 - 1e-9) hasLine = true;
      if (room.size) { const b = k.split("|")[1]; transit.set(b, (transit.get(b) ?? 0) + take); }
      if (remaining > 1e-9 && (l.a === OUT || l.b === OUT)) {
        const door = l.a === OUT ? l.b : l.a;
        (doorQueueByStep[door] ??= [])[step] = remaining;
      }
      if (linkQueues && remaining > 1e-9) (linkQueues[k] ??= [])[step] = remaining;
      if (remaining > (maxQueue[name] ?? 0) + 1e-9) {
        maxQueue[name] = remaining;
      }
      (linkPassByStep[k] ??= [])[step] = take;
      passedMinute.set(k, (passedMinute.get(k) ?? 0) + take);
    }
    if (hasLine) queuedSteps++;
    doneCount += outNow;
    outByStep.push(doneCount);

    finished = doneCount >= total - 1e-6 && !departures.size && !arrivals.size && ![...queues.values()].some((q) => q.size > 1e-6);
    if (((step + 1) * dt) % 60 === 0 || finished) {
      const minute = Math.ceil(((step + 1) * dt) / 60);
      const keys = new Set([...passedMinute.keys(), ...[...queues].filter(([, q]) => q.size > 1e-9).map(([k]) => k)]);
      for (const k of keys) {
        timeline.push({
          분: minute,
          선: label(k),
          통과_인원: Math.round((passedMinute.get(k) ?? 0) * 10) / 10,
          대기_인원: Math.round((queues.has(k) ? queues.get(k).size : 0) * 10) / 10,
        });
      }
      passedMinute.clear();
    }
    if (finished) break;
  }
  if (!finished) throw new Error(`${maxHours}시간 안에 퇴장이 끝나지 않았습니다. 폭이 0인 선이 있는지 확인하세요.`);

  const finishS = total ? outByStep.length * dt : 0;
  const i90 = outByStep.findIndex((v) => v >= 0.9 * total);
  return {
    total,
    finishS,
    t90S: total ? (i90 + 1) * dt : 0,
    doorCounts,
    maxQueue,
    maxWait,
    queueDurationS: queuedSteps * dt,
    timeline,
    outByStep,
    doorOutByStep, doorOutByDestination,
    doorQueueByStep,
    ...(recordQueues ? {linkQueues} : {}),
    linkPassByStep,
    dt,
    routes: hops,
    routesBy: hopsBy, // 배정 게이트별 갈 곳 비율('' = 배정 없음)
    zoneGate, // 구역 접두어 → 배정 게이트
    destShare, // 정체 모델: [[목적지 갈래 이름(routesBy의 키), 비율], ...]
  };
}

export function summarize(res, scenarioName, scenario = {}) {
  const top = Object.entries(res.maxWait).sort((a, b) => b[1] - a[1]).slice(0, 5);
  return {
    시나리오: scenarioName,
    설명: scenario["설명"] ?? "",
    총_인원: Math.round(res.total),
    전원_퇴장_분: Math.round((res.finishS / 60) * 10) / 10,
    "90%_퇴장_분": Math.round((res.t90S / 60) * 10) / 10,
    대기열_지속_초: res.queueDurationS,
    최대_대기_초: Math.max(0, ...Object.values(res.maxWait)),
    최대_대기_인원: Math.round(Math.max(0, ...Object.values(res.maxQueue))),
    병목_상위5: top.map(([k, v]) => ({ 선: k, 최대_대기_초: Math.round(v), 최대_대기_인원: Math.round(res.maxQueue[k]) })),
    외부_문별_인원: Object.fromEntries(Object.entries(res.doorCounts).sort().map(([k, v]) => [k, Math.round(v)])),
  };
}
