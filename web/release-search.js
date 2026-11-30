import { showLayout, simulate } from "./egress.js?v=release-replay-2";

// 실좌석 및 예시 데이터의 구역 ID. 임시 플로어 블록은 실좌석과 같은 Z1- 접두어를 쓴다.
const floorPrefixes = [["Z1-", "Z-F-"], ["Z2-", "Z-2-"], ["Z3-", "Z-3-"]];
const offsets = Array.from({length: 11}, (_, i) => i / 2);
const zero = [0, 0, 0];

export function releaseScenario(scenario, minutes, compliance) {
  const delays = {};
  minutes.forEach((delay, floor) => {
    if (delay) for (const prefix of floorPrefixes[floor]) delays[prefix] = delay;
  });
  return {...scenario, 구역_출발_지연_분: delays, 시차_안내_준수율: compliance};
}

export function evaluateRelease(net, params, scenario, minutes, compliance) {
  const res = simulate(net, params, releaseScenario(scenario, minutes, compliance));
  return {peak: Math.round(Math.max(0, ...Object.values(res.maxQueue))), t90: res.t90S};
}

export function buildReleaseSearch(net, params, scenario, progress = () => {}) {
  const {zones} = showLayout(net, scenario, params);
  const occupied = Object.keys(zones).filter(zone => zones[zone] > 0);
  const active = floorPrefixes.map(prefixes => occupied.some(zone => prefixes.some(prefix => zone.startsWith(prefix))));
  const baseline = evaluateRelease(net, params, scenario, zero, 1);
  const candidates = [];
  if (!baseline.peak || active.filter(Boolean).length < 2) return {baseline, active, candidates};

  const [floor, second, third] = active.map(present => present ? offsets : [0]);
  const plans = [];
  for (const a of floor) for (const b of second) for (const c of third) {
    const minutes = [a, b, c];
    if (minutes.some(n => n > 0) && minutes.some((n, i) => active[i] && n === 0)) plans.push(minutes);
  }
  progress(0, plans.length);
  for (const minutes of plans) {
    candidates.push({minutes, ...evaluateRelease(net, params, scenario, minutes, 1)});
    if (candidates.length % 10 === 0 || candidates.length === plans.length) progress(candidates.length, plans.length);
  }
  return {baseline, active, candidates};
}

export function chooseReleasePlan({baseline, candidates}, allowedSeconds) {
  if (!Number.isFinite(allowedSeconds) || allowedSeconds < 0) throw new Error("허용 지연을 0분 이상의 숫자로 입력하세요.");
  let best = null;
  const totalDelay = row => row.minutes.reduce((sum, n) => sum + n, 0);
  for (const plan of candidates) {
    if (plan.t90 - baseline.t90 > allowedSeconds || plan.peak >= baseline.peak) continue;
    if (!best || plan.peak < best.peak || (plan.peak === best.peak &&
        (plan.t90 < best.t90 || (plan.t90 === best.t90 && totalDelay(plan) < totalDelay(best))))) best = plan;
  }
  return best;
}
