import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { parseCSV, readSeats, readLinks, mergeParams, simulate } from "./egress.js";
import { STATION, CAR, WEIGHTS, destinationsFor, gateOrder, routeScenario, stationProfile, PARKING_CASES, splitParking } from "./station-modes.js";

const read = (file) => readFileSync(new URL("./data/" + file, import.meta.url), "utf8");
const bundle = JSON.parse(read("station_modes.json"));
const outside = JSON.parse(read("outside.json"));
const params = mergeParams(JSON.parse(read("real/params.json")));
const net = { zones: readSeats(parseCSV(read("real/seats.csv"))), links: readLinks(parseCSV(read("real/links.csv"))) };
assert.equal(stationProfile(bundle, "2024-12-31", "미지정"), null);
assert.deepEqual(gateOrder({a: 10, b: 7, c: 3, d: 20}, {a: "가", b: "나", c: "나", d: "다"}, ["d"]),
  [{gates: ["가", "나"], count: 10}]);
assert.deepEqual(gateOrder({}, {a: "가"}), []);

const show = bundle.shows["1121_로이킴"];
const profile = stationProfile(bundle, show.day, show.group);
assert.ok(profile.ratio > 0 && profile.ratio < 1);
const dests = destinationsFor(outside.destinations, profile);
const share = (id) => dests.find((d) => d.id === id).비율;
assert.ok(Math.abs(share(STATION) + share(CAR) - 78) < 1e-8);
assert.notEqual(share(STATION), outside.destinations.find((d) => d.id === STATION).비율);
for (const d of outside.destinations.filter((d) => ![STATION, CAR].includes(d.id))) assert.equal(share(d.id), d.비율);
const sc = routeScenario(params.scenarios.J1120, dests, outside.문_게이트);
assert.deepEqual(splitParking(dests, [0,1,0], false), dests);
assert.throws(() => splitParking(dests, [20,-1,81], false));
for (const reverse of [false,true]) {
  for (const {label, amounts} of PARKING_CASES) {
    const split = splitParking(dests, amounts, reverse);
    const cars = split.filter((d) => d.종류 === "차량");
    assert.ok(Math.abs(cars.reduce((sum,d) => sum+d.비율, 0)-share(CAR)) < 1e-8);
    assert.deepEqual(split.filter((d) => d.종류 !== "차량"), dests.filter((d) => d.종류 !== "차량"));
    const scenario = routeScenario(sc, split, outside.문_게이트);
    const ranks = (s) => gateOrder(simulate(net, params, s).doorCounts, outside.문_게이트, s.닫는_문);
    const order = ranks(scenario);
    const total = order.reduce((n,g) => n+g.gates.length*g.count, 0);
    assert.ok(Math.abs(total - sc.관객_수) < 1);
    console.log(reverse ? "경로반전" : "기본경로", label, order[0].gates, (100*order[0].count/total).toFixed(1)+"%");
    const neutral = (s) => ({ ...s, 정체_모델: { ...s.정체_모델, 문밖_가중: 0 } });
    const base = ranks(neutral(sc)), atZero = ranks(neutral(scenario));
    assert.deepEqual(base.map((g) => g.gates), atZero.map((g) => g.gates));
    assert.ok(base.every((g,i) => Math.abs(g.count-atZero[i].count)<1e-6));
  }
}
for (const weight of WEIGHTS) {
  const res = simulate(net, params, {...sc, 정체_모델: {...sc.정체_모델, 문밖_가중: weight}});
  const order = gateOrder(res.doorCounts, outside.문_게이트, sc.닫는_문);
  const total = order.reduce((n, g) => n + g.gates.length * g.count, 0);
  assert.ok(Math.abs(total - res.total) < 1);
  console.log(weight, order.map((g) => g.gates.join("=")).join(" > "), (100 * order[0].count / total).toFixed(1) + "%");
}
