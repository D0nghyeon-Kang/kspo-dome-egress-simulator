import { fiveMinuteExits, PROFILE_NAMES } from "./departure-view.js";
import { simulate } from "./egress.js";

const profiles = ["uniform", "centered"];
export const planMetrics = ["최대줄_명", "대기열지속_초", "최장대기_초", "90%문통과_초"];
const record = (value) => value !== null && typeof value === "object" && !Array.isArray(value);
const nonnegativeInt = (n) => Number.isSafeInteger(n) && n >= 0;

export function readShow(spec, capacities) {
  const sections = new Set(capacities.keys());
  if (!record(spec) || typeof spec.공연명 !== "string" || !spec.공연명.trim() || /[\\/\x00]/.test(spec.공연명) || [".", ".."].includes(spec.공연명)) throw new Error("공연명을 확인하세요.");
  const end = spec.예정종료_KST;
  if (!/^\d{4}-\d\d-\d\d \d\d:\d\d$/.test(end) || !Number.isFinite(Date.parse(end.replace(" ", "T") + "Z"))
      || new Date(end.replace(" ", "T") + "Z").toISOString().slice(0, 16) !== end.replace(" ", "T")) throw new Error("예정종료_KST는 YYYY-MM-DD HH:MM 형식입니다.");
  const sold = spec.판매좌석, blocks = spec.플로어 ?? {};
  if (!record(sold) || !record(blocks) || Object.keys(sold).some(k => !sections.has(k)) || !Object.values(sold).every(nonnegativeInt)) throw new Error("판매좌석의 구역과 좌석 수를 확인하세요.");
  let capacity = Object.values(sold).reduce((a, n) => a + n, 0);
  if (Object.entries(sold).some(([k, n]) => n > capacities.get(k))) throw new Error("고정석 구역의 판매 좌석이 해당 구역 좌석 수를 초과합니다.");
  for (const [block, b] of Object.entries(blocks)) {
    if (!/^[\p{L}\p{N}_-]+$/u.test(block) || sections.has(block) || !record(b) || !nonnegativeInt(b.좌석)) throw new Error("플로어 블록의 좌석 수를 확인하세요.");
    for (const pair of [b.위치, b.크기 ?? [0, 0]]) {
      if (!Array.isArray(pair) || pair.length !== 2 || !pair.every(Number.isFinite)) throw new Error("플로어 위치·크기는 미터 단위의 수 두 개입니다.");
    }
    if (b.크기?.some(n => n < 0)) throw new Error("플로어 크기는 0 이상입니다.");
    capacity += b.좌석;
  }
  if (!nonnegativeInt(spec.예상관객_명) || spec.예상관객_명 < 1 || spec.예상관객_명 > capacity) throw new Error("예상 관객 수와 판매 좌석 합계를 확인하세요.");
  const span = spec.출발범위_분 ?? [0, 38], delay = spec.시차_분 ?? {"Z3-": 5};
  if (!Array.isArray(span) || span.length !== 2 || !span.every(nonnegativeInt) || span[1] < span[0]) throw new Error("출발 범위를 확인하세요.");
  if (!record(delay) || Object.entries(delay).some(([k,n]) => !["Z1-","Z2-","Z3-"].includes(k) || !Number.isFinite(n) || !nonnegativeInt(2 * n))) throw new Error("층별 시차는 0 이상의 0.5분 단위입니다.");
  const mode = spec.시차_방식 === undefined ? "개별지연" : spec.시차_방식;
  const step = spec.계산간격_초 === undefined ? 5 : spec.계산간격_초;
  if (!["개별지연", "안내방송"].includes(mode)) throw new Error("시차_방식은 개별지연 또는 안내방송입니다.");
  if (![1, 5].includes(step)) throw new Error("계산간격_초는 1 또는 5입니다.");
  const cue = Math.max(0, ...Object.values(delay));
  if ((mode === "안내방송" ? Math.max(span[1], cue) : span[1] + cue) >= 360) throw new Error("출발 시각은 모델의 6시간 계산 범위 안이어야 합니다.");
  return { sold, blocks, span, delay, mode, step, excluded: [...sections].filter(k => !Object.hasOwn(sold, k)) };
}

function metrics(res) {
  return [Math.round(Math.max(0, ...Object.values(res.maxQueue))), res.queueDurationS,
          Math.max(0, ...Object.values(res.maxWait)), res.t90S];
}

export function comparePlans(net, params, scenario, delays) {
  const rows = [], baselineCurves = [];
  const hasDelay = Object.values(delays).some(minutes => minutes > 0);
  for (const profile of profiles) {
    const sc = {...scenario, premove_profile: profile, 구역_출발_지연_분: {}};
    const baseline = simulate(net, params, sc);
    const before = metrics(baseline);
    baselineCurves.push({profile, name: PROFILE_NAMES[profile], bins: fiveMinuteExits(baseline)});
    for (const follow of [0.5, 0.75, 1]) {
      const changed = hasDelay ? simulate(net, params, {...sc, 구역_출발_지연_분: delays, 시차_안내_준수율: follow}) : baseline;
      const after = metrics(changed);
      rows.push({ profile, follow, before, after, bins: fiveMinuteExits(changed), delta: after.map((v, i) => v - before[i]) });
    }
  }
  return {rows, baselineCurves};
}
