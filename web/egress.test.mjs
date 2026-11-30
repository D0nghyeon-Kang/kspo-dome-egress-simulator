// 브라우저용 계산(web/egress.js)이 파이썬 계산(model/egress.py)과 같은 결과를 내는지 확인합니다.
// 실행: node web/egress.test.mjs   (먼저 파이썬 결과를 만듭니다: python3 web/py_reference.py)
import { readFileSync } from "node:fs";
import assert from "node:assert/strict";
import { outsideFlow, peakRanges, peakBand } from "./outside.js";
import { comparePlans, readShow, planMetrics } from "./venue-plan.js";
import { parseCSV, readSeats, readLinks, mergeParams, simulate, summarize, departureWeights, showLayout } from "./egress.js";
import { fiveMinuteExits } from "./departure-view.js";
import { CELL, makeSpace, makeCrowd } from "./space.js";
import { FLOW_SCALE, PX_PER_M, LEVEL, flowPaths, flowStyle, sourceRates, sectionBearing, sectionSpan, floorLayout, passagePaths, makeFlowParticles, jamSpots, jamRadius, JAM_MIN } from "./flow.js";

const refAll = JSON.parse(readFileSync(new URL("./py_reference.json", import.meta.url), "utf8"));
let failed = 0;
for (const ds of ["sample", "real"]) {
const dir = new URL(`./data/${ds}/`, import.meta.url);
const net = {
  zones: readSeats(parseCSV(readFileSync(new URL("seats.csv", dir), "utf8"))),
  links: readLinks(parseCSV(readFileSync(new URL("links.csv", dir), "utf8"))),
};
const params = mergeParams(JSON.parse(readFileSync(new URL("params.json", dir), "utf8")));
const ref = refAll[ds];
for (const [name, scenario] of Object.entries(params.scenarios)) {
  const js = summarize(simulate(net, params, scenario), name, scenario);
  const py = ref[name];
  for (const field of ["총_인원", "전원_퇴장_분", "90%_퇴장_분"]) {
    // 반올림 방식 차이(파이썬 round는 .5를 짝수 쪽으로)만 허용: 0.1분 이내
    if (Math.abs(js[field] - py[field]) > 0.1 + 1e-9) {
      failed++;
      console.log(`✗ ${name} ${field}: JS ${js[field]} / Python ${py[field]}`);
    }
  }
  // 문별 인원은 정수로 반올림한 값이라, 소수점 끝자리 차이로 .5 경계에서 1명 갈릴 수 있음: 1명까지 허용
  const jd = JSON.stringify(js["외부_문별_인원"]);
  const pd = JSON.stringify(py["외부_문별_인원"]);
  const jk = Object.keys(js["외부_문별_인원"]), pk = Object.keys(py["외부_문별_인원"]);
  const same = jk.join() === pk.join() && jk.every((k) => Math.abs(js["외부_문별_인원"][k] - py["외부_문별_인원"][k]) <= 1);
  if (!same) {
    failed++;
    console.log(`✗ ${name} 외부 문별 인원 다름\n  JS ${jd}\n  PY ${pd}`);
  }
  assert.equal(js.대기열_지속_초, py.대기열_지속_초);
  assert.equal(js.최대_대기_초, py.최대_대기_초);
  assert.ok(Math.abs(js.최대_대기_인원 - py.최대_대기_인원) <= 1);
  const jt = js["병목_상위5"][0];
  const pt = py["병목_상위5"][0];
  if (jt?.최대_대기_초 !== pt?.최대_대기_초) {
    failed++;
    console.log(`✗ ${name} 최대 대기: JS ${jt?.최대_대기_초} / Python ${pt?.최대_대기_초}`);
  }
  if (!failed) console.log(`✓ ${ds}/${name}: 전원 퇴장 ${js["전원_퇴장_분"]}분, 90% ${js["90%_퇴장_분"]}분, 최대 대기 ${jt?.최대_대기_초 ?? 0}초`);
}
}
const single = { zones: { Z: 1 }, links: [{ a: "Z", b: "OUT", length_m: 1, width_m: 2.35, kind: "문" }] };
const params = mergeParams({});
{
  const net = {zones: {Z: 120}, links: [{a: "Z", b: "OUT", length_m: 1, width_m: 100, kind: "문"}]};
  const sc = {premove_min: [1, 2], 구역_출발_지연_분: {Z: 1.5}};
  const exits = (mode, follow) => simulate(net, params, {...sc, 시차_방식: mode, 시차_안내_준수율: follow}).doorOutByStep.Z;
  assert.equal(exits("안내방송", 1)[19], 70);
  assert.equal(exits("안내방송", .5)[19], 40);
  assert.equal(exits("안내방송", 0)[13], 10);
  assert.equal(exits("개별지연", 1)[31], 10);
  assert.equal(exits("안내방송", .5).reduce((a, b) => a + b, 0), 120);
}
assert.deepEqual(simulate(single, params, { 동시_출발: true }).maxQueue, {});
assert.throws(() => simulate(single, params, { 관객_수: 0 }), /1명 이상의 정수/);
assert.equal(simulate(single, params, { 관객_수: 8041 }).total, 8041);
// 공연별 좌석 배치: 구역_인원·플로어로 정한 인원을 먼저 채우고 나머지를 남은 좌석에 비례 배분 (model/test_egress.py와 같은 값)
const flat = (a, b, w = 2.4, kind = "평지") => ({ a, b, length_m: 1, width_m: w, kind });
const showNet = {
  zones: { "Z2-S01-A": 60, "Z2-S01-B": 40, "Z3-S30-C": 300, "Z3-S31-C": 100, "Z3-BOX-C": 50 },
  links: [flat("Z2-S01-A", "G"), flat("Z2-S01-B", "G"), flat("Z3-S30-C", "G"), flat("Z3-S31-C", "G"), flat("Z3-BOX-C", "G"),
    flat("FL", "G", 4.8, "계단"), flat("G", "OUT", 2.35, "문")],
};
const showSc = { 제외_구역: ["BOX"], 구역_인원: { S01: 50 }, 플로어: { F1: { 좌석: 150, 출구: "FL" } }, 관객_수: 400 };
const near = (x, y) => assert.ok(Math.abs(x - y) < 1e-9, `${x} ≠ ${y}`);
const laid = showLayout(showNet, showSc).zones;
near(laid["Z2-S01-A"], 30); near(laid["Z2-S01-B"], 20); near(laid["Z1-F1-FL"], 150);
near(laid["Z3-S30-C"], 150); near(laid["Z3-S31-C"], 50); assert.equal(laid["Z3-BOX-C"], 0);
near(simulate(showNet, params, showSc).total, 400);
assert.equal(showNet.links.length, 7);
const fewer = showLayout(showNet, { ...showSc, 관객_수: 100 }).zones;
near(fewer["Z1-F1-FL"], 75); assert.equal(fewer["Z3-S30-C"], 0);
assert.ok(!("Z1-F1-FL" in showLayout(showNet, { ...showSc, 제외_구역: ["BOX", "F1"] }).zones));
assert.throws(() => showLayout(showNet, { 플로어: { F1: { 좌석: 1, 출구: "없는점" } } }), /연결망에 없습니다/);
assert.throws(() => showLayout(showNet, { 구역_인원: { S99: 1 } }), /좌석 자료에 없습니다/);
const tenPeople = { dt: 5, doorOutByStep: { A: [10] } };
const parking = outsideFlow(tenPeople, [{ id: "주차장", 비율: 100, 도보_분: 0, 차량당_인원: 2, 출구_처리량_대_분: 1 }], 1).rows[0];
assert.equal(parking.arrival.total, 10);
assert.equal(parking.arrival.last, 1);
assert.equal(parking.vehicles.total, 5);
assert.equal(parking.vehicles.last, 5);
assert.equal(parking.vehicles.peak, 1);
assert.deepEqual(parking.vehicles60.series, [...Array(60).fill(0), ...parking.vehicles.series]);
assert.equal(parking.vehicles60.total, parking.vehicles.total);
assert.deepEqual(parking.vehicles60.peakRanges, [[60, 65]]);
assert.equal(peakBand({ peakRanges: peakRanges([2, 2 - 1e-8, 1, 2, 0], 5) }), "0~10분, 15~20분");
assert.equal(peakBand({ peakRanges: peakRanges([0, 0], 5) }), "—");

