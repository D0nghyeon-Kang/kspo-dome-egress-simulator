import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import {parseCSV, readSeats, readLinks, mergeParams} from "./egress.js";
import {buildReleaseSearch, chooseReleasePlan, evaluateRelease} from "./release-search.js";

import {buildReleaseReplay, releaseFrame} from "./release-replay.js";

const search = {baseline: {peak: 12, t90: 100}, candidates: [
  {minutes: [0, 0, 4], peak: 1, t90: 161},
  {minutes: [0, 2, 2], peak: 5, t90: 160},
  {minutes: [1, 1, 0], peak: 5, t90: 160},
  {minutes: [3, 0, 0], peak: 6, t90: 100},
  {minutes: [0, 3, 0], peak: 12, t90: 99},
]};
assert.deepEqual(chooseReleasePlan(search, 60).minutes, [1, 1, 0]);
assert.deepEqual(chooseReleasePlan(search, 60.9).minutes, [1, 1, 0]);
assert.equal(chooseReleasePlan(search, 61).peak, 1);
assert.equal(chooseReleasePlan(search, 0).peak, 6);
assert.equal(chooseReleasePlan({...search, candidates: search.candidates.slice(-1)}, 0), null);
assert.throws(() => chooseReleasePlan(search, -1));

const read = path => readFileSync(new URL(path, import.meta.url), "utf8");
const dataset = id => ({
  net: {zones: readSeats(parseCSV(read("./data/" + id + "/seats.csv"))), links: readLinks(parseCSV(read("./data/" + id + "/links.csv")))},
  params: mergeParams(JSON.parse(read("./data/" + id + "/params.json"))),
});
const {net, params} = dataset("real");
const scenario = {...params.scenarios.J1120, 구역_출발_지연_분: {"Z2-": 2}, 시차_안내_준수율: 0.75};
const result = buildReleaseSearch(net, params, scenario);
assert.equal(result.candidates.length, 330);
const archived = parseCSV(read("../data/processed/venue/층별시차/조건별_운영안비교.csv")).filter(row => row.모델 === "J1120" && row.출발분포 === "uniform");
const floors = row => ["플로어_분", "2층_분", "3층_분"].map(key => Number(row[key]));
const peak = row => Number(row.시차_최대줄_명);
const t90 = row => Number(row["시차_90%문통과_초"]);
const base = archived.find(row => floors(row).every(n => n === 0));
assert.deepEqual(result.baseline, {peak: peak(base), t90: t90(base)});
for (const seconds of [0, 15, 60, 120]) {
  const expected = archived.filter(row => Number(row.준수율) === 1 && t90(row) <= t90(base) + seconds && peak(row) < peak(base));
  const chosen = chooseReleasePlan(result, seconds);
  if (!expected.length) {
    assert.equal(chosen, null);
    continue;
  }
  assert.equal(chosen.peak, Math.min(...expected.map(peak)));
  const match = archived.find(row => Number(row.준수율) === 0.5 && String(floors(row)) === String(chosen.minutes));
  assert.deepEqual(evaluateRelease(net, params, scenario, chosen.minutes, 0.5), {peak: peak(match), t90: t90(match)});
}
const sample = dataset("sample");
const trial = evaluateRelease(sample.net, sample.params, {}, [0, 0, 3], 1);
const baseSample = evaluateRelease(sample.net, sample.params, {}, [0, 0, 0], 1);
assert.notDeepEqual(trial, baseSample);
const twoFloors = {...sample.net, zones: Object.fromEntries(Object.entries(sample.net.zones).filter(([z]) => !z.startsWith("Z-F-")))};
const paired = buildReleaseSearch(twoFloors, sample.params, {});
assert.deepEqual(paired.active, [false, true, true]);
assert.equal(paired.candidates.length, 20);
assert.ok(paired.candidates.every(row => row.minutes[0] === 0));
const oneViewer = buildReleaseSearch(net, params, {관객_수: 1});
assert.equal(oneViewer.baseline.peak, 0);
assert.equal(chooseReleasePlan(oneViewer, 90), null);
console.log("층별 시차 추천 검증 통과 · 로이킴 331개 조합, 허용 지연 4종, 50% 준수 독립 재계산");

const plan = chooseReleasePlan(result, 60).minutes;
const replays = [[[0, 0, 0], 1], [plan, 1], [plan, 0.5]].map(([minutes, follow]) => {
  const replay = buildReleaseReplay(net, params, scenario, minutes, follow);
  assert.deepEqual({peak: replay.peak, t90: replay.t90}, evaluateRelease(net, params, scenario, minutes, follow));
  assert.equal(releaseFrame(replay, replay.peakAt).longest, replay.peak);
  assert.deepEqual(releaseFrame(replay, 0), {out: 0, longest: 0, rates: {}, queues: {}});
  assert.deepEqual(releaseFrame(replay, replay.finish + 60), {out: 8000, longest: 0, rates: {}, queues: {}});
  let prior = 0;
  replay.bins.forEach((bin, index) => {
    const out = releaseFrame(replay, (index + 1) * 300).out;
    prior += bin;
    assert.equal(Math.round(prior), out);
  });
  return replay;
});
const [baseRun, fullRun, halfRun] = replays;
const peakSec = baseRun.peakAt;
assert.notEqual(releaseFrame(fullRun, peakSec).longest, releaseFrame(halfRun, peakSec).longest);
assert.notDeepEqual(fullRun.bins, halfRun.bins);
const earliestEnd = Math.min(...replays.map(r => r.finish));
assert.ok(replays.some(r => releaseFrame(r, earliestEnd).out < 8000));
assert.ok(replays.some(r => releaseFrame(r, earliestEnd).out === 8000));
const synthetic = {dt: 5, out: [2, 5], passed: {x: [2, 5]}, queues: {x: [0, 3]}};
assert.equal(releaseFrame(synthetic, 5).rates.x, 2);
assert.equal(releaseFrame(synthetic, 65).rates.x, 3);
console.log("기본·추천 100%·추천 50%의 동시각 줄, 5분 합계, 재생 양 끝 검증 통과");
