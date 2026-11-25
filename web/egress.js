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

// 'S01~S15' → S01…S15
function sectionsOf(spec) {
  if (!spec.includes("~")) return new Set([spec]);
  const [a, b] = spec.split("~").map((x) => Number(x.slice(1)));
  const out = new Set();
  for (let n = a; n <= b; n++) out.add(`S${String(n).padStart(2, "0")}`);
  return out;
}

// 공연별 관객 배치 (model/egress.py _apply_audience와 같음)
export function applyAudience(net, params, scenario) {
  const excl = new Set(scenario["제외_구역"] ?? []);
  const zones = Object.fromEntries(Object.entries(net.zones).map(([z, n]) => [z, excl.has(z.split("-")[1]) ? 0 : n]));
  let fixed = 0;
  const grouped = new Set();
  for (const [spec, count] of Object.entries(scenario["구역군_인원"] ?? {})) {
    const secs = sectionsOf(spec);
    const members = Object.keys(zones).filter((z) => secs.has(z.split("-")[1]));
    const tot = members.reduce((a, z) => a + zones[z], 0);
    if (!tot) throw new Error(`구역군 ${spec}에 판매 좌석이 없습니다.`);
    for (const z of members) zones[z] = (zones[z] * Number(count)) / tot;
    members.forEach((z) => grouped.add(z));
    fixed += Number(count);
  }
  const links = [...net.links];
  const floorN = Number(scenario["플로어_인원"] ?? 0);
  if (floorN) {
    const fl = params["플로어"];
    if (!fl) throw new Error("params에 '플로어' 경로 설정이 없습니다.");
    const names = Object.keys(fl["구역"]);
    for (const name of names) {
      zones[name] = floorN / names.length;
      links.push({ a: name, b: fl["구역"][name], length_m: Number(fl["길이_m"]), width_m: Number(fl["폭_m"]), kind: fl["종류"] ?? "평지" });
      grouped.add(name);
    }
    fixed += floorN;
  }
  if (scenario["관객_수"] != null) {
    const audience = Number(scenario["관객_수"]);
    if (!Number.isSafeInteger(audience) || audience <= 0) throw new Error("실제 관객 수는 1명 이상의 정수로 입력하세요.");
    const rest = Object.keys(zones).filter((z) => !grouped.has(z));
    const tot = rest.reduce((a, z) => a + zones[z], 0);
    const left = audience - fixed;
    if (left < 0) throw new Error("구역군·플로어 인원의 합이 관객 수보다 많습니다.");
    if (left > 0 && !tot) throw new Error("관객을 배정할 판매 좌석을 선택하세요.");
    const k = tot ? left / tot : 0;
    for (const z of rest) zones[z] = zones[z] * k;
  }
  return { zones, links };
}

