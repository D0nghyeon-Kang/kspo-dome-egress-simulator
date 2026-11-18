// 공연장 밖 연결: 외부 문을 나간 사람이 역·주차장·버스로 언제 얼마나 도착하는지 계산합니다.
// 목적지별 비율과 도보 시간은 data/<id>/outside.json의 가정값이며, 화면에서 바꿀 수 있습니다.
// 지하철 승차 비교(데이터 입력값)와 출차 분석(데이터 분석)이 나오면 그 값으로 바꿉니다.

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
  const bins = Array.from({ length: nBins }, (_, i) => i * binMin);

  const rows = dests.map((d) => {
    const share = Math.max(0, Number(d.비율) || 0) / totalShare;
    const walkS = (Number(d.도보_분) || 0) * 60;
    const series = new Array(nBins).fill(0);
    outStep.forEach((v, i) => {
      if (!v) return;
      const arriveMin = ((i + 1) * dt + walkS) / 60;
      series[Math.min(nBins - 1, Math.floor(arriveMin / binMin))] += v * share;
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
      perCar: d.차량당_인원 ? Number(d.차량당_인원) : null,
      series,
      total,
      peak: series[peakI],
      peakFrom: bins[peakI],
      first: firstI >= 0 ? bins[firstI] : null,
      last: firstI >= 0 ? bins[lastI] + binMin : null,
    };
  });
  return { binMin, bins, rows };
}