// 서로 다른 문을 고르는 두 집단과, 아직 목적지를 고르지 않은 4명을 함께 확인한다.
const fork = { zones: { Z: 100 }, links: [flat("Z", "A"), flat("Z", "B"),
  flat("A", "OUT", 2.35, "문"), flat("B", "OUT", 2.35, "문")] };
const routes = [{ 이름: "역", 비율: 60, 문밖_m: { A: 0, B: 100 } }, { 이름: "주차장", 비율: 40, 문밖_m: { A: 100, B: 0 } }];
const taggedRun = simulate(fork, params, { 동시_출발: true, 정체_모델: { 목적지: routes } });
const outside = [{ id: "역", 비율: 75, 도보_분_게이트: { a: 0, b: 10 } },
  { id: "주차장", 비율: 25, 도보_분_게이트: { a: 10, b: 0 } }];
const sum = (a) => a.reduce((acc, x) => acc + x, 0);
assert.deepEqual(Object.keys(taggedRun.doorOutByDestination.역), ["A"]);
assert.deepEqual(Object.keys(taggedRun.doorOutByDestination.주차장), ["B"]);
near(sum(taggedRun.doorOutByDestination.역.A), 60);
near(sum(taggedRun.doorOutByDestination.주차장.B), 40);
const mixed = { dt: 5, doorOutByStep: { A: [64], B: [40] },
  doorOutByDestination: { 역: { A: [60] }, 주차장: { B: [40] } } };
