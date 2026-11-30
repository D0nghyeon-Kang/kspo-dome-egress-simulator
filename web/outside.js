// 공연장 밖 연결: 외부 문을 나간 사람이 역·주차장·버스로 언제 얼마나 도착하는지 계산합니다.
// 목적지별 비율과 도보 시간은 data/outside.json 값이며, 화면에서 바꿀 수 있습니다.
// 도보 시간은 게이트별(도보_분_게이트)로 줄 수 있고, 문→게이트 대응(doorGate)이 있으면 문마다 자기 게이트 값을 씁니다.
// 주차장은 출구 처리량(대/분)만큼만 차가 빠져나가는 대기 줄로 계산합니다(2025년 공연일 출차 실측의 10분 최대값 기준).

export const PARKING_DELAY_MIN = 60;

export function peakRanges(series, binMin) {
  const peak = Math.max(0, ...series);
  const ranges = [];
  if (peak <= 1e-9) return ranges;
  series.forEach((v, i) => {
    if (v <= 0 || peak - v > 1e-7) return;
    const start = i * binMin, end = start + binMin;
    const prev = ranges.at(-1);
    if (prev && prev[1] === start) prev[1] = end;
    else ranges.push([start, end]);
  });
  return ranges;
}

export function peakBand(row) {
  return row.peakRanges.map(([from, to]) => `${from}~${to}분`).join(", ") || "—";
}

function groupMinutes(minutes, binMin, nBins, delayMin = 0) {
  const series = new Array(nBins + Math.ceil(delayMin / binMin)).fill(0);
  minutes.forEach((v, m) => { series[Math.floor((m + delayMin) / binMin)] += v; });
  const total = series.reduce((s, v) => s + v, 0);
  const peak = Math.max(...series);
  const first = series.findIndex((v) => v > 1e-9);
  const last = series.length - 1 - [...series].reverse().findIndex((v) => v > 1e-9);
  const ranges = peakRanges(series, binMin);
  return { series, total, peak, peakRanges: ranges, peakFrom: ranges[0]?.[0] ?? null,
    first: first < 0 ? null : first * binMin, last: first < 0 ? null : (last + 1) * binMin };
}

/**
 * @param {object} res      simulate() 결과 (doorOutByStep, dt 필요)
 * @param {Array}  dests    [{id, 비율, 도보_분, 차량당_인원?}]  비율 합은 1이 아니어도 됨(정규화)
 * @param {number} binMin   묶는 단위(분)
 * @param {object} doorGate {문ID: 게이트} — 있으면 d.도보_분_게이트[게이트]를 씀
 * @returns {{binMin, bins: number[], rows: Array}}
 */
export function outsideFlow(res, dests, binMin = 5, doorGate = null) {
  const dt = res.dt;
  const doors = Object.entries(res.doorOutByStep ?? {});
  const tagged = res.doorOutByDestination ?? {};
  const taggedTotal = {};
  for (const [id, byDoor] of Object.entries(tagged)) {
    if (!dests.some((d) => d.id === id)) throw new Error(`실외 목적지 설정에 ${id}이(가) 없습니다.`);
    for (const [door, counts] of Object.entries(byDoor)) {
      const total = taggedTotal[door] ??= [];
      counts.forEach((count, i) => { total[i] = (total[i] ?? 0) + count; });
    }
  }
  const walkOf = (d, door) => {
    const g = doorGate?.[door];
    const v = g && d.도보_분_게이트 ? d.도보_분_게이트[g] : undefined;
    return Number(v ?? d.도보_분) || 0;
  };
  const totalShare = dests.reduce((s, d) => s + Math.max(0, Number(d.비율) || 0), 0) || 1;
  const maxWalk = Math.max(0, ...dests.flatMap((d) => doors.map(([door]) => walkOf(d, door))), ...dests.map((d) => Number(d.도보_분) || 0));
  const steps = Math.max(0, ...doors.map(([, a]) => a.length));
  const nBins = Math.ceil((steps * dt) / 60 / binMin + maxWalk / binMin) + 1;

  const rows = dests.map((d) => {
    const share = Math.max(0, Number(d.비율) || 0) / totalShare;
    const perCar = d.차량당_인원 ? Number(d.차량당_인원) : null;
    const capPerMin = d.출구_처리량_대_분 ? Number(d.출구_처리량_대_분) : null;
    // 1분 단위 도착 인원
    const arrive = [];
    for (const [door, arr] of doors) {
      const walkS = walkOf(d, door) * 60;
      arr.forEach((v, i) => {
        if (!v) return;
        const m = Math.floor(((i + 1) * dt + walkS) / 60);
        const unassigned = Math.max(0, v - (taggedTotal[door]?.[i] ?? 0));
        const people = (tagged[d.id]?.[door]?.[i] ?? 0) + unassigned * share;
        arrive[m] = (arrive[m] ?? 0) + people;
      });
    }
    // 주차장: 차가 출구 처리량(대/분)만큼만 빠져나감 → 대기 줄
    let leave = arrive;
    let maxQueueCars = 0;
    if (perCar && capPerMin) {
      leave = [];
      let q = 0;
      for (let m = 0; m < arrive.length || q > 1e-6; m++) {
        q += (arrive[m] ?? 0) / perCar;
        const out = Math.min(q, capPerMin);
        q -= out;
        leave[m] = out * perCar;
        maxQueueCars = Math.max(maxQueueCars, q);
      }
    }
    const nB = Math.max(nBins, Math.ceil(leave.length / binMin) + 1);
    const arrival = groupMinutes(arrive, binMin, nB);
    const departurePeople = leave === arrive ? arrival : groupMinutes(leave, binMin, nB);
    const cars = perCar ? leave.map((v) => v / perCar) : null;
    const vehicles = cars ? groupMinutes(cars, binMin, nB) : null;
    const vehicles60 = cars ? groupMinutes(cars, binMin, nB, PARKING_DELAY_MIN) : null;
    return {
      id: d.id,
      종류: d.종류 ?? "",
      share,
      walkMin: Number(d.도보_분) || 0,
      perCar,
      capPerMin,
      maxQueueCars: Math.round(maxQueueCars),
      ...departurePeople, // 기존 분석 코드의 인원 환산 시계열
      arrival,
      vehicles, vehicles60,
    };
  });
  const len = Math.max(0, ...rows.map((r) => r.series.length));
  rows.forEach((r) => {
    for (const series of new Set([r.series, r.arrival.series, r.vehicles?.series].filter(Boolean))) {
      while (series.length < len) series.push(0);
    }
  });
  const binsAll = Array.from({ length: len }, (_, i) => i * binMin);
  return { binMin, bins: binsAll, rows };
}
