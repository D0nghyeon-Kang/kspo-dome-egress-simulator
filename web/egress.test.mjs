// 브라우저용 계산(web/egress.js)이 파이썬 계산(model/egress.py)과 같은 결과를 내는지 확인합니다.
// 실행: node web/egress.test.mjs   (먼저 파이썬 결과를 만듭니다: python3 web/py_reference.py)
import { readFileSync } from "node:fs";
import assert from "node:assert/strict";
import { outsideFlow } from "./outside.js";
import { parseCSV, readSeats, readLinks, mergeParams, simulate, summarize } from "./egress.js";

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
assert.deepEqual(simulate(single, params, { 동시_출발: true }).maxQueue, {});
assert.throws(() => simulate(single, params, { 관객_수: 0 }), /1명 이상의 정수/);
assert.equal(simulate(single, params, { 관객_수: 8041 }).total, 8041);
const tenPeople = { dt: 5, doorOutByStep: { A: [10] } };
const parking = outsideFlow(tenPeople, [{ id: "주차장", 비율: 100, 도보_분: 0, 차량당_인원: 2, 출구_처리량_대_분: 1 }], 1).rows[0];
assert.equal(parking.arrival.total, 10);
assert.equal(parking.arrival.last, 1);
assert.equal(parking.vehicles.total, 5);
assert.equal(parking.vehicles.last, 5);
assert.equal(parking.vehicles.peak, 1);
process.exit(failed ? 1 : 0);