export function simulate(net, params, scenario = {}, maxHours = 6) {
  if (scenario["문_폭_m"] != null) {
    // 확인 안 된 외부 문 폭을 바꿔 보는 민감도 시나리오: 종류가 '문'인 선의 폭을 모두 이 값으로
    const w = Number(scenario["문_폭_m"]);
    net = { zones: net.zones, links: net.links.map((l) => (l.kind === "문" ? { ...l, width_m: w } : l)) };
  }
  if ((scenario["제외_구역"]?.length ?? 0) > 0 || scenario["관객_수"] != null || Object.keys(scenario["구역군_인원"] ?? {}).length || Number(scenario["플로어_인원"] ?? 0)) {
    net = applyAudience(net, params, scenario);
  }
  if (scenario["문_통과량"] != null) {
    // 문 통과량(명/초/m) 민감도: 0.92 경기장 관찰 평균 ~ 1.3 SFPE·IMO 최대
    params = { ...params, specific_flow: { ...params.specific_flow, 문: Number(scenario["문_통과량"]) } };
  }
  const dt = Number(params.dt_s);
  const closed = new Set(scenario["닫는_문"] ?? []);
  const zoneDelay = scenario["구역_출발_지연_분"] ?? {};
  const hops = nextHops(net, closed, params);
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
  const departures = new Map();
  const push = (m, k, v) => {
    if (!m.has(k)) m.set(k, []);
    m.get(k).push(v);
  };
  for (const [zone, people] of Object.entries(net.zones)) {
    if (people <= 0) continue;
    let delayS = 0;
    for (const [prefix, v] of Object.entries(zoneDelay)) if (zone.startsWith(prefix)) delayS += 60 * v;
    const start = delayS + 60 * p0;
    const end = delayS + 60 * p1;
    const n = Math.max(1, Math.round((end - start) / dt));
    const g = gateOf(zone);
    // 배정을 따르는 비율(기본 1). 나머지는 배정 없이 가까운 길로 감
    const follow = g ? Number(scenario["배정_따름_비율"] ?? 1) : 1;
    for (let i = 0; i < n; i++) {
      if (follow < 1) {
        push(departures, Math.round(start / dt) + i, [zone, (people / n) * follow, g]);
        push(departures, Math.round(start / dt) + i, [zone, (people / n) * (1 - follow), ""]);
      } else {
        push(departures, Math.round(start / dt) + i, [zone, people / n, g]);
      }
    }
  }

  const queues = new Map(); // 선 → Map(배정 게이트('' = 배정 없음) → 줄 선 인원)
  const arrivals = new Map(); // 스텝 → [[선, 인원, 배정 게이트]]
  const qsum = (m) => { let t = 0; for (const v of m.values()) t += v; return t; };
  const enqueue = (node, amount, g) => {
    for (const [nxt, share] of hopsBy[g][node]) {
      const k = `${node}|${nxt}`;
      if (!queues.has(k)) queues.set(k, new Map());
      const m = queues.get(k);
      m.set(g, (m.get(g) ?? 0) + amount * share);
    }
  };
  const passedMinute = new Map();
  const maxQueue = {};
  const maxWait = {};
  const doorCounts = {};
  const outByStep = [];
  const doorOutByStep = {}; // 외부 문 → 스텝별 나간 인원 (공연장 밖 연결에 씀)
  const total = Object.values(net.zones).reduce((s, v) => s + v, 0);
  let doneCount = 0;
  const timeline = [];
  const limit = Math.floor((maxHours * 3600) / dt);
  let finished = false;

  for (let step = 0; step < limit; step++) {
    let outNow = 0;
    for (const [k, amount, g] of arrivals.get(step) ?? []) {
      const [a, b] = k.split("|");
      if (b === OUT) {
        outNow += amount;
        doorCounts[a] = (doorCounts[a] ?? 0) + amount;
        (doorOutByStep[a] ??= [])[step] = (doorOutByStep[a][step] ?? 0) + amount;
      } else {
        enqueue(b, amount, g);
      }
    }
    arrivals.delete(step);
    for (const [zone, amount, g] of departures.get(step) ?? []) enqueue(zone, amount, g);
    departures.delete(step);

    for (const [k, byGate] of [...queues]) {
      const waiting = qsum(byGate);
      if (waiting <= 1e-9) continue;
      const l = linkByPair.get(k);
      const c = cap(l);
      const name = label(k);
      const take = Math.min(waiting, c);
      const remaining = waiting - take;
      const arrive = step + travel(l);
      for (const [g, amt] of [...byGate]) {
        if (amt <= 0) continue;
        const t = take * (amt / waiting);
        byGate.set(g, amt - t);
        push(arrivals, arrive, [k, t, g]);
      }
      if (remaining > (maxQueue[name] ?? 0) + 1e-9) {
        maxQueue[name] = remaining;
        maxWait[name] = c > 0 ? (remaining / c) * dt : Infinity;
      }
      passedMinute.set(k, (passedMinute.get(k) ?? 0) + take);
    }
    doneCount += outNow;
    outByStep.push(doneCount);

    if (((step + 1) * dt) % 60 === 0) {
      const minute = Math.floor(((step + 1) * dt) / 60);
      const keys = new Set([...passedMinute.keys(), ...[...queues].filter(([, q]) => qsum(q) > 1e-9).map(([k]) => k)]);
      for (const k of keys) {
        timeline.push({
          분: minute,
          선: label(k),
          통과_인원: Math.round((passedMinute.get(k) ?? 0) * 10) / 10,
          대기_인원: Math.round((queues.has(k) ? qsum(queues.get(k)) : 0) * 10) / 10,
        });
      }
      passedMinute.clear();
    }
    const anyQueue = [...queues.values()].some((q) => qsum(q) > 1e-6);
    if (doneCount >= total - 1e-6 && departures.size === 0 && !anyQueue && arrivals.size === 0) {
      finished = true;
      break;
    }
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
    timeline,
    outByStep,
    doorOutByStep,
    dt,
    routes: hops,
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
    병목_상위5: top.map(([k, v]) => ({ 선: k, 최대_대기_초: Math.round(v), 최대_대기_인원: Math.round(res.maxQueue[k]) })),
    외부_문별_인원: Object.fromEntries(Object.entries(res.doorCounts).sort().map(([k, v]) => [k, Math.round(v)])),
  };
}