const [rail, car] = outsideFlow(mixed, outside, 5, { A: "a", B: "b" }).rows;
assert.deepEqual(rail.arrival.series.slice(0, 3), [63, 0, 0]);
assert.deepEqual(car.arrival.series.slice(0, 3), [40, 0, 1]);
near(rail.arrival.total + car.arrival.total, 104);
assert.deepEqual(departureWeights(4, "centered"), [.5, 1.5, 1.5, .5]);
assert.deepEqual(departureWeights(1, "centered"), [1]);
assert.throws(() => departureWeights(3, "missing"), /출발 분포/);
assert.deepEqual(fiveMinuteExits({dt:60, outByStep:[0,10,20,30,44,49]}), [44,5]);
const busyDoor = simulate({...single,zones:{Z:30}}, params, {동시_출발:true});
assert.ok(busyDoor.doorQueueByStep.Z[0] > 0);
assert.equal(busyDoor.doorQueueByStep.Z[busyDoor.outByStep.length-1] ?? 0, 0);
// 흐름 그림의 띠: 통과량이 많을수록 굵고, 색은 0~50명/분 눈금을 따르며 그 위는 같은 색
assert.deepEqual(flowStyle(0).rgb, FLOW_SCALE[0].rgb);
assert.deepEqual(flowStyle(50).rgb, FLOW_SCALE.at(-1).rgb);
assert.deepEqual(flowStyle(500).rgb, FLOW_SCALE.at(-1).rgb);
assert.ok(flowStyle(5).width < flowStyle(20).width && flowStyle(20).width < flowStyle(60).width);
assert.equal(flowStyle(100000).width, 26);
assert.equal(sectionBearing("S08"), 0);
assert.equal(sectionBearing("S19"), 180);
assert.equal(sectionBearing("S33") + sectionBearing("S34"), 0);
assert.equal(sectionBearing("ACC"), null);
// 2층 객석은 네 덩어리(북·동·남·서)이고 그 사이 모서리는 비어 있음: 구역이 모서리 통로(방위 48~57도 등)에 걸치지 않음
assert.ok(sectionSpan("S11").a1 < 48.5 && sectionSpan("S12").a0 > 57.5 && sectionSpan("S15").a1 < 111.5 && sectionSpan("S16").a0 > 128);
// 3층 구역(S23~)은 고리 모양: 평면도에 겹쳐 그리는 범위가 흐름 계산의 3층 객석(반지름 380~470) 안에 있음
for (const k of [23, 30, 41, 52]) { const span = sectionSpan(`S${k}`); assert.ok(span.upper && span.r0 >= 380 && span.r1 <= 470 && span.a1 - span.a0 > 9 && span.a1 - span.a0 < 12); }
assert.ok(sectionSpan("S22").a1 < 232.5 && sectionSpan("S01").a0 > 249.5 && sectionSpan("S04").a1 < 302 && sectionSpan("S05").a0 > -49);
assert.deepEqual(FLOW_SCALE.map(stop => stop.value), [0,10,20,30,40,50]);
const dir = new URL("./data/real/", import.meta.url);
const raw = (name) => readFileSync(new URL(name,dir),"utf8");
const royNet = {zones:readSeats(parseCSV(raw("seats.csv"))),links:readLinks(parseCSV(raw("links.csv")))};
const royParams = mergeParams(JSON.parse(raw("params.json")));
const example = JSON.parse(readFileSync(new URL("./data/공연입력_예시.json", import.meta.url), "utf8"));
const capacities = new Map();
for (const [zone, n] of Object.entries(royNet.zones)) {
  const section = zone.split("-")[1];
  capacities.set(section, (capacities.get(section) ?? 0) + n);
}
const layout = readShow(example, capacities);
const cueLayout = readShow({...example, 시차_분: {"Z2-": 1.5}, 시차_방식: "안내방송", 계산간격_초: 1}, capacities);
assert.deepEqual([cueLayout.mode, cueLayout.step, cueLayout.delay["Z2-"]], ["안내방송", 1, 1.5]);
for (const bad of [{시차_분: {"Z2-": .25}}, {시차_방식: "오기"}, {계산간격_초: 0}]) {
  assert.throws(() => readShow({...example, ...bad}, capacities));
}
const custom = {구역_인원:layout.sold, 제외_구역:layout.excluded, 플로어:layout.blocks,
  관객_수:example.예상관객_명, 닫는_문:royParams.scenarios.S0.닫는_문, premove_min:layout.span};
