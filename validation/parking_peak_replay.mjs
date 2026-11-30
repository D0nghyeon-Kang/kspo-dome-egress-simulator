// 표준 입력의 회차별 조건을 웹과 같은 엔진으로 실행해 공연 종료 후 5분별 출차 대수를 돌려줍니다.
import { readFileSync } from "node:fs";
import { mergeParams, parseCSV, readLinks, readSeats, simulate } from "../web/egress.js";
import { outsideFlow } from "../web/outside.js";

const read = (path) => readFileSync(new URL("../web/data/" + path, import.meta.url), "utf8");
const params = mergeParams(JSON.parse(read("real/params.json")));
const net = { zones: readSeats(parseCSV(read("real/seats.csv"))), links: readLinks(parseCSV(read("real/links.csv"))) };
const outside = JSON.parse(read("outside.json"));
const jobs = JSON.parse(readFileSync(0, "utf8"));
const both = process.argv.includes("--both");
const results = jobs.map(({ scenario, people, profile = "uniform" }) => {
  if (!params.scenarios[scenario]) throw new Error(`시나리오를 찾을 수 없습니다: ${scenario}`);
  const settings = { ...params.scenarios[scenario], premove_profile: profile };
  if (people != null) settings.관객_수 = people;
  const flow = outsideFlow(simulate(net, params, settings), outside.destinations, 5, outside.문_게이트);
  const car = flow.rows.find((row) => row.종류 === "차량");
  if (!both) return car.vehicles.series;
  function snapshot(row) {
    return { "5분_출차대수": row.series, "피크_구간_분": row.peakRanges, "피크_대": row.peak };
  }
  return { 기존: snapshot(car.vehicles), "60분보정": snapshot(car.vehicles60) };
});
process.stdout.write(JSON.stringify(results));
