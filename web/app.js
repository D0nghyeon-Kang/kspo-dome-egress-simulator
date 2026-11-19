// 화면 뼈대: 입력 → 계산(egress.js) → 결과·비교·보고서. 디자인은 디자이너 시안이 오면 style.css에 입힙니다.
import { parseCSV, readSeats, readLinks, mergeParams, simulate, summarize, OUT } from "./egress.js";
import { outsideFlow } from "./outside.js";

const $ = (id) => document.getElementById(id);
const state = { net: null, params: null, seatsRows: null, datasets: [], last: null, outside: null, compare: null };
const DEFAULT_WIDTHS = [2.35, 2.0, 1.8];

// ---------------------------------------------------------------- 탭
document.querySelectorAll("nav button").forEach((b) =>
  b.addEventListener("click", () => showTab(b.dataset.tab))
);
function showTab(name) {
  document.querySelectorAll("nav button").forEach((b) => b.classList.toggle("active", b.dataset.tab === name));
  document.querySelectorAll(".tab").forEach((s) => s.classList.toggle("active", s.id === `tab-${name}`));
}

// ---------------------------------------------------------------- 데이터 불러오기
async function loadText(path) {
  const r = await fetch(path);
  if (!r.ok) throw new Error(`${path}를 불러오지 못했습니다 (${r.status})`);
  return r.text();
}

async function loadDataset(id) {
  const base = `data/${id}/`;
  const [seats, links, params] = await Promise.all([
    loadText(base + "seats.csv"),
    loadText(base + "links.csv"),
    loadText(base + "params.json"),
  ]);
  state.seatsRows = parseCSV(seats);
  state.net = { zones: readSeats(state.seatsRows), links: readLinks(parseCSV(links)) };
  state.params = mergeParams(JSON.parse(params));
  state.layout = await loadText(base + "layout.json").then(JSON.parse).catch(() => null);
  // 공연장 밖 기본값은 데이터 묶음과 관계없이 같은 공연장이라 하나만 둡니다.
  state.outside ??= await loadText("data/outside.json").then(JSON.parse).catch(() => null);
  fillDestInputs();
  const info = state.datasets.find((d) => d.id === id);
  $("dataset-note").textContent = info?.note ?? "";
  $("data-badge").textContent = info?.badge ?? (info?.temporary ? "임시 데이터" : "실제 데이터");
  $("data-badge").classList.toggle("warn", !!info?.temporary);
  fillForm();
}

function doorIds() {
  return [...new Set(state.net.links.filter((l) => l.a === OUT || l.b === OUT).map((l) => (l.a === OUT ? l.b : l.a)))].sort(
    (a, b) => a.localeCompare(b, "ko", { numeric: true })
  );
}

function fillForm() {
  const p = state.params;
  $("pre0").value = p.premove_min[0];
  $("pre1").value = p.premove_min[1];
  $("flow-flat").value = p.specific_flow["평지"];
  $("flow-stair").value = p.specific_flow["계단"];
  $("speed-flat").value = p.speed_mps["평지"];
  $("speed-stair").value = p.speed_mps["계단"];
  $("boundary").value = p.boundary_m;
  $("door-width").value = state.net.links.find((l) => l.kind === "문")?.width_m ?? 2.35;
  $("doors").innerHTML = doorIds()
    .map((d) => `<label class="chip"><input type="checkbox" name="door" value="${d}">${d}</label>`)
    .join("");
  $("zones").innerHTML = state.seatsRows
    .map((r) => {
      const sold = !["N", "0", "아니오", "미판매"].includes((r["판매여부"] ?? "Y").toUpperCase());
      return `<label class="chip"><input type="checkbox" name="zone" value="${r["구역ID"]}" data-seats="${r["좌석수"]}" ${sold ? "checked" : ""}>${r["구역ID"]} <small>${Number(r["좌석수"]).toLocaleString()}</small></label>`;
    })
    .join("");
  updateTotal();
}

function updateTotal() {
  const total = [...document.querySelectorAll("input[name=zone]:checked")].reduce((s, el) => s + Number(el.dataset.seats), 0);
  $("total-people").textContent = total.toLocaleString();
}
$("zones").addEventListener("change", updateTotal);

