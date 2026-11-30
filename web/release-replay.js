import {simulate} from "./egress.js?v=release-replay-2";
import {fiveMinuteExits} from "./departure-view.js";
import {releaseScenario} from "./release-search.js?v=release-replay-2";

export function buildReleaseReplay(net, params, scenario, minutes, compliance) {
  const applied = releaseScenario(scenario, minutes, compliance);
  const res = simulate(net, params, applied, 6, {recordQueues: true});
  const passed = {}, queues = {};
  for (const [link, steps] of Object.entries(res.linkPassByStep)) {
    let cumulative = 0;
    passed[link] = Float64Array.from(steps, n => cumulative += n ?? 0);
  }
  let peak = 0, peakAt = 0;
  for (const [link, steps] of Object.entries(res.linkQueues)) {
    queues[link] = Float64Array.from(steps, (n, i) => {
      const seconds = (i + 1) * res.dt;
      if (n > peak || (n === peak && seconds < peakAt)) {
        peak = n;
        peakAt = seconds;
      }
      return n ?? 0;
    });
  }
  return {dt: res.dt, finish: res.finishS, peak: Math.round(peak), peakAt, t90: res.t90S,
          bins: fiveMinuteExits(res), out: Float64Array.from(res.outByStep), passed, queues};
}

export function releaseFrame(run, seconds) {
  // 배열 0번은 첫 계산 스텝이 끝난 순간이다. 한쪽이 먼저 끝나도 공동 시계는 계속 간다.
  const i = Math.floor(seconds / run.dt) - 1;
  const prior = Math.floor((seconds - 60) / run.dt) - 1;
  const cumulativeAt = (series, step) => series[Math.min(step, series.length - 1)] ?? 0;
  const rates = {}, queues = {};
  for (const [link, series] of Object.entries(run.passed)) {
    const recent = cumulativeAt(series, i) - cumulativeAt(series, prior);
    if (recent > 0) rates[link] = recent;
  }
  let longest = 0;
  for (const [link, series] of Object.entries(run.queues)) {
    const n = series[i] ?? 0;
    if (n > 0) queues[link] = n;
    longest = Math.max(longest, n);
  }
  return {out: Math.round(cumulativeAt(run.out, i)), longest: Math.round(longest), rates, queues};
}