assert.throws(() => readShow({...example, 예상관객_명: 1e6}, capacities));
const paired = comparePlans(royNet, royParams, custom, layout.delay);
assert.equal(paired.baselineCurves.length, 2);
for (const curve of paired.baselineCurves) near(sum(curve.bins), example.예상관객_명);
for (const [index, r] of paired.rows.entries()) {
  const py = refAll.paired_show[index];
  assert.equal(r.profile, py.출발분포);
  assert.equal(r.follow, py.준수율);
  for (const [js, korean] of [["before", "기본"], ["after", "시차"], ["delta", "차이"]]) {
    assert.deepEqual(r[js], planMetrics.map(k => py[korean][k]));
  }
}
const checked = JSON.parse(readFileSync(new URL("./data/departure_profiles.json",import.meta.url),"utf8"));
for (const [column, profile] of [[2,"uniform"],[3,"centered"]]) {
  const res = simulate(royNet, royParams, {...royParams.scenarios.R1120, premove_profile:profile});
  const bins = fiveMinuteExits(res);
  assert.ok(Math.abs(bins.reduce((a,b) => a+b,0)-8000) < 1e-6);
  for (const day of checked.days) {
    for (const row of day.points) {
      const step = Math.round((row[0]-checked.walk_min)*60/res.dt)-1;
      const pct = step < 0 ? 0 : 100*(res.outByStep[Math.min(step,res.outByStep.length-1)]/res.total);
      assert.ok(Math.abs(pct - row[column]) < .001, `${day.date} ${row[0]}분 ${profile} JS/Python ${pct} / ${row[column]}`);
    }
  }
}
// 로이킴 배치의 모든 선이 도면 위에 그려지고, 좌석 구역(층별 위치)에서 시작해 문 밖에서 끝나는지
{
  const plan = { w: 1560, h: 1440, center: [770, 790],
    doors: { "E-1": [247, 644], "E-2": [261, 601], "E-3": [277, 558], "E-4": [664, 229], "E-5": [770, 229], "E-6": [870, 229], "E-7": [1260, 557], "E-8": [1275, 601], "E-9": [1290, 644] }, levels: {} };
  // 1층 문(id_map.csv의 방위각·거리)은 플로어 높이
  for (const r of parseCSV(raw("id_map.csv")).filter((r) => r["종류"] === "외부 문(1층)")) {
    const a = (Number(r["각도_도"]) * Math.PI) / 180, d = Number(r["반지름_m"]) * PX_PER_M;
    plan.doors[r["모델ID"]] = [plan.center[0] + d * Math.sin(a), plan.center[1] - d * Math.cos(a)];
    plan.levels[r["모델ID"]] = LEVEL.floor;
  }
  const nodes = Object.fromEntries(parseCSV(raw("id_map.csv")).filter((r) => r["모델ID"] !== "-" && r["반지름_m"])
    .map((r) => [r["모델ID"], { deg: Number(r["각도_도"]), r: Number(r["반지름_m"]) * PX_PER_M }]));
  const sc = royParams.scenarios.R1120;
  const res = simulate(royNet, royParams, sc);
  const keys = Object.keys(res.linkPassByStep);
  const paths = flowPaths(plan, { nodes, floor: sc["플로어"] }, keys);
  assert.equal(paths.length, keys.length, "위치를 못 잡은 선이 있음");
  const radius = (p) => Math.hypot(p.x - plan.center[0], p.y - plan.center[1]);
  const byKey = Object.fromEntries(paths.map((p) => [p.key, p]));
  for (const [key, { points, shape }] of Object.entries(byKey)) {
    const [a, b] = key.split("|");
    if (a.startsWith("Z2-S")) {
      // 2층 객석: 객석 표면(h 없음)에서 시작해 2층 높이의 관중석 출입구(도면 위치)로
      assert.ok(shape.kind === "sector" && radius(points[0]) < 372 && points[0].h == null, `${key} 시작`);
      assert.ok(Math.abs(radius(points.at(-1)) - nodes[b].r) < 1e-6 && points.at(-1).h === LEVEL.concourse, `${key} 끝`);
    }
    if (a.startsWith("Z3-S")) {
      // 3층 객석: 2층 객석보다 바깥·위에서 시작해 계단(도면 위치)으로
      assert.ok(shape.kind === "sector" && radius(points[0]) > 402 && points[0].h == null, `${key} 시작`);
      assert.ok(Math.abs(radius(points.at(-1)) - nodes[b].r) < 1e-6 && points.at(-1).h > LEVEL.concourse, `${key} 끝`);
    }
    if (a.startsWith("Z1-")) assert.ok(shape.kind === "rect" && radius(points[0]) < 170 && points.every((p) => p.h === LEVEL.floor), `${key} 플로어는 1층 높이`);
    if (a.startsWith("FX-")) {
      // 플로어 둘레 계단실(도면 위치, 1층 높이)에서: 1층 문으로 가면 끝까지 1층, 2층으로 올라가면 2층 높이로 끝남
      assert.ok(Math.abs(radius(points[0]) - nodes[a].r) < 1e-6 && points[0].h === LEVEL.floor, `${key} 계단실에서 시작`);
      assert.equal(points.at(-1).h, b.startsWith("G-1-") ? LEVEL.floor : LEVEL.concourse, `${key} 끝 높이`);
    }
    if (/^C-2-/.test(a) && b.startsWith("FX-")) {
      // 2·3층 관객이 계단실로 1층에 내려가는 길: 2층 높이에서 시작해 1층 높이로 끝남
      assert.ok(points[0].h === LEVEL.concourse && points.at(-1).h === LEVEL.floor, `${key} 2층→1층`);
    }
    if (/^E-1\d$/.test(a)) assert.ok(points.every((p) => p.h === LEVEL.floor), `${key} 1층 문은 1층 높이`);
    if (/^E-\d$/.test(a)) assert.ok(points.every((p) => p.h === LEVEL.concourse), `${key} 2층 문은 2층 높이`);
    if (b === "OUT") assert.ok(radius(points.at(-1)) > radius(points[0]) + 100, `${key} 문 밖으로`);
  }
  // 플로어는 한 점에 모이지 않음: 블록을 나눈 칸마다 자기 위치에서 시작하고, 둘레 출구 4곳으로 갈라져 나감
  const floorPaths = paths.filter((p) => p.key.startsWith("Z1-"));
  assert.equal(new Set(floorPaths.map((p) => `${p.points[0].x.toFixed(1)},${p.points[0].y.toFixed(1)}`)).size, 8 * 9);
  assert.ok(floorPaths.filter((p) => p.key.startsWith("Z1-F1-")).every((p) => p.points[0].x > plan.center[0]));
  assert.ok(floorPaths.filter((p) => p.key.startsWith("Z1-F4-")).every((p) => p.points[0].x < plan.center[0]));
  const passed = (pick) => keys.filter(pick).reduce((s, k) => s + res.linkPassByStep[k].reduce((x, y) => x + (y ?? 0), 0), 0);
  const floorOut = Object.fromEntries(["FX-069", "FX-125", "FX-235", "FX-291"].map((x) => [x, passed((k) => k.startsWith("Z1-") && k.endsWith(`|${x}`))]));
  assert.ok(Object.values(floorOut).filter((v) => v > 50).length >= 2, JSON.stringify(floorOut)); // 둘레 출구 여러 곳으로 갈라짐
  assert.ok(Math.abs(Object.values(floorOut).reduce((s, v) => s + v, 0) - 2040) < 1e-6);
  assert.equal(passed((k) => k.startsWith("Z1-") && /\|FX-(168|192)$/.test(k)), 0); // 무대 뒤 계단실은 쓰지 않음
  // 플로어에서 2층으로 올라가는 계단실은 2층 게이트 바로 옆(방위각 차이 6도 이내)
  assert.ok(Math.abs(nodes["FX-291"].deg - 286) <= 6 && Math.abs(nodes["FX-069"].deg - 74) <= 6);
  // 로이킴 배치: 무대 뒤 1-1문은 닫혀 있음
  const outOf = (ids) => ids.reduce((s, d) => s + (res.doorCounts[d] ?? 0), 0);
  assert.equal(outOf(["E-10", "E-11", "E-12"]), 0);
  // 1층 문을 모두 닫으면 플로어는 계단실로 올라가 2층 문으로 나감
  const shut = simulate(royNet, royParams, { ...sc, 닫는_문: ["E-10", "E-11", "E-12", "E-13", "E-14", "E-15", "E-16"] });
  assert.ok(Math.abs(Object.entries(shut.doorCounts).filter(([d]) => /^E-\d$/.test(d)).reduce((s, [, v]) => s + v, 0) - 8000) < 1e-6);
  const up = flowPaths(plan, { nodes, floor: sc["플로어"] }, Object.keys(shut.linkPassByStep)).find((p) => p.key === "FX-291|G-2-1");
  assert.ok(up.points[0].h === LEVEL.floor && up.points[1].h === LEVEL.concourse && up.points.at(-1).h === LEVEL.concourse, "계단실에서 2층으로");
  // 흐르는 입자: 좌석 구역에서 생겨 길을 따라가고, 흐름이 멎으면 모두 문 밖으로 빠져 사라짐
  const drops = makeFlowParticles(paths, 500);
  const steady = Object.fromEntries(keys.map((k) => [k, 5]));
  for (let i = 0; i < 200; i++) drops.step(steady, .05);
  assert.ok(drops.count > 50 && drops.count <= 500);
  for (let i = 0; i < drops.count; i++) {
    const spot = drops.locate(i);
    assert.ok(Number.isFinite(spot.x) && Number.isFinite(spot.y) && drops.path[i] >= 0 && drops.path[i] < paths.length);
  }
  assert.ok([...drops.path.slice(0, drops.count)].some((i) => !paths[i].shape), "좌석 구역을 떠나 다음 길로 넘어간 입자가 있어야 함");
  for (let i = 0; i < 2000 && drops.count; i++) drops.step({}, .05);
  assert.equal(drops.count, 0);
  // 같은 구역의 출입구별 흐름은 한 구역으로 합쳐 칠함
  const rates = Object.fromEntries(keys.map((k) => [k, 1]));
  const groups = sourceRates(paths, rates);
  assert.equal(groups.get("S01").rate, keys.filter((k) => k.startsWith("Z2-S01-")).length);
  assert.equal(groups.size, 15 + 18 + 3 + 8); // 2층 15구역, 3층 18구역, 장애인석 3곳, 플로어 8블록
  // 돔을 공간으로 본 흐름: 벽은 통과하지 못하고, 열린 곳(관중석 출입구·계단·문)으로만 밖에 닿는다
  {
    const closed = new Set(["E-10", "E-11", "E-12"]); // 1층 문 가운데 무대 뒤 1-1문만 닫고 나머지를 연 경우
    const space = makeSpace(plan, nodes, { closed, floorExits: sc["플로어_출구"] });
    const { W, N, walk, exit, dist } = space;
    const cellOf = (r, deg) => { const a = (deg * Math.PI) / 180; return Math.floor((plan.center[1] - r * Math.cos(a)) / CELL) * W + Math.floor((plan.center[0] + r * Math.sin(a)) / CELL); };
    // 2층 객석 뒷벽: 관중석 출입구(방위 0도)에서는 열려 있고, 출입구가 없는 방위 12도에서는 벽
    assert.equal(walk[N + cellOf(384, 0)], 1);
    assert.equal(walk[N + cellOf(384, 12)], 0);
    // 바깥벽: 닫은 1-1문(남쪽) 쪽은 막혀 있고, 열린 1-2문·2-2문 쪽은 밖으로 이어짐
    assert.equal(walk[cellOf(545, 180)], 0);
    assert.equal(exit[cellOf(580, 235)], 1);
    assert.equal(exit[N + cellOf(585, 0)], 1);
    // 어느 층에서든 밖까지 갈 수 있음: 플로어 가운데(1층), 2층 객석, 3층 객석. 3층은 2층을 거쳐야 해서 더 멂
    const far = [dist[cellOf(0, 0)], dist[N + cellOf(300, 0)], dist[2 * N + cellOf(440, 6)]];
    assert.ok(far.every(Number.isFinite), String(far));
    assert.ok(dist[2 * N + cellOf(440, 6)] > dist[N + cellOf(440, 6)]);
    // 1층 문을 모두 닫으면 1층에는 출구가 없고, 플로어는 계단으로 2층에 올라가야 해서 더 멀어짐
    const upOnly = makeSpace(plan, nodes, { closed: new Set(["E-10", "E-11", "E-12", "E-13", "E-14", "E-15", "E-16"]), floorExits: sc["플로어_출구"] });
    assert.ok(!upOnly.exit.subarray(0, N).some(Boolean));
    assert.ok(Number.isFinite(upOnly.dist[cellOf(0, 0)]) && upOnly.dist[cellOf(0, 0)] > dist[cellOf(0, 0)]);
    // 사람 입자: 좌석 구역에서 생겨 벽 안쪽으로만 움직이고, 샘이 멎으면 모두 밖으로 빠져 사라짐
    const crowd = makeCrowd(space, 800);
    const sources = [...sourceRates(paths, Object.fromEntries(keys.map((k) => [k, 5]))).values()];
    assert.ok(sources.every((s) => [1, 2, 3].includes(s.shape.tier)));
    const seen = new Set();
    for (let i = 0; i < 400; i++) {
      crowd.step(sources, .05);
      for (let k = 0; k < crowd.count; k++) { assert.equal(walk[crowd.cell(k)], 1, "벽 안에 들어간 입자"); seen.add(crowd.level[k]); }
    }
    assert.ok(crowd.count > 100 && seen.size === 3, `입자 ${crowd.count}개, 층 ${[...seen]}`);
    for (let i = 0; i < 6000 && crowd.count; i++) crowd.step([], .05);
    assert.equal(crowd.count, 0);
  }
  // 평면도 격자를 쓰면 그림에 그려진 구조를 따른다
  const planMask = JSON.parse(readFileSync(new URL("./data/plan_mask.json", import.meta.url), "utf8"));
  {
    const layout = floorLayout(plan, sc["플로어"], sc["플로어_무대"]);
    const about = (x, y, tolerance) => assert.ok(Math.abs(x - y) <= tolerance, `${x} ≠ ${y} (±${tolerance})`);
    const passages = passagePaths(plan, royParams.floor_passages);
    const space = makeSpace(plan, nodes, { closed: new Set(sc["닫는_문"]), floorExits: sc["플로어_출구"], mask: planMask, layout, passages });
    // 플로어 통로는 계산 모델이 거리를 재는 길과 같은 자료: 입구는 플로어 가장자리의 모서리 통로(객석 덩어리 사이), 끝은 계단실이고 길이가 모델 값과 같음
    for (const [id, pts] of Object.entries(passages)) {
      const mouth = (Math.atan2(pts[0][0] - plan.center[0], -(pts[0][1] - plan.center[1])) * 180 / Math.PI + 360) % 360;
      assert.ok([[48, 57.5], [111.5, 129], [232, 249.5], [301.5, 311.5]].some(([a0, a1]) => mouth > a0 && mouth < a1), `${id} 입구 방위 ${mouth.toFixed(1)}`);
      const end = pts.at(-1), core = nodes[id], a = (core.deg * Math.PI) / 180;
      assert.ok(Math.hypot(end[0] - plan.center[0] - core.r * Math.sin(a), end[1] - plan.center[1] + core.r * Math.cos(a)) < 12, `${id} 끝이 계단실`);
      const length = pts.slice(1).reduce((sum, p, k) => sum + Math.hypot(p[0] - pts[k][0], p[1] - pts[k][1]), 0) / PX_PER_M;
      about(length, royParams.floor_passages[id]["길이_m"], .3);
      about(royParams.floor_exits[id][0], royParams.floor_passages[id]["길"][0][0], .06);
    }
    // 계단은 통로 끝에서 시작해 계단실에서 끝남: 통로 안(플로어 높이)은 0, 계단실은 1
    about(space.climbAt(...passages["FX-069"][1]), 0, .05); about(space.climbAt(...passages["FX-069"].at(-1)), 1, .05);
    const { W, N, walk, slow, dist } = space;
    const cellOf = (r, deg) => { const a = (deg * Math.PI) / 180; return Math.floor((plan.center[1] - r * Math.cos(a)) / CELL) * W + Math.floor((plan.center[0] + r * Math.sin(a)) / CELL); };
    // 동쪽 객석 덩어리(방위 57~111도): 2층에서는 좌석이라 느린 곳, 1층에서는 벽. 예전처럼 계단실 방위(69도)로 객석을 뚫고 나가는 길이 없음
    assert.equal(walk[N + cellOf(300, 84)], 1); assert.equal(slow[N + cellOf(300, 84)], 3);
    assert.equal(walk[cellOf(300, 69)], 0); assert.equal(walk[cellOf(300, 84)], 0);
    // 객석 사이 세로 통로(방위 90.75도)와 객석 뒤 가로 통로는 빠른 길
    assert.equal(walk[N + cellOf(330, 90.75)], 1); assert.equal(slow[N + cellOf(330, 90.75)], 1);
    assert.equal(walk[N + cellOf(367, 80)], 1); assert.equal(slow[N + cellOf(367, 80)], 1);
    // 북동 모서리(방위 48~57도)는 객석이 없는 통로: 1층은 플로어에서 이어지고, 2층 객석은 아님
    assert.equal(walk[cellOf(300, 52.5)], 1); assert.equal(walk[N + cellOf(300, 52.5)], 0);
    // 객석 뒤 방들(반지름 372~462)은 벽이고 관중석 출입구 자리(방위 0도)만 뚫려 있음. 그 바깥이 복도
    assert.equal(walk[N + cellOf(420, 12)], 0); assert.equal(walk[N + cellOf(420, 0)], 1); assert.equal(walk[N + cellOf(480, 12)], 1);
    // 무대와 돌출 무대는 벽, 플로어 블록 안은 느린 곳, 블록 사이는 빠른 길
    const { stage, blocks } = layout, at = (x, y) => Math.floor(y / CELL) * W + Math.floor(x / CELL);
    assert.equal(walk[at(plan.center[0], plan.center[1])], 0, "돌출 무대");
    if (walk[at(stage.x + stage.w / 2, stage.y + 12)] !== undefined) assert.equal(walk[at(stage.x + stage.w / 2, stage.y + 12)], 0, "무대");
    const f2 = blocks.find((b) => b.id === "F2");
    assert.equal(slow[at(f2.x + f2.w / 2, f2.y + f2.h / 3)], 3); assert.equal(walk[at(f2.x + f2.w / 2, f2.y + f2.h / 3)], 1);
    // 어느 층에서든 밖까지 갈 수 있음
    const far = [dist[at(f2.x + f2.w / 2, f2.y + f2.h / 3)], dist[N + cellOf(300, 84)], dist[2 * N + cellOf(440, 6)]];
    assert.ok(far.every(Number.isFinite), String(far));
  }
  // 사람 입자는 계산 모델의 경로를 따른다: 문별로 나간 입자 비율이 모델의 문별 인원 비율과 같고, 길을 잃는 입자가 없다.
  // 1층 문을 모두 닫은 경우(로이킴 배치 그대로), 1-2·1-3문을 연 경우(2·3층 관객 일부가 계단실로 1층에 내려감),
  // 구역별 출구 배정(S4: 배정된 구역은 가까운 게이트가 아니라 배정 게이트로 감)을 모두 본다
  // 정체 모델(J1120)은 목적지에 따라 문을 고르므로 입자도 그 갈래의 길을 따라야 함
  for (const scenario of [sc, { ...sc, 닫는_문: ["E-10", "E-11", "E-12"] }, royParams.scenarios.S4, royParams.scenarios.J1120]) {
    const shut = scenario["닫는_문"], run = simulate(royNet, royParams, scenario);
    const runKeys = Object.keys(run.linkPassByStep);
    const total = (series) => Object.values(series).reduce((sum, v) => sum + v, 0);
    const sources = [...sourceRates(flowPaths(plan, { nodes, floor: scenario["플로어"] ?? {}, passages: passagePaths(plan, royParams.floor_passages) }, runKeys), Object.fromEntries(runKeys.map((k) => [k, total(run.linkPassByStep[k])]))).values()];
    assert.ok(sources.every((s) => s.outs.length), "출발 구역마다 처음 가는 점이 있어야 함");
    // 화면과 같은 공간: 평면도 그림에서 읽은 객석·통로 격자와 플로어 구조물(무대·블록)을 벽과 길로 씀
    const space = makeSpace(plan, nodes, { closed: new Set(shut), floorExits: scenario["플로어_출구"] ?? null, mask: planMask, layout: floorLayout(plan, scenario["플로어"], scenario["플로어_무대"]), passages: passagePaths(plan, royParams.floor_passages) });
    const crowd = makeCrowd(space, 6000, run.routes, { routesBy: run.routesBy, zoneGate: run.zoneGate, destShare: run.destShare });
    const lowShut = Object.keys(plan.levels).every((door) => shut.includes(door));
    for (let i = 0; i < 700; i++) {
      crowd.step(sources, .05);
      if (i % 25 === 0) for (let k = 0; k < crowd.count; k++) {
        assert.equal(space.walk[crowd.cell(k)], 1, "벽이나 구조물 안에 들어간 입자");
        // 1층 문이 모두 닫힌 조건: 1층에 있는 입자는 플로어·모서리 통로 아니면 계단실로 가는 길 위에만 있음(1층 복도를 돌지 않고 자기 계단실에서 2층으로 올라감)
        if (lowShut && crowd.level[k] === 0 && Math.hypot(crowd.x[k] - plan.center[0], crowd.y[k] - plan.center[1]) > 372) {
          assert.ok(crowd.rising(k) && space.climbAt(crowd.x[k], crowd.y[k]) >= 0, "1층 복도를 돌아다니는 입자");
        }
        // 객석 관객은 문 반대쪽 출입구로 갔다가 되돌아오지 않음. 로이킴 배치(16구역부터 안 팖)에서 객석 양 끝 바깥의 출입구(방위 118·242도)는
        // 열린 2층 문 어디에서도 멀어지는 쪽이라, 끝 구역(15·1구역) 관객도 그 앞(방위 113~123·237~247도)까지 가지 않고 문 쪽 출입구로 감
        if (lowShut && scenario["제외_구역"]?.includes("S16") && crowd.level[k] === 1) {
          const dx = crowd.x[k] - plan.center[0], dy = crowd.y[k] - plan.center[1], deg = ((Math.atan2(dx, -dy) * 180) / Math.PI + 360) % 360;
          assert.ok(Math.hypot(dx, dy) > 400 || !((deg > 113 && deg < 123) || (deg > 237 && deg < 247)), `문 반대쪽 출입구로 가는 입자 (방위 ${deg.toFixed(0)}도)`);
        }
      }
    }
    for (let i = 0; i < 8000 && crowd.count; i++) crowd.step([], .05);
    const out = Object.values(crowd.outBy).reduce((sum, n) => sum + n, 0);
    assert.ok(crowd.made > 4000, `입자 ${crowd.made}개`);
    assert.equal(crowd.count, 0);
    assert.equal(out, crowd.made, "문에 닿지 못하고 사라진 입자가 있음");
    for (const door of new Set([...Object.keys(run.doorCounts), ...Object.keys(crowd.outBy)])) {
      const model = (run.doorCounts[door] ?? 0) / run.total, seen = (crowd.outBy[door] ?? 0) / out;
      assert.ok(Math.abs(model - seen) < .025, `${door}: 모델 ${(100 * model).toFixed(1)}% / 입자 ${(100 * seen).toFixed(1)}% (${scenario["설명"]?.slice(0, 12)}, 닫은 문 ${shut.length}곳)`);
    }
  }
  // 혼잡 표시: 계산 모델에서 줄이 선 선의 들머리에 원을 놓고, 같은 자리의 줄은 합치며, 몇 명 안 되는 줄은 빼고, 많을수록 크게
  {
    const door = byKey["E-5|OUT"], hall = byKey["G-2-2|E-5"];
    const spots = jamSpots(paths, { "E-5|OUT": 40, "G-2-2|E-5": 90, "E-4|OUT": JAM_MIN - 1 });
    assert.equal(spots.length, 2);
    assert.deepEqual([spots[0].people, spots[1].people], [40, 90]); // 큰 줄이 뒤(위)에 그려짐
    assert.ok(spots[0].x === door.points[0].x && spots[1].x === hall.points[0].x);
    assert.ok(jamRadius(90) > jamRadius(40));
    assert.equal(jamSpots(paths, {}).length, 0);
  }
  // 선별 통과 기록의 합: 구역을 떠난 인원과 문을 나간 인원이 모두 8,000명
  const sum = (pick) => keys.filter(pick).reduce((s, k) => s + res.linkPassByStep[k].reduce((x, y) => x + (y ?? 0), 0), 0);
  assert.ok(Math.abs(sum((k) => k.startsWith("Z")) - 8000) < 1e-6);
  assert.ok(Math.abs(sum((k) => k.endsWith("|OUT")) - 8000) < 1e-6);
}
console.log("✓ 출발 분포 두 종류·5분 경계·좌석에서 문까지의 흐름 그림·두 날짜의 Python 기준곡선·공연별 좌석 배치");
process.exit(failed ? 1 : 0);
