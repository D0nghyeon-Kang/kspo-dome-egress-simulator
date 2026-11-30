import { buildReleaseSearch, chooseReleasePlan } from "./release-search.js?v=release-replay-2";

import {buildReleaseReplay} from "./release-replay.js?v=release-replay-2";

let settings, search;
self.onmessage = ({data: {id, context, budget}}) => {
  try {
    if (context) {
      settings = context;
      search = null;
    }
    const {net, params, scenario} = settings;
    search ??= buildReleaseSearch(net, params, scenario, (done, total) => self.postMessage({id, done, total}));
    const best = chooseReleasePlan(search, budget);
    const result = {baseline: search.baseline, active: search.active, best};
    if (!best) {
      self.postMessage({id, result});
      return;
    }
    self.postMessage({id, preparingReplay: true});
    const replay = {
      baseline: buildReleaseReplay(net, params, scenario, [0, 0, 0], 1),
      full: buildReleaseReplay(net, params, scenario, best.minutes, 1),
      half: buildReleaseReplay(net, params, scenario, best.minutes, 0.5),
    };
    result.half = {peak: replay.half.peak, t90: replay.half.t90};
    const transfer = Object.values(replay).flatMap(run => [
      run.out, ...Object.values(run.passed), ...Object.values(run.queues),
    ].map(series => series.buffer));
    self.postMessage({id, result, replay}, transfer);
  } catch (error) {
    self.postMessage({id, error: error.message});
  }
};
