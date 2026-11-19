// 공연장 밖 연결: 외부 문을 나간 사람이 역·주차장·버스로 언제 얼마나 도착하는지 계산합니다.
// 목적지별 비율과 도보 시간은 data/<id>/outside.json의 가정값이며, 화면에서 바꿀 수 있습니다.
// 주차장은 출구 처리량(대/분)만큼만 차가 빠져나가는 대기 줄로 계산합니다(2025년 공연일 출차 실측의 10분 최대값 기준).

/**
 * @param {object} res      simulate() 결과 (doorOutByStep, dt 필요)
 * @param {Array}  dests    [{id, 비율, 도보_분, 차량당_인원?}]  비율 합은 1이 아니어도 됨(정규화)
 * @param {number} binMin   묶는 단위(분)
 * @returns {{binMin, bins: number[], rows: Array}}
 */
export function outsideFlow(res, dests, binMin = 5) {
  const dt = res.dt;
  // 모든 외부 문을 합친 스텝별 퇴장 인원
  const outStep = [];
  for (const arr of Object.values(res.doorOutByStep ?? {})) {
    arr.forEach((v, i) => {
      if (v) outStep[i] = (outStep[i] ?? 0) + v;
    });
  }
  const totalShare = dests.reduce((s, d) => s + Math.max(0, Number(d.비율) || 0), 0) || 1;
  const maxWalk = Math.max(0, ...dests.map((d) => Number(d.도보_분) || 0));
  const nBins = Math.ceil((outStep.length * dt) / 60 / binMin + maxWalk / binMin) + 1;

  const rows = dests.map((d) => {
    const share = Math.max(0, Number(d.비율) || 0) / totalShare;
    const walkS = (Number(d.도보_분) || 0) * 60;
    const perCar = d.차량당_인원 ? Number(d.차량당_인원) : null;
    const capPerMin = d.출구_처리량_대_분 ? Number(d.출구_처리량_대_분) : null;
    // 1분 단위 도착 인원
    const arrive = [];
    outStep.forEach((v, i) => {
      if (!v) return;
      const m = Math.floor(((i + 1) * dt + walkS) / 60);
      arrive[m] = (arrive[m] ?? 0) + v * share;
    });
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
    const series = new Array(nB).fill(0);
    leave.forEach((v, m) => {
      if (v) series[Math.floor(m / binMin)] += v;
    });
    const total = series.reduce((s, v) => s + v, 0);
    let peakI = 0;
    series.forEach((v, i) => {
      if (v > series[peakI]) peakI = i;
    });
    const firstI = series.findIndex((v) => v > 0.5);
    const lastI = series.length - 1 - [...series].reverse().findIndex((v) => v > 0.5);
    return {
      id: d.id,
      종류: d.종류 ?? "",
      share,
      walkMin: Number(d.도보_분) || 0,
      perCar,
      capPerMin,
      maxQueueCars: Math.round(maxQueueCars),
      series,
      total,
      peak: series[peakI],
      peakFrom: peakI * binMin,
      first: firstI >= 0 ? firstI * binMin : null,
      last: firstI >= 0 ? lastI * binMin + binMin : null,
    };
  });
  const len = Math.max(...rows.map((r) => r.series.length));
  rows.forEach((r) => {
    while (r.series.length < len) r.series.push(0);
  });
  const binsAll = Array.from({ length: len }, (_, i) => i * binMin);
  return { binMin, bins: binsAll, rows };
}
