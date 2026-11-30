// The trained weekday and audience profiles are compiled once by validation/station_gate_share.py.
export const STATION = "올림픽공원역 (5·9호선)";
export const CAR = "공원 주차장 (차량)";
export const WEIGHTS = [0, 0.1, 0.25, 0.5, 1];

export function stationProfile(bundle, day, group) {
  if (!day || !bundle) return null;
  const period = bundle.periods.findLast((p) => p.from <= day);
  if (!period) return null;
  const weekday = (new Date(day + "T00:00:00Z").getUTCDay() + 6) % 7;
  const ratio = period.profiles[group]?.[weekday];
  return Number.isFinite(ratio) ? { ratio, count: period.count, tours: period.tours, last: period.last } : null;
}

export function destinationsFor(base, profile) {
  if (!profile) return base.map((d) => ({ ...d }));
  const budget = base.filter((d) => d.id === STATION || d.id === CAR).reduce((n, d) => n + d.비율, 0);
  return base.map((d) => ({ ...d, 비율: d.id === STATION ? budget * profile.ratio
    : d.id === CAR ? budget * (1 - profile.ratio) : d.비율 }));
}

export function routeScenario(scenario, dests, doorGate) {
  const routes = dests.map((d) => ({
    이름: d.id, 비율: d.비율,
    문밖_m: Object.fromEntries(Object.entries(doorGate).map(([door, gate]) =>
      [door, 80 * (d.도보_분_게이트?.[gate] ?? d.도보_분)])),
  }));
  return { ...scenario, 정체_모델: { 문밖_가중: 0.25, ...scenario.정체_모델, 목적지: routes } };
}

export function gateOrder(counts, doorGate, closed = []) {
  const totals = new Map();
  const shut = new Set(closed);
  for (const [door, gate] of Object.entries(doorGate)) {
    if (!shut.has(door)) totals.set(gate, (totals.get(gate) ?? 0) + (counts[door] ?? 0));
  }
  const ordered = [...totals].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]));
  const groups = [];
  for (const [gate, count] of ordered) {
    const last = groups.at(-1);
    if (last && Math.abs(count - last.count) < 1e-6) last.gates.push(gate);
    else groups.push({ gates: [gate], count });
  }
  for (const group of groups) group.gates.sort();
  return groups[0]?.count > 0 ? groups : [];
}

// Counts are the published number of spaces. Shares below are scenarios, not observed occupancy.
export const PARKING_CASES = [
  { label: "기존 P5 경로", amounts: [0, 1, 0] },
  { label: "주차면 수 비례", amounts: [117, 176, 167] },
  { label: "P4에 60%", amounts: [60, 20, 20] },
  { label: "P6에 60%", amounts: [20, 20, 60] },
];

export function splitParking(dests, amounts, reverse) {
  const total = amounts.reduce((a, b) => a + b, 0);
  if (amounts.length !== 3 || amounts.some((n) => !Number.isFinite(n) || n < 0) || total <= 0)
    throw new Error("P4·P5·P6 배분을 확인하세요.");
  const near = reverse ? ["2-3문", null, "2-2문"] : ["2-2문", null, "2-3문"];
  return dests.flatMap((d) => {
    if (d.id !== CAR) return [d];
    return amounts.flatMap((n, i) => {
      if (n === 0) return [];
      const portion = { ...d, 비율: d.비율 * n / total };
      if (i === 1) return [portion]; // Keep the measured P5 routes, including user walk-time edits.
      const name = i === 0 ? "P4" : "P6";
      const minutes = { "2-1문": 8, "2-2문": 8, "2-3문": 8, [near[i]]: 6 };
      minutes["1-2문"] = minutes["2-1문"];
      minutes["1-3문"] = minutes["2-3문"];
      minutes["1-1문"] = Math.max(minutes["2-2문"], minutes["2-3문"]) + 2;
      return [{ ...portion, id: name + " 주차장 (차량)", 도보_분: 8, 도보_분_게이트: minutes }];
    });
  });
}