// ---------------------------------------------------------------- 입력 → 계산 조건
function currentInputs() {
  const params = structuredClone(state.params);
  params.premove_min = [Number($("pre0").value), Number($("pre1").value)];
  params.specific_flow = { 평지: Number($("flow-flat").value), 문: Number($("flow-flat").value), 계단: Number($("flow-stair").value) };
  params.speed_mps = { 평지: Number($("speed-flat").value), 문: Number($("speed-flat").value), 계단: Number($("speed-stair").value) };
  params.boundary_m = Number($("boundary").value);
  const zones = {};
  document.querySelectorAll("input[name=zone]").forEach((el) => (zones[el.value] = el.checked ? Number(el.dataset.seats) : 0));
  const scenario = {
    설명: "지금 입력한 조건",
    닫는_문: [...document.querySelectorAll("input[name=door]:checked")].map((el) => el.value),
    구역_출발_지연_분: Number($("floor-delay").value)
      ? Object.fromEntries(state.seatsRows.filter((r) => String(r["층"]) === "3").map((r) => [r["구역ID"], Number($("floor-delay").value)]))
      : {},
    문_폭_m: Number($("door-width").value) || undefined,
    문_통과량: Number($("door-flow").value) || undefined,
  };
  return { net: { zones, links: state.net.links }, params, scenario };
}

$("form").addEventListener("submit", (e) => {
  e.preventDefault();
  $("error").textContent = "";
  try {
    const { net, params, scenario } = currentInputs();
    const res = simulate(net, params, scenario);
    state.last = { res, summary: summarize(res, "현재 조건", scenario), params, scenario };
    renderResult(state.last);
    renderCompare(net, params, scenario);
    renderOutside();
    renderReport(state.last);
    showTab("result");
  } catch (err) {
    $("error").textContent = err.message;
  }
});

// ---------------------------------------------------------------- ② 결과
const fmtMin = (s) => `${(s / 60).toFixed(1)}분`;
const fmtWait = (s) => (s >= 60 ? `${Math.floor(s / 60)}분 ${Math.round(s % 60)}초` : `${Math.round(s)}초`);
const level = (s) => (s < 30 ? "ok" : s < 120 ? "mid" : "bad");

function renderResult({ res, summary, scenario }) {
  $("r-finish").textContent = fmtMin(res.finishS);
  $("r-t90").textContent = fmtMin(res.t90S);
  $("r-total").textContent = `${Math.round(res.total).toLocaleString()}명`;
  const top = summary["병목_상위5"][0];
  $("r-maxwait").textContent = top ? fmtWait(top["최대_대기_초"]) : "-";

  $("bottlenecks").tBodies[0].innerHTML = summary["병목_상위5"]
    .map((b) => `<tr class="${level(b["최대_대기_초"])}"><td>${b["선"]}</td><td>${fmtWait(b["최대_대기_초"])}</td><td>${b["최대_대기_인원"].toLocaleString()}명</td></tr>`)
    .join("");
  const doors = doorIds();
  $("doorcounts").tBodies[0].innerHTML = doors
    .map((d) => {
      const n = res.doorCounts[d] ?? 0;
      const closed = (scenario["닫는_문"] ?? []).includes(d);
      return `<tr><td>${d}${closed ? " (닫힘)" : ""}</td><td>${Math.round(n).toLocaleString()}명</td><td>${((n / res.total) * 100).toFixed(1)}%</td></tr>`;
    })
    .join("");
  drawPlan(res, scenario);
  drawCurve(res);
}

