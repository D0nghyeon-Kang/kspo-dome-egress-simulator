const format = (n) => Math.round(n).toLocaleString("ko-KR");
export const PROFILE_NAMES = { uniform: "균등 출발", centered: "중간 집중" };

// (0, 5분], (5분, 10분] … : 마지막 부분 구간까지 포함한 외부 문 통과량.
export function fiveMinuteExits(result) {
  const bins = [];
  let previous = 0;
  for (let i = 0; i < result.outByStep.length; i++) {
    const total = result.outByStep[i];
    const bin = Math.ceil((i + 1) * result.dt / 300) - 1;
    bins[bin] = (bins[bin] ?? 0) + (total - previous);
    previous = total;
  }
  return bins;
}

function wholePeople(bins) {
  let total = 0;
  return bins.map((n) => {
    const before = Math.round(total);
    total += n;
    return Math.round(total) - before;
  });
}

// SVG는 상대적인 모양, 표는 누적 반올림을 사용한 합계 보존 정수 인원.
export function renderExitChart(figure, series, difference = null) {
  const svg = figure.querySelector("svg"), table = figure.querySelector("table");
  const bins = Math.max(1, ...series.map((s) => s.bins.length));
  const ymax = Math.max(1, ...series.flatMap((s) => s.bins));
  const w = 600, left = 52, right = 12, top = 18, bottom = 147;
  const slot = (w - left - right) / bins, group = slot * 0.78;
  const y = (n) => bottom - n / ymax * (bottom - top);
  const counts = series.map((s) => wholePeople(s.bins));
  let marks = "";
  for (const f of [0, 0.5, 1]) {
    const v = Math.round(ymax * f);
    marks += `<path class="profile-grid" d="M${left} ${y(v)}H${w-right}"/><text class="profile-axis" x="${left-5}" y="${y(v)+4}" text-anchor="end">${format(v)}</text>`;
  }
  let rows = "";
  const labelStep = Math.max(1, Math.ceil(bins / 10));
  for (let i = 0; i < bins; i++) {
    const x = left + i * slot;
    const band = `${i*5}~${(i+1)*5}분`;
    const cells = counts.map(c => `<td>${format(c[i] ?? 0)}</td>`);
    if (difference) {
      const delta = (counts[difference.to][i] ?? 0) - (counts[difference.from][i] ?? 0);
      cells.push(`<td>${delta > 0 ? "+" : ""}${format(delta)}</td>`);
    }
    rows += `<tr><th scope="row">${band}</th>${cells.join("")}</tr>`;
    if (i % labelStep === 0) marks += `<text class="profile-axis" x="${x}" y="166" text-anchor="middle">${i*5}</text>`;
    series.forEach((s, k) => {
      const value = s.bins[i] ?? 0, bx = x + (slot-group)/2 + k*group/series.length;
      marks += `<rect class="exit-bar ${s.profile}" x="${bx}" y="${y(value)}" width="${group/series.length*0.9}" height="${Math.max(0,bottom-y(value))}"><title>${band} · ${s.name} ${format(counts[k][i] ?? 0)}명</title></rect>`;
    });
  }
  marks += `<text class="profile-axis" x="${w-right}" y="166" text-anchor="end">${bins*5}분</text>`;
  svg.setAttribute("viewBox", "0 0 600 176");
  svg.innerHTML = marks + `<line class="profile-cursor" y1="${top}" y2="${bottom}" visibility="hidden"/>`;
  svg.dataset.endMinutes = bins*5;
  figure.querySelector(".exit-legend").innerHTML = series.map((s) => `<span><i class="exit-key ${s.profile}"></i>${s.name}</span>`).join("");
  table.tHead.innerHTML = `<tr><th scope="col">종료 후</th>${series.map((s) => `<th scope="col">${s.name} (명)</th>`).join("")}${difference ? `<th scope="col">${difference.label} (명)</th>` : ""}</tr>`;
  table.tBodies[0].innerHTML = rows;
}

export function setExitCursor(figure, seconds) {
  const svg = figure.querySelector("svg"), mark = svg.querySelector(".profile-cursor");
  if (!mark) return;
  const x = 52 + Math.min(1, seconds / (Number(svg.dataset.endMinutes)*60)) * (600-52-12);
  mark.setAttribute("x1", x); mark.setAttribute("x2", x); mark.setAttribute("visibility", "visible");
}

export function showObservation(panel, data, dayIndex) {
  const day = data.days[dayIndex], points = day.points;
  const left = 42, bottom = 157, width = 534, height = 137;
  const x = (min) => left + min / data.score_min * width;
  const y = (pct) => bottom - pct/100 * height;
  const svg = panel.querySelector(".observed-plot");
  let plot = "";
  for (const pct of [0, 50, 100]) plot += `<path class="profile-grid" d="M${left} ${y(pct)}h${width}"/><text class="profile-axis" text-anchor="end" x="${left-4}" y="${y(pct)+4}">${pct}%</text>`;
  for (const min of [0, 15, 30, 45, 60]) plot += `<text class="profile-axis" text-anchor="middle" x="${x(min)}" y="178">${min}분</text>`;
  for (const [column, key] of [[2,"uniform"],[3,"centered"]]) {
    plot += `<polyline class="obs-model ${key}" points="${points.map((p) => `${x(p[0])},${y(p[column])}`).join(" ")}"/>`;
  }
  for (const [min, pct] of points) plot += `<circle class="obs-point" cx="${x(min)}" cy="${y(pct)}" r="3.5"><title>종료 후 ${min}분 · 공원 인구 감소 ${pct.toFixed(1)}%</title></circle>`;
  svg.innerHTML = plot;
  panel.querySelector(".obs-date").textContent = `${day.date.slice(5).replace("-", "/")} · 종료 ${day.end.slice(-5)} (±${day.uncertainty_min}분) · 기준시각 ${day.n}개`;
  panel.querySelectorAll("[data-obs-day]").forEach((b) => b.setAttribute("aria-pressed", Number(b.dataset.obsDay) === dayIndex));
}