function drawPlan(res, scenario) {
  // 외부 문을 data/<id>/layout.json의 각도(평면도 기준)에 놓은 도식. 디자이너 출구 지도가 오면 대체합니다.
  const doors = doorIds();
  const cx = 200, cy = 205, r = 150;
  const closed = new Set(scenario["닫는_문"] ?? []);
  const waitOf = (d) => res.maxWait[`${d}→${OUT}`] ?? 0;
  const angleOf = (d, i) => {
    const deg = state.layout?.doors?.[d];
    return deg !== undefined ? (deg * Math.PI) / 180 : (i / doors.length) * 2 * Math.PI;
  };
  let svg = `<circle cx="${cx}" cy="${cy}" r="${r - 40}" class="arena"/><text x="${cx}" y="${cy}" class="arena-label">KSPO DOME</text>`;
  for (const [g, deg] of Object.entries(state.layout?.gates ?? {})) {
    const a = (deg * Math.PI) / 180;
    svg += `<text x="${cx + (r + 42) * Math.sin(a)}" y="${cy - (r + 34) * Math.cos(a) + 4}" class="gate-label">${g}</text>`;
  }
  doors.forEach((d, i) => {
    const a = angleOf(d, i);
    const x = cx + r * Math.sin(a), y = cy - r * Math.cos(a);
    const cls = closed.has(d) ? "closed" : level(waitOf(d));
    const n = Math.round(res.doorCounts[d] ?? 0);
    svg += `<g class="door ${cls}"><circle cx="${x}" cy="${y}" r="17"/><text x="${x}" y="${y - 2}">${d}</text><text x="${x}" y="${y + 9}" class="small">${closed.has(d) ? "닫힘" : n.toLocaleString()}</text></g>`;
  });
  $("plan").innerHTML = svg;
}

function drawCurve(res) {
  const W = 400, H = 260, L = 48, B = 30, T = 10, R = 10;
  const pts = res.outByStep;
  const maxT = pts.length * res.dt / 60;
  const x = (i) => L + ((i + 1) * res.dt / 60 / maxT) * (W - L - R);
  const y = (v) => H - B - (v / res.total) * (H - B - T);
  const line = pts.map((v, i) => `${x(i).toFixed(1)},${y(v).toFixed(1)}`).join(" ");
  let svg = `<polyline points="${line}" class="curve"/>`;
  for (const f of [0, 0.5, 0.9, 1]) svg += `<line x1="${L}" x2="${W - R}" y1="${y(f * res.total)}" y2="${y(f * res.total)}" class="grid"/><text x="${L - 6}" y="${y(f * res.total) + 4}" class="axis" text-anchor="end">${Math.round(f * 100)}%</text>`;
  const step = maxT > 30 ? 10 : 5;
  for (let m = 0; m <= maxT; m += step) {
    const xx = L + (m / maxT) * (W - L - R);
    svg += `<text x="${xx}" y="${H - 10}" class="axis" text-anchor="middle">${m}분</text>`;
  }
  $("curve").innerHTML = svg;
}

// ---------------------------------------------------------------- ③ 비교
// 대표 시나리오(S로 시작)와 현재 조건. 시험용(T)·민감도(W)는 열로 접어 넣습니다.
function renderCompare(net, params, current) {
  const widths = params["민감도_문_폭_m"] ?? DEFAULT_WIDTHS;
  const list = Object.entries(params.scenarios).filter(([n]) => /^(S|Q)/.test(n));
  list.push(["현재", current]);
  const rows = [];
  for (const [name, sc] of list) {
    try {
      const base = summarize(simulate(net, params, sc), name, sc);
      const byWidth = widths.map((w) => summarize(simulate(net, params, { ...sc, 문_폭_m: w }), name, sc)["전원_퇴장_분"]);
      const top = base["병목_상위5"][0];
      rows.push({ name, desc: sc["설명"] ?? "", byWidth, finish: base["전원_퇴장_분"], t90: base["90%_퇴장_분"], wait: top?.["최대_대기_초"], where: top?.["선"] ?? "-" });
    } catch (err) {
      rows.push({ name, error: err.message });
    }
  }
  state.compare = { widths, rows };
  $("compare").tHead.innerHTML = `<tr><th>시나리오</th><th>설명</th>${widths.map((w) => `<th>전원 퇴장<br><small>문 폭 ${w}m</small></th>`).join("")}<th>90% 퇴장</th><th>가장 긴 대기</th><th>그곳</th></tr>`;
  $("compare").tBodies[0].innerHTML = rows
    .map((r) =>
      r.error
        ? `<tr><td>${r.name}</td><td colspan="${widths.length + 4}" class="error">${r.error}</td></tr>`
        : `<tr class="${level(r.wait ?? 0)}"><td>${r.name}</td><td>${r.desc}</td>${r.byWidth.map((v) => `<td>${v}분</td>`).join("")}<td>${r.t90}분</td><td>${r.wait != null ? fmtWait(r.wait) : "-"}</td><td>${r.where}</td></tr>`
    )
    .join("");
  $("compare-note").textContent = `90% 퇴장·가장 긴 대기는 각 시나리오의 기본 문 폭(입력 데이터 값${current["문_폭_m"] ? `, '현재'는 입력한 ${current["문_폭_m"]}m` : ""}) 기준입니다.`;
}

// ---------------------------------------------------------------- ④ 공연장 밖
function fillDestInputs() {
  const dests = state.outside?.destinations ?? [];
  $("dest-inputs").tBodies[0].innerHTML = dests
    .map((d, i) => `<tr><td>${d.id}</td><td><input type="number" min="0" step="1" data-i="${i}" data-k="비율" value="${d.비율}"></td><td><input type="number" min="0" step="1" data-i="${i}" data-k="도보_분" value="${d.도보_분}"></td></tr>`)
    .join("");
}
$("dest-inputs").addEventListener("change", (e) => {
  const el = e.target;
  if (!el.dataset.k) return;
  state.outside.destinations[Number(el.dataset.i)][el.dataset.k] = Number(el.value);
  renderOutside();
  if (state.last) renderReport(state.last);
});

const DEST_COLORS = ["#2b6cb0", "#6b46c1", "#2c7a7b", "#c05621", "#718096", "#b83280"];

function renderOutside() {
  if (!state.last || !state.outside) return;
  const flow = outsideFlow(state.last.res, state.outside.destinations, state.outside.binMin ?? 5);
  state.lastOutside = flow;
  const W = 640, H = 280, L = 52, B = 30, T = 10, R = 10;
  const maxV = Math.max(1, ...flow.rows.flatMap((r) => r.series));
  const nb = flow.bins.length;
  const x = (i) => L + ((i + 0.5) / nb) * (W - L - R);
  const y = (v) => H - B - (v / maxV) * (H - B - T);
  let svg = "";
  for (const f of [0, 0.5, 1]) svg += `<line x1="${L}" x2="${W - R}" y1="${y(f * maxV)}" y2="${y(f * maxV)}" class="grid"/><text x="${L - 6}" y="${y(f * maxV) + 4}" class="axis" text-anchor="end">${Math.round(f * maxV).toLocaleString()}</text>`;
  flow.bins.forEach((m, i) => {
    if (i % 2 === 0) svg += `<text x="${x(i)}" y="${H - 10}" class="axis" text-anchor="middle">${m}분</text>`;
  });
  flow.rows.forEach((r, k) => {
    const pts = r.series.map((v, i) => `${x(i).toFixed(1)},${y(v).toFixed(1)}`).join(" ");
    svg += `<polyline points="${pts}" fill="none" stroke="${DEST_COLORS[k % DEST_COLORS.length]}" stroke-width="2"/>`;
  });
  $("outside-chart").innerHTML = svg;
  $("outside-caption").textContent = `${flow.binMin}분마다 목적지에 도착하는 인원 (가로: 공연 종료 후 시간)`;
  $("outside-legend").innerHTML = flow.rows.map((r, k) => `<span style="color:${DEST_COLORS[k % DEST_COLORS.length]}">━</span> ${r.id}`).join(" &nbsp; ");
  $("outside-table").tBodies[0].innerHTML = flow.rows
    .map((r) => {
      const cars = r.perCar
        ? ` <small>(차량 약 ${Math.round(r.total / r.perCar).toLocaleString()}대${r.capPerMin ? `, 출구 ${r.capPerMin}대/분 · 최대 대기 ${r.maxQueueCars.toLocaleString()}대` : ""})</small>`
        : "";
      const peakCars = r.perCar ? ` <small>(약 ${Math.round(r.peak / r.perCar).toLocaleString()}대)</small>` : "";
      return `<tr><td>${r.id}</td><td>${Math.round(r.total).toLocaleString()}명${cars}</td><td>${r.first ?? "-"}~${r.last ?? "-"}분</td><td>${r.peakFrom}~${r.peakFrom + flow.binMin}분</td><td>${Math.round(r.peak).toLocaleString()}명${peakCars}</td></tr>`;
    })
    .join("");
}

// ---------------------------------------------------------------- ④ 보고서
function renderReport({ res, summary, params, scenario }) {
  const top = summary["병목_상위5"];
  const closed = scenario["닫는_문"]?.length ? scenario["닫는_문"].join(", ") : "없음";
  const delays = Object.values(scenario["구역_출발_지연_분"] ?? {});
  const doorW = scenario["문_폭_m"] ?? state.net.links.find((l) => l.kind === "문")?.width_m;
  const cmp = state.compare;
  const cmpTable = cmp
    ? `<table><thead><tr><th>시나리오</th>${cmp.widths.map((w) => `<th>문 폭 ${w}m</th>`).join("")}<th>가장 긴 대기</th></tr></thead><tbody>${cmp.rows
        .filter((r) => !r.error)
        .map((r) => `<tr><td>${r.name} ${r.desc}</td>${r.byWidth.map((v) => `<td>${v}분</td>`).join("")}<td>${r.wait != null ? fmtWait(r.wait) : "-"}</td></tr>`)
        .join("")}</tbody></table>`
    : "";
  const out = state.lastOutside;
  const outList = out
    ? `<ul>${out.rows
        .map((r) => `<li>${r.id}: 약 ${Math.round(r.total).toLocaleString()}명, 가장 붐비는 때 종료 후 ${r.peakFrom}~${r.peakFrom + out.binMin}분 (${Math.round(r.peak).toLocaleString()}명)</li>`)
        .join("")}</ul>`
    : "";
  $("report").innerHTML = `
    <h2>공연 퇴장 안전 검토 요약</h2>
    <p>관객 <b>${Math.round(res.total).toLocaleString()}명</b> 기준, 전원 퇴장까지 <b>${fmtMin(res.finishS)}</b>, 90% 퇴장까지 <b>${fmtMin(res.t90S)}</b>이 걸립니다.</p>
    <h3>병목 위치와 권장 사항</h3>
    <ol>${top.slice(0, 3).map((b) => `<li>${b["선"]}: 최대 ${fmtWait(b["최대_대기_초"])} 대기, 줄 ${b["최대_대기_인원"].toLocaleString()}명 → 안내 인력 우선 배치 검토</li>`).join("")}</ol>
    <h3>대표 시나리오와 문 폭 범위 (전원 퇴장 시간)</h3>
    ${cmpTable}
    <h3>공연장 밖 (가정값 기준)</h3>
    ${outList}
    <h3>계산 조건</h3>
    <ul>
      <li>닫은 외부 문: ${closed}</li>
      <li>출발 퍼짐: 종료 후 ${params.premove_min[0]}~${params.premove_min[1]}분, 3층 출발 지연 ${delays[0] ?? 0}분</li>
      <li>외부 문 폭: ${doorW}m (가정값, 기관 확인 중)</li>
      <li>통과 속도: 문 ${scenario["문_통과량"] ?? params.specific_flow["문"]}, 평지 ${params.specific_flow["평지"]}, 계단 ${params.specific_flow["계단"]} 명/초/m · 보행 속도: 평지 ${params.speed_mps["평지"]}, 계단 ${params.speed_mps["계단"]} m/초</li>
    </ul>
    <p class="hint">이 결과는 문헌 기준값과 가정값으로 계산한 계획용 추정이며, 문별 실측으로 검증된 값이 아닙니다. 재해대처계획의 피난 계획 검토 자료로 활용할 수 있습니다.</p>`;
}
$("print").addEventListener("click", () => window.print());

// ---------------------------------------------------------------- 시작
(async () => {
  try {
    state.datasets = JSON.parse(await loadText("data/index.json"));
    $("dataset").innerHTML = state.datasets.map((d) => `<option value="${d.id}">${d.name}</option>`).join("");
    $("dataset").addEventListener("change", (e) => loadDataset(e.target.value));
    await loadDataset(state.datasets[0].id);
    $("form").requestSubmit();
    showTab("input");
  } catch (err) {
    $("error").textContent = err.message;
  }
})();
