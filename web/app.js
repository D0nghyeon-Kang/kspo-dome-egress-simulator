// 화면: 입력 → 계산(egress.js) → 병목 결과·공연장 밖(outside.js) → 시나리오 비교 → 보고서.
// 화면 구성은 팀 와이어프레임(Figma, 2026-11-22)을 따릅니다.
import { parseCSV, readSeats, readLinks, mergeParams, simulate, summarize, OUT } from "./egress.js";
import { outsideFlow } from "./outside.js";

const $ = (id) => document.getElementById(id);
const state = {
  net: null, params: null, seatsRows: null, datasets: [], layout: null, outside: null,
  unsold: new Set(), closed: new Set(), last: null, runs: null, ab: { A: "S1", B: "S2" },
  selDoor: null, filter: "all",
};
const WIDTHS = [2.35, 2.0, 1.8];
const FLOWS = [1.3, 0.92];
const LETTER = { A: "A", B: "B" };

// ---------------------------------------------------------------- 공통
const fmtMin = (s) => `${(s / 60).toFixed(1)}분`;
const fmtWait = (s) => (s >= 60 ? `${Math.floor(s / 60)}분 ${Math.round(s % 60)}초` : `${Math.round(s)}초`);
const level = (s) => (s < 30 ? "ok" : s < 120 ? "mid" : "bad");
const num = (n) => Math.round(n).toLocaleString();
const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
const sectionOf = (zoneId) => zoneId.split("-")[1];
const prettyLink = (k) => {
  const [a, b] = k.split("→");
  if (b === OUT) return `${a} 외부 문`;
  const corr = /^C-2-(\d+)$/;
  if (corr.test(a) && corr.test(b)) {
    // 복도 C-2-k: 게이트 앞 복도점은 2-2문 C-2-01, 2-3문 C-2-03, 2-1문 C-2-11 (model/make_real.py GATES)
    const k = Number(b.slice(4)), ring = (x, y) => Math.min(Math.abs(x - y), 12 - Math.abs(x - y));
    const gate = [[1, "북쪽 2-2문"], [3, "동쪽 2-3문"], [11, "서쪽 2-1문"]].sort((p, q) => ring(k, p[0]) - ring(k, q[0]))[0][1];
    return `${gate}으로 가는 2층 복도`;
  }
  return `${a} → ${b}`;
};

function showTab(name) {
  if ((name === "compare" || name === "report") && state.rangePending) {
    const p = state.rangePending;
    state.rangePending = null;
    renderRange(p);
  }
  document.querySelectorAll(".steps button").forEach((b) => b.classList.toggle("active", b.dataset.tab === name));
  document.querySelectorAll(".tab").forEach((s) => s.classList.toggle("active", s.id === `tab-${name}`));
  window.scrollTo({ top: 0 });
}
document.querySelectorAll(".steps button").forEach((b) => b.addEventListener("click", () => showTab(b.dataset.tab)));
$("truth-link").addEventListener("click", (e) => {
  if (!e.target.closest("a")) return;
  e.preventDefault();
  showTab("compare");
  requestAnimationFrame(() => $("band-truth").scrollIntoView({ behavior: REDUCED ? "auto" : "smooth", block: "start" }));
});
document.querySelectorAll("[data-go]").forEach((b) => b.addEventListener("click", () => showTab(b.dataset.go)));

// ---------------------------------------------------------------- 데이터
async function loadText(path) {
  const r = await fetch(path);
  if (!r.ok) throw new Error(`${path}를 불러오지 못했습니다 (${r.status})`);
  return r.text();
}

async function loadDataset(id) {
  const base = `data/${id}/`;
  const [seats, links, params] = await Promise.all(["seats.csv", "links.csv", "params.json"].map((f) => loadText(base + f)));
  state.seatsRows = parseCSV(seats);
  state.net = { zones: readSeats(state.seatsRows), links: readLinks(parseCSV(links)) };
  state.params = mergeParams(JSON.parse(params));
  state.layout = await loadText(base + "layout.json").then(JSON.parse).catch(() => null);
  state.outside ??= await loadText("data/outside.json").then(JSON.parse).catch(() => null);
  const info = state.datasets.find((d) => d.id === id);
  $("dataset-note").textContent = info?.note ?? "";
  $("data-badge").textContent = info?.badge ?? (info?.temporary ? "임시 데이터" : "실제 데이터");
  $("data-badge").classList.toggle("warn", !!info?.temporary);
  state.unsold = new Set();
  state.closed = new Set();
  fillForm();
  fillDestInputs();
}

function doorIds() {
  return [...new Set(state.net.links.filter((l) => l.a === OUT || l.b === OUT).map((l) => (l.a === OUT ? l.b : l.a)))].sort(
    (a, b) => a.localeCompare(b, "ko", { numeric: true })
  );
}

// 구역(S01~S52, ACC, BOX)별 좌석 수와 층
function sections() {
  const m = new Map();
  for (const r of state.seatsRows) {
    const s = sectionOf(r["구역ID"]);
    const cur = m.get(s) ?? { id: s, floor: String(r["층"]), seats: 0 };
    cur.seats += Number(r["좌석수"]);
    m.set(s, cur);
  }
  return m;
}
const ringSections = () => [...sections().values()].filter((s) => /^S\d+$/.test(s.id));

// ---------------------------------------------------------------- ① 입력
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
  const presets = Object.entries(p.scenarios).filter(([, sc]) => sc["공연_프리셋"]);
  $("preset").innerHTML = '<option value="all">전 좌석 판매 (기본)</option>' + presets
    .map(([k, sc]) => `<option value="${esc(k)}">${esc(sc["공연_프리셋"])}</option>`).join("");
  $("audience").value = "";
  $("floor-n").value = "";
  $("preset-note").hidden = true;
  $("zone-count").textContent = ringSections().length;
  drawSeatMap();
  drawDoorPicker();
  updateSummary();
}

$("preset").addEventListener("change", (e) => {
  const sc = state.params.scenarios[e.target.value] ?? {};
  state.unsold = new Set(sc["제외_구역"] ?? []);
  $("audience").value = sc["관객_수"] ?? "";
  $("floor-n").value = sc["플로어_인원"] ?? "";
  const [start, end] = sc.premove_min ?? state.params.premove_min;
  $("pre0").value = start;
  $("pre1").value = end;
  $("preset-note").textContent = sc["입력_근거"] ?? "";
  $("preset-note").hidden = !sc["입력_근거"];
  drawSeatMap();
  updateSummary();
});
$("toggle-seatmap").addEventListener("click", () => {
  const card = $("seatmap-card");
  card.hidden = !card.hidden;
  $("toggle-seatmap").textContent = card.hidden ? "구역 선택 열기 ▾" : "구역 선택 접기 ▴";
});
$("floor-filter").addEventListener("click", (e) => {
  const f = e.target.dataset?.f;
  if (!f) return;
  state.filter = f;
  $("floor-filter").querySelectorAll("button").forEach((b) => b.classList.toggle("on", b.dataset.f === f));
  drawSeatMap();
});
$("sel-all").addEventListener("click", () => { visibleSections().forEach((s) => state.unsold.delete(s.id)); drawSeatMap(); updateSummary(); });
$("sel-none").addEventListener("click", () => { visibleSections().forEach((s) => state.unsold.add(s.id)); drawSeatMap(); updateSummary(); });
const visibleSections = () => [...sections().values()].filter((s) => state.filter === "all" || s.floor === state.filter);

function soldPeople() {
  let t = 0;
  for (const s of sections().values()) if (!state.unsold.has(s.id)) t += s.seats;
  return t;
}

// 원형 좌석 배치도: 안쪽 S01~S22(2층), 바깥 S23~S52(3층), 북쪽(위)부터 시계 방향
function arcPath(cx, cy, r0, r1, a0, a1) {
  const p = (r, a) => [cx + r * Math.sin(a), cy - r * Math.cos(a)];
  const [x0, y0] = p(r1, a0), [x1, y1] = p(r1, a1), [x2, y2] = p(r0, a1), [x3, y3] = p(r0, a0);
  const large = a1 - a0 > Math.PI ? 1 : 0;
  return `M${x0},${y0} A${r1},${r1} 0 ${large} 1 ${x1},${y1} L${x2},${y2} A${r0},${r0} 0 ${large} 0 ${x3},${y3}Z`;
}

function drawSeatMap() {
  const cx = 320, cy = 262;
  const secs = ringSections();
  const ring = (floor) => secs.filter((s) => s.floor === floor).sort((a, b) => a.id.localeCompare(b.id, "ko", { numeric: true }));
  let svg = `<circle cx="${cx}" cy="${cy}" r="98" class="floor-area"/><rect x="${cx - 62}" y="${cy - 70}" width="124" height="24" rx="4" class="stage"/><text x="${cx}" y="${cy - 54}" class="stage-t">STAGE (공연별 배치)</text><text x="${cx}" y="${cy + 6}" class="floor-t">플로어 (1층)</text>`;
  const draw = (list, r0, r1, floor) => {
    const n = list.length, gap = 0.012;
    list.forEach((s, i) => {
      const a0 = (i / n) * 2 * Math.PI + gap, a1 = ((i + 1) / n) * 2 * Math.PI - gap, am = (a0 + a1) / 2, rm = (r0 + r1) / 2;
      const dim = state.filter !== "all" && state.filter !== floor;
      const cls = `sec ${state.unsold.has(s.id) ? "unsold" : "sold"}${dim ? " dim" : ""}`;
      svg += `<g class="${cls}" data-sec="${s.id}" tabindex="0" role="button" aria-pressed="${!state.unsold.has(s.id)}"><path d="${arcPath(cx, cy, r0, r1, a0, a1)}"/><text x="${cx + rm * Math.sin(am)}" y="${cy - rm * Math.cos(am) - 2}">${s.id}</text><text class="n" x="${cx + rm * Math.sin(am)}" y="${cy - rm * Math.cos(am) + 9}">${s.seats}</text></g>`;
    });
  };
  draw(ring("2"), 108, 160, "2");
  draw(ring("3"), 168, 238, "3");
  const extra = [...sections().values()].filter((s) => !/^S\d+$/.test(s.id));
  extra.forEach((s, i) => {
    const label = s.id === "ACC" ? "장애인석 (2층)" : s.id === "BOX" ? "BOX 합계 (3층)" : s.id;
    svg += `<g class="sec chip ${state.unsold.has(s.id) ? "unsold" : "sold"}" data-sec="${s.id}" tabindex="0" role="button"><rect x="470" y="${14 + i * 30}" width="160" height="24" rx="6"/><text x="550" y="${30 + i * 30}">${label} ${s.seats}</text></g>`;
  });
  svg += `<text x="14" y="22" class="note">바깥쪽이 3층, 안쪽이 2층</text>`;
  $("seat-map").innerHTML = svg;
  $("sold-count").textContent = secs.filter((s) => !state.unsold.has(s.id)).length;
}
function toggleSection(e) {
  const g = e.target.closest("[data-sec]");
  if (!g) return;
  const id = g.dataset.sec;
  state.unsold.has(id) ? state.unsold.delete(id) : state.unsold.add(id);
  $("preset").value = "all";
  $("preset-note").hidden = true;
  drawSeatMap();
  updateSummary();
}
$("seat-map").addEventListener("click", toggleSection);
$("seat-map").addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); toggleSection(e); } });

// 2층 평면도(Figma 'PlanImage 2F') 위에 외부 문 칩을 올립니다. 좌표는 그림 픽셀 기준.
const PLAN = {
  src: "img/plan2f.png", w: 1560, h: 1440,
  view: "-280 -110 2120 1550",
  doors: { "E-1": [247, 644], "E-2": [261, 601], "E-3": [277, 558], "E-4": [664, 229], "E-5": [770, 229], "E-6": [870, 229], "E-7": [1260, 557], "E-8": [1275, 601], "E-9": [1290, 644] },
  chips: { "E-3": [-150, 480], "E-2": [-150, 600], "E-1": [-150, 720], "E-4": [590, -30], "E-5": [770, -30], "E-6": [950, -30], "E-7": [1710, 480], "E-8": [1710, 600], "E-9": [1710, 720] },
  gates: [["2-1문 (E-1~3) · 서쪽", -150, 830], ["2-2문 (E-4~6) · 북쪽", 1250, -30], ["2-3문 (E-7~9) · 동쪽", 1710, 830]],
};
// 문 칩 크기: 기본(병목 지도) · large(출입문 선택 카드처럼 작게 보이는 곳)
const CHIP_SIZES = {
  normal: { W: 150, H: 72, font: 38, sub: 26, gap: 1 },
  large: { W: 250, H: 120, font: 64, sub: 40, gap: 1.6 },
};
const PHONE = window.matchMedia?.("(max-width: 640px)");
function chipPos(d, gap) {
  // 게이트 묶음의 가운데 칩을 기준으로 간격만 넓힙니다.
  const [x, y] = PLAN.chips[d];
  if (gap === 1) return [x, y];
  if (["E-4", "E-5", "E-6"].includes(d)) return [770 + (x - 770) * gap, y - 30];
  return [x + (x < 0 ? -60 : 60), 600 + (y - 600) * gap];
}
function planMarkup(chipFor, { sub = false, size = "normal" } = {}) {
  const z = CHIP_SIZES[size];
  const W = z.W, H = sub ? z.H + 32 : z.H;
  let svg = `<image href="${PLAN.src}" x="0" y="0" width="${PLAN.w}" height="${PLAN.h}" preserveAspectRatio="xMidYMid meet" opacity="0.9"/>`;
  if (size === "normal") for (const [label, x, y] of PLAN.gates) svg += `<g class="gpill"><rect x="${x - 170}" y="${y - 26}" width="340" height="52" rx="26"/><text x="${x}" y="${y + 11}">${label}</text></g>`;
  for (const d of doorIds()) {
    const p = PLAN.doors[d];
    if (!PLAN.chips[d] || !p) continue;
    const c = chipPos(d, z.gap);
    const { cls, text, r = 12 } = chipFor(d);
    svg += `<line class="lead" x1="${c[0]}" y1="${c[1]}" x2="${p[0]}" y2="${p[1]}"/><circle class="dpt ${cls}" cx="${p[0]}" cy="${p[1]}" r="${r.toFixed(1)}"/>`;
    svg += `<g class="dchip big ${cls}" data-door="${d}" tabindex="0" role="button"><rect x="${c[0] - W / 2}" y="${c[1] - H / 2}" width="${W}" height="${H}" rx="${H / 4.5}"/><text x="${c[0]}" y="${c[1] + (sub ? -z.font * 0.15 : z.font * 0.36)}" style="font-size:${z.font}px">${d}</text>${sub ? `<text class="s" x="${c[0]}" y="${c[1] + z.sub * 1.3}" style="font-size:${z.sub}px">${text}</text>` : ""}</g>`;
  }
  return svg;
}
const PLAN_VIEW_LARGE = "-460 -150 2480 1590";

function drawDoorPicker() {
  $("door-map").setAttribute("viewBox", PLAN_VIEW_LARGE);
  $("door-map").innerHTML = planMarkup((d) => ({ cls: state.closed.has(d) ? "shut" : "open" }), { size: "large" });
}
function toggleDoor(e) {
  const g = e.target.closest("[data-door]");
  if (!g) return;
  const d = g.dataset.door;
  state.closed.has(d) ? state.closed.delete(d) : state.closed.add(d);
  drawDoorPicker();
  updateSummary();
}
$("door-map").addEventListener("click", toggleDoor);
$("door-map").addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); toggleDoor(e); } });

function delayText(d2, d3) {
  return d2 === d3 ? (d2 ? `모두 ${d2}분 뒤` : "시차 없음") : `2층 ${d2}분 · 3층 ${d3}분`;
}
function updateSummary() {
  const aud = $("audience").value;
  const fl = Number($("floor-n").value) || 0;
  $("s-people").textContent = `${num(aud === "" ? soldPeople() + fl : Number(aud))} 명`;
  $("s-zones").textContent = `${ringSections().filter((s) => !state.unsold.has(s.id)).length}구역`;
  $("s-doors").textContent = state.closed.size ? [...state.closed].join(", ") : "없음";
  $("s-delay").textContent = delayText(Number($("delay2").value), Number($("delay3").value));
  $("pre-range").textContent = `${$("pre0").value}~${$("pre1").value}`;
  drawDepart();
}
function drawDepart() {
  const p0 = Number($("pre0").value) || 0, p1 = Number($("pre1").value) || 0;
  const d2 = Number($("delay2").value) || 0, d3 = Number($("delay3").value) || 0;
  const end = Math.max(p1 + Math.max(d2, d3), 10);
  const span = Math.ceil(end / 10) * 10;
  const pct = (v) => `${(v / span) * 100}%`;
  for (const [id, d] of [["dep2", d2], ["dep3", d3]]) { $(id).style.left = pct(d + p0); $(id).style.width = pct(Math.max(p1 - p0, 0.5)); }
  $("dep-axis").innerHTML = Array.from({ length: span / 10 + 1 }, (_, i) => `<span style="left:${pct(i * 10)}">${i * 10}분</span>`).join("");
}
["audience", "floor-n", "delay2", "delay3", "pre0", "pre1"].forEach((id) => $(id).addEventListener("input", updateSummary));

// ---------------------------------------------------------------- 입력 → 계산 조건
function baseParams() {
  const params = structuredClone(state.params);
  params.specific_flow = { 평지: Number($("flow-flat").value), 문: Number($("flow-flat").value), 계단: Number($("flow-stair").value) };
  params.speed_mps = { 평지: Number($("speed-flat").value), 문: Number($("speed-flat").value), 계단: Number($("speed-stair").value) };
  params.boundary_m = Number($("boundary").value);
  return params;
}

function currentScenario() {
  const d2 = Number($("delay2").value), d3 = Number($("delay3").value);
  const delay = {};
  if (d2) delay["Z2-"] = d2;
  if (d3) delay["Z3-"] = d3;
  const sc = { 설명: "사용자 설정 조건", premove_min: [Number($("pre0").value), Number($("pre1").value)] };
  if (state.closed.size) sc["닫는_문"] = [...state.closed];
  if (Object.keys(delay).length) sc["구역_출발_지연_분"] = delay;
  if (state.unsold.size) sc["제외_구역"] = [...state.unsold];
  if ($("audience").value !== "") sc["관객_수"] = Number($("audience").value);
  if (Number($("floor-n").value) > 0) sc["플로어_인원"] = Number($("floor-n").value);
  if (sc["관객_수"] != null) {
    const cap = soldPeople() + (sc["플로어_인원"] ?? 0);
    if (sc["관객_수"] > cap) throw new Error(`전체 관객 수 ${num(sc["관객_수"])}명이 판매한 좌석과 플로어를 합한 ${num(cap)}명보다 많습니다. 판매 구역이나 플로어 관객 수를 확인하세요.`);
  }
  const preset = state.params.scenarios[$("preset").value];
  // 불러온 공연 배치의 구역별 인원은 관객 수·플로어 인원을 그대로 둘 때만 이어서 씀
  if (preset?.["구역군_인원"] && preset["관객_수"] === sc["관객_수"] && (preset["플로어_인원"] ?? 0) === (sc["플로어_인원"] ?? 0)) {
    sc["구역군_인원"] = preset["구역군_인원"];
  }
  if (preset?.["입력_근거"] && preset["관객_수"] === sc["관객_수"]
      && sc.premove_min.every((v, i) => v === (preset.premove_min ?? state.params.premove_min)[i])) {
    sc["입력_근거"] = preset["입력_근거"];
  }
  if (Number($("door-width").value)) sc["문_폭_m"] = Number($("door-width").value);
  if (Number($("door-flow").value)) sc["문_통과량"] = Number($("door-flow").value);
  return sc;
}

// 시나리오 한 개 계산 + 화면에 쓰는 지표
function run(name, sc, params) {
  const res = simulate(state.net, params, sc);
  const summary = summarize(res, name, sc);
  const maxQ = Math.max(0, ...Object.values(res.maxQueue));
  const maxW = Math.max(0, ...Object.values(res.maxWait));
  return { name, sc, res, summary, maxQ, maxW };
}

function condText(sc) {
  const excl = new Set(sc["제외_구역"] ?? []);
  const sold = ringSections().filter((s) => !excl.has(s.id)).length;
  const closed = sc["닫는_문"]?.length ? `폐쇄 ${sc["닫는_문"].join("·")}` : "폐쇄 없음";
  const dl = sc["구역_출발_지연_분"] ?? {};
  const d2 = dl["Z2-"] ?? dl["Z2"] ?? 0, d3 = dl["Z3-"] ?? dl["Z3"] ?? 0;
  const parts = [`판매 ${sold}구역`, closed, delayText(d2, d3)];
  if (sc["관객_수"]) parts.push(`관객 ${num(sc["관객_수"])}명`);
  if (sc["플로어_인원"]) parts.push(`플로어 ${num(sc["플로어_인원"])}명`);
  const zg = Object.keys(sc["구역_게이트"] ?? {}).length;
  if (zg) parts.push(`출구 배정 ${zg}구역`);
  return parts.join(" · ");
}

const SC_TITLES = { S0: "기본 운영", S1: "서쪽 게이트 폐쇄", S2: "3층 5분 늦게 퇴장", S4: "구역별 출구 배정", S3: "로이킴 공연 배치", 현재: "내 조건" };
const SC_ORDER = Object.keys(SC_TITLES);
const scTitle = (n) => SC_TITLES[n] ?? n;

$("form").addEventListener("input", () => { $("error").textContent = ""; });
$("form").addEventListener("submit", (e) => {
  e.preventDefault();
  $("error").textContent = "";
  try {
    const params = baseParams();
    const runs = {};
    for (const [n, sc] of Object.entries(params.scenarios).filter(([n]) => /^S\d$/.test(n))) runs[n] = run(n, sc, params);
    runs["현재"] = run("현재", currentScenario(), params);
    state.runs = runs;
    state.params_used = params;
    state.last = runs["현재"];
    state.selDoor = null;
    renderCompare();
    fillReportSelects();
    renderReport();
    state.rangePending = params; // 재생이 끊기지 않게, 비교 탭을 열 때 계산
    showTab("result");
    selectScenario(state.nextView ?? "현재");
    state.nextView = null;
  } catch (err) {
    $("error").textContent = err.message;
    console.error(err);
  }
});

// ---------------------------------------------------------------- ② 결과
function kpiCards(r) {
  return [
    ["전원 퇴장 시간", (r.res.finishS / 60).toFixed(1), "분", "전체 관객 퇴장 완료"],
    ["90% 퇴장 시간", (r.res.t90S / 60).toFixed(1), "분", "대부분 관객의 퇴장 완료 시점"],
    ["최대 대기 시간", fmtWait(r.maxW), "", "가장 오래 대기한 구간 기준"],
    ["최대 대기 인원", num(r.maxQ), "명", "병목 구간의 최대 줄"],
  ];
}

// 같은 게이트의 방풍실 3곳은 대기가 같게 나오므로, 외부 문 하나(E-7)가 아니라 게이트 단위로 이름을 붙입니다.
// 받침에 따라 조사 고르기 (예: 기본 운영은 / 로이킴 공연 배치는)
function josa(word, withBatchim, without) {
  const c = String(word).trim().slice(-1).charCodeAt(0);
  return c >= 0xac00 && c <= 0xd7a3 && (c - 0xac00) % 28 ? withBatchim : without;
}
function gatePlace(link) {
  if (!link.endsWith(`→${OUT}`)) return prettyLink(link);
  const d = link.split("→")[0], map = state.outside?.문_게이트 ?? {}, g = map[d];
  if (!g) return `${d} 문`;
  const ds = Object.entries(map).filter(([, x]) => x === g).map(([k]) => k).sort();
  const side = ({ "2-1문": "서쪽", "2-2문": "북쪽", "2-3문": "동쪽" })[g] ?? "";
  return `${side} ${g}(${ds[0]}~${ds[ds.length - 1]})`.trim();
}

function renderResult() {
  const r = state.last;
  const sc = r.sc;
  const excl = new Set(sc["제외_구역"] ?? []);
  $("cond-strip").innerHTML = [
    ["전체 관객", `${num(r.res.total)}명`],
    ["판매 구역", excl.size ? `${ringSections().filter((s) => !excl.has(s.id)).length}구역` : "전체"],
    ["폐쇄 문", sc["닫는_문"]?.join(", ") || "없음"],
    ["퇴장 시차", (() => { const dl = sc["구역_출발_지연_분"] ?? {}; return delayText(dl["Z2-"] ?? dl["Z2"] ?? 0, dl["Z3-"] ?? dl["Z3"] ?? 0); })()],
  ].map(([k, v]) => `<span>${k} <b>${esc(v)}</b></span>`).join("");
  // 결과를 한 문장으로: 몇 명이 몇 분 만에, 어디서 가장 오래 기다리나
  const top = r.summary["병목_상위5"][0];
  const where = top ? gatePlace(top["선"]) : "";
  // 제목은 병목(이 도구가 답하는 질문), 전원 퇴장 시간은 '한꺼번에 나설 때' 조건과 함께 아래 줄에
  const [p0, p1] = sc.premove_min ?? state.params.premove_min;
  const fin = `${num(r.res.total)}명이 ${(r.res.finishS / 60).toFixed(1)}분 만에 모두 나갑니다`;
  const queued = top && r.maxW >= 1;
  $("result-head").textContent = queued
    ? `가장 막히는 곳은 ${where.trim()}, 최대 ${fmtWait(r.maxW)} 기다립니다`
    : "어느 문에서도 줄이 거의 생기지 않습니다";
  $("result-sub").textContent = `관객이 종료 후 ${p0}~${p1}분 사이에 자리에서 일어난다고 볼 때, ${fin}.`;
  $("kpis").innerHTML = kpiCards(r).map(([t, v, u, s]) => `<div class="kpi"><span>${t}</span><p><b>${v}</b> ${u}</p><small>${s}</small></div>`).join("");

  $("bottlenecks").tBodies[0].innerHTML = r.summary["병목_상위5"]
    .map((b, i) => `<tr><td>${i + 1}</td><td><i class="dot ${level(b["최대_대기_초"])}"></i>${esc(prettyLink(b["선"]))}</td><td>${fmtWait(b["최대_대기_초"])}</td><td>${num(b["최대_대기_인원"])}명</td></tr>`)
    .join("") || '<tr><td colspan="4">계산 구간에서 대기가 발생하지 않았습니다.</td></tr>';
  const doors = doorIds();
  if (!state.selDoor) {
    const open = doors.filter((d) => !(sc["닫는_문"] ?? []).includes(d));
    state.selDoor = open.sort((a, b) => (r.res.maxWait[`${b}→${OUT}`] ?? 0) - (r.res.maxWait[`${a}→${OUT}`] ?? 0))[0] ?? doors[0];
  }
  buildPlayback(r);
  drawDoorBars();
  drawDoorDetail();
}

// ---------------------------------------------------------------- 상황 고르기 (재생 화면 위)
const VIEW_LABEL = SC_TITLES;
function selectScenario(name) {
  if (!state.runs?.[name]) name = "현재";
  state.view = name;
  state.last = state.runs[name];
  state.selDoor = null;
  $("sc-tabs").innerHTML = Object.keys(state.runs)
    .sort((x, y) => (SC_ORDER.indexOf(x) + 1 || 99) - (SC_ORDER.indexOf(y) + 1 || 99))
    .map((n) => `<button type="button" role="tab" aria-selected="${n === name}" class="${n === name ? "on" : ""}" data-sc="${n}">${esc(VIEW_LABEL[n] ?? n)}</button>`)
    .join("");
  $("mine").hidden = name !== "현재";
  syncMine();
  renderResult();
  renderOutside();
  renderAdvice();
  if (!REDUCED) startPlayback();
}
$("sc-tabs").addEventListener("click", (e) => {
  const b = e.target.closest("[data-sc]");
  if (b) selectScenario(b.dataset.sc);
});
function syncMine() {
  $("mine-preset").innerHTML = $("preset").innerHTML;
  $("mine-preset").value = $("preset").value;
  $("mine-d2").value = $("delay2").value;
  $("mine-d3").value = $("delay3").value;
}
let rerunTimer = 0;
function rerunMine() {
  clearTimeout(rerunTimer);
  rerunTimer = setTimeout(() => {
    state.nextView = "현재";
    $("form").requestSubmit();
  }, 250);
}
$("mine-preset").addEventListener("change", (e) => {
  $("preset").value = e.target.value;
  $("preset").dispatchEvent(new Event("change"));
  rerunMine();
});
["d2", "d3"].forEach((k) => $(`mine-${k}`).addEventListener("input", (e) => {
  $(`delay${k[1]}`).value = e.target.value;
  updateSummary();
  rerunMine();
}));

// ---------------------------------------------------------------- 운영 제안: 안내 인력·관객 안내
const GATE_NAME = { "2-1문": "서쪽 2-1문", "2-2문": "북쪽 2-2문", "2-3문": "동쪽 2-3문" };
const QUEUE_LINE = 50; // 이 이상 줄이 서는 곳을 안내 인력 우선 대상으로
function queueWindows(res) {
  const w = {};
  for (const t of res.timeline) {
    if (t.대기_인원 < QUEUE_LINE) continue;
    const x = (w[t.선] ??= { from: t.분, to: t.분, max: 0 });
    x.from = Math.min(x.from, t.분);
    x.to = Math.max(x.to, t.분);
    x.max = Math.max(x.max, t.대기_인원);
  }
  return Object.entries(w).sort((a, b) => b[1].max - a[1].max);
}
function gateLoads(r) {
  const g = {};
  const closed = new Set(r.sc["닫는_문"] ?? []);
  for (const [d, gate] of Object.entries(state.outside?.문_게이트 ?? {})) {
    const x = (g[gate] ??= { people: 0, wait: 0, open: 0 });
    x.people += r.res.doorCounts[d] ?? 0;
    if (!closed.has(d)) { x.open++; x.wait = Math.max(x.wait, r.res.maxWait[`${d}→${OUT}`] ?? 0); }
  }
  return g;
}
function operationAdvice(r) {
  // 같은 게이트의 방풍실 문(E-7·E-8·E-9)은 한 줄로 묶어 "문마다 최대 N명"으로 보여 줍니다.
  const staff = [];
  for (const [k, x] of queueWindows(r.res)) {
    const where = gatePlace(k), door = k.endsWith(`→${OUT}`);
    const prev = staff.find((s) => s.key === where);
    const mx = Math.round(Math.max(x.max, r.res.maxQueue?.[k] ?? 0)); // 1분 기록과 5초 기록 중 큰 값(병목 표와 같은 숫자)
    if (prev) { prev.from = Math.min(prev.from, x.from - 1); prev.to = Math.max(prev.to, x.to); prev.max = Math.max(prev.max, mx); continue; }
    if (staff.length < 4) staff.push({ where: door ? `${where} 문 앞` : where, key: where, perDoor: door, from: x.from - 1, to: x.to, max: mx });
  }
  const loads = Object.entries(gateLoads(r)).filter(([, x]) => x.open > 0);
  loads.sort((a, b) => a[1].wait - b[1].wait);
  const calm = loads[0], busy = loads[loads.length - 1];
  const station = state.lastOutside?.rows?.find((x) => x.id.startsWith("올림픽공원역"));
  const lines = [];
  // 한 사람에게 '덜 붐비는 문'을 권하면 모두 그 문으로 몰립니다. 그래서 구역별 배정이 있을 때만 다른 출구를 안내합니다.
  const zg = r.sc["구역_게이트"] ?? {};
  const byGate = {};
  for (const [z, g] of Object.entries(zg)) (byGate[g] ??= []).push(Number(z.split("-")[1].slice(1)));
  if (Object.keys(byGate).length) {
    const parts = Object.entries(byGate).sort().map(([g, ns]) => `${ns.sort((a, b) => a - b).join("·")}구역은 ${GATE_NAME[`${g.slice(2)}문`] ?? g}`);
    lines.push(`공연이 끝나면 좌석 구역별로 나가실 출구를 안내합니다. ${parts.join(", ")}으로 나가 주세요. 나머지 구역은 가장 가까운 출구를 이용해 주세요.`);
  } else if (busy && calm && busy[1].wait - calm[1].wait >= 20) {
    lines.push(`공연이 끝나면 가장 가까운 출구를 이용해 주세요. ${GATE_NAME[busy[0]] ?? busy[0]} 쪽은 끝난 직후 잠시 붐비니, 서두르지 않으셔도 됩니다.`);
  } else {
    lines.push("공연이 끝나면 가장 가까운 출구를 이용해 주세요. 출구마다 혼잡이 비슷합니다.");
  }
  const closed = r.sc["닫는_문"] ?? [];
  if (closed.length) lines.push(`오늘은 ${closed.join(", ")} 출구를 이용할 수 없습니다.`);
  // 모두에게 '조금 머물다 출발'을 권하면 역 혼잡이 그대로 뒤로 밀릴 뿐이라, 같은 노선을 탈 수 있는 다른 역을 함께 알립니다.
  const alt = state.outside?.destinations?.find((d) => d.id.startsWith("한성백제"));
  const altMin = alt ? Math.min(...Object.values(alt.도보_분_게이트 ?? { x: alt.도보_분 })) : null;
  if (station) lines.push(`올림픽공원역은 공연 종료 ${station.peakFrom}~${station.peakFrom + state.lastOutside.binMin}분 뒤가 가장 붐빕니다.${altMin ? ` 9호선은 한성백제역(걸어서 약 ${altMin}분)에서도 탈 수 있습니다.` : ""}`);
  return { staff, notice: lines.join(" ") };
}
function renderAdvice() {
  const a = operationAdvice(state.last);
  $("staff").innerHTML = a.staff.length
    ? a.staff.map((x) => `<li><b>${esc(x.where)}</b><span>종료 후 ${Math.max(0, x.from)}~${x.to}분 · ${x.perDoor ? "문마다 " : ""}최대 ${num(x.max)}명</span></li>`).join("")
    : "<li><b>줄이 50명 넘게 서는 곳이 없습니다.</b><span>출구마다 기본 안내만 두면 됩니다.</span></li>";
  $("notice").textContent = a.notice;
  state.advice = a;
}
$("copy-notice").addEventListener("click", async () => {
  try { await navigator.clipboard.writeText($("notice").textContent); $("copy-notice").textContent = "복사했습니다"; }
  catch { $("copy-notice").textContent = "직접 선택해 복사하세요"; }
  setTimeout(() => ($("copy-notice").textContent = "문구 복사"), 1600);
});

// ---------------------------------------------------------------- 퇴장 재생
// 계산 결과를 시간순으로 다시 보여 줍니다. 문별 누적 인원은 5초 단위, 대기 줄은 1분 단위 기록을 씁니다.
const REDUCED = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
function buildPlayback(r) {
  stopPlayback();
  const res = r.res, n = res.outByStep.length;
  const cum = {};
  for (const [d, arr] of Object.entries(res.doorOutByStep ?? {})) {
    let c = 0;
    cum[d] = Array.from({ length: n }, (_, i) => (c += arr[i] ?? 0));
  }
  const qMin = {}; // 선 → 분별 대기 인원
  for (const t of res.timeline) (qMin[t.선] ??= [])[t.분] = t.대기_인원;
  const cap = {}; // 문 → 초당 통과 인원 (최대 줄 ÷ 최대 대기)
  for (const d of doorIds()) {
    const k = `${d}→${OUT}`;
    if (res.maxWait[k] > 0) cap[d] = res.maxQueue[k] / res.maxWait[k];
  }
  const minuteOf = (step) => Math.max(1, Math.ceil(((step + 1) * res.dt) / 60));
  state.pb = {
    n, step: n, playing: false, raf: 0, cum, cap,
    queueAt: (d, step) => qMin[`${d}→${OUT}`]?.[minuteOf(step)] ?? 0,
    hotAt: (step) => {
      const m = minuteOf(step);
      let best = null;
      for (const [k, arr] of Object.entries(qMin)) if ((arr[m] ?? 0) > (best?.[1] ?? 0.5)) best = [k, arr[m]];
      return best;
    },
  };
  const sl = $("pb-slider");
  sl.max = String(n);
  sl.value = String(n);
  renderFrame();
}
function renderFrame() {
  const pb = state.pb, r = state.last, res = r.res;
  const step = Math.min(pb.step, pb.n - 1), live = pb.step < pb.n;
  const sec = live ? (step + 1) * res.dt : res.finishS;
  $("pb-time").textContent = `${Math.floor(sec / 60)}분 ${String(Math.round(sec % 60)).padStart(2, "0")}초`;
  const out = live ? res.outByStep[step] : res.total;
  $("pb-out").textContent = num(out);
  $("pb-of").textContent = `명이 문을 나섰습니다 (전체 ${num(res.total)}명)`;
  $("pb-fill").style.width = `${res.total ? (out / res.total) * 100 : 0}%`;
  const hot = live ? pb.hotAt(step) : null;
  $("pb-hot").innerHTML = live
    ? hot ? `지금 가장 긴 줄: <b>${esc(prettyLink(hot[0]))}</b> ${num(hot[1])}명` : "지금 줄 선 곳 없음"
    : `가장 오래 기다린 곳: <b>${esc(r.summary["병목_상위5"][0] ? gatePlace(r.summary["병목_상위5"][0]["선"]) : "-")}</b> ${fmtWait(r.maxW)}`;
  $("pb-slider").value = String(pb.step);
  $("pb-play").textContent = pb.playing ? "멈춤" : pb.step >= pb.n ? "처음부터 재생" : "이어서 재생";
  drawPlan();
  drawCurve(res, live ? step : null);
}
function stopPlayback() {
  if (state.pb?.raf) cancelAnimationFrame(state.pb.raf);
  if (state.pb) { state.pb.playing = false; state.pb.raf = 0; }
}
function startPlayback() {
  const pb = state.pb;
  if (pb.step >= pb.n) pb.step = 0;
  pb.playing = true;
  const total = 12000; // 끝까지 약 12초
  const startStep = pb.step, t0 = performance.now();
  const tick = (now) => {
    if (!pb.playing) return;
    pb.step = Math.min(pb.n, startStep + Math.floor(((now - t0) / total) * pb.n));
    renderFrame();
    if (pb.step >= pb.n) { pb.playing = false; renderFrame(); return; }
    pb.raf = requestAnimationFrame(tick);
  };
  pb.raf = requestAnimationFrame(tick);
  renderFrame();
}
$("pb-play").addEventListener("click", () => (state.pb.playing ? (stopPlayback(), renderFrame()) : startPlayback()));
$("pb-slider").addEventListener("input", (e) => {
  stopPlayback();
  state.pb.step = Number(e.target.value);
  renderFrame();
});

// 지금 재생 시점의 문별 상태 (평면도와 3D가 같이 씀)
function doorStates() {
  const r = state.last, closed = new Set(r.sc["닫는_문"] ?? []);
  const pb = state.pb, step = pb && pb.step < pb.n ? pb.step : null;
  const out = {};
  for (const d of doorIds()) {
    const sel = d === state.selDoor ? " sel" : "";
    if (closed.has(d)) { out[d] = { cls: "shut" + sel, text: "폐쇄", q: 0, n: 0 }; continue; }
    if (step === null) {
      out[d] = { cls: level(r.res.maxWait[`${d}→${OUT}`] ?? 0) + sel, text: `${num(r.res.doorCounts[d] ?? 0)}명`, n: r.res.doorCounts[d] ?? 0, q: r.res.maxQueue[`${d}→${OUT}`] ?? 0 };
      continue;
    }
    const q = pb.queueAt(d, step);
    const wait = pb.cap[d] ? q / pb.cap[d] : 0;
    out[d] = { cls: (q > 0.5 ? level(wait) : "idle") + sel, text: `${num(pb.cum[d]?.[step] ?? 0)}명`, n: pb.cum[d]?.[step] ?? 0, q, r: 12 + Math.min(70, Math.sqrt(q) * 3.2) };
  }
  return out;
}
function drawPlan() {
  const states = doorStates();
  const phone = PHONE?.matches;
  $("plan").setAttribute("viewBox", phone ? PLAN_VIEW_LARGE : PLAN.view);
  $("plan").classList.toggle("editable", state.view === "현재");
  $("plan").innerHTML = planMarkup((d) => states[d] ?? { cls: "open" }, { sub: true, size: phone ? "large" : "normal" });
  state.v3?.update(states);
}

// 평면도 ↔ 3D 전환. 3D 모듈과 모델(약 5MB)은 처음 누를 때만 불러옵니다.
document.querySelector(".view-toggle").addEventListener("click", async (e) => {
  const b = e.target.closest("[data-view]");
  if (!b) return;
  const want3d = b.dataset.view === "3d";
  document.querySelectorAll(".view-toggle button").forEach((x) => { x.classList.toggle("on", x === b); x.setAttribute("aria-pressed", String(x === b)); });
  $("view3d").hidden = !want3d;
  $("plan").style.display = want3d ? "none" : "";
  if (!want3d) { state.v3?.stop(); return; }
  if (state.v3) { state.v3.start(); state.v3.update(doorStates()); return; }
  try {
    const { mount } = await import("./view3d.js");
    state.v3 = await mount($("view3d"), PLAN.doors, (f) => ($("v3-status").textContent = `3D 모델을 불러오는 중입니다 ${Math.round(f * 100)}%`));
    $("v3-status").hidden = true;
    state.v3.update(doorStates());
    if (!REDUCED && !state.pb.playing) startPlayback(); // 3D가 뜨면 처음부터 한 번 재생
  } catch (err) {
    console.error(err);
    $("v3-status").innerHTML = `이 기기에서는 3D를 띄울 수 없습니다. 평면도로 보세요.<br><small>${esc(String(err?.message ?? err).slice(0, 120))}</small>`;
  }
});
function pickDoor(e) {
  const g = e.target.closest("[data-door]");
  if (!g) return;
  state.selDoor = g.dataset.door;
  drawPlan();
  drawDoorBars();
  drawDoorDetail();
}
function planAction(e) {
  const g = e.target.closest("[data-door]");
  if (!g) return;
  if (state.view !== "현재") return pickDoor(e);
  const d = g.dataset.door;
  state.closed.has(d) ? state.closed.delete(d) : state.closed.add(d);
  drawDoorPicker();
  updateSummary();
  rerunMine();
}
$("plan").addEventListener("click", planAction);
$("plan").addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); planAction(e); } });

function drawDoorDetail() {
  const r = state.last, d = state.selDoor, k = `${d}→${OUT}`;
  const closed = (r.sc["닫는_문"] ?? []).includes(d);
  $("door-detail-title").textContent = `${d} 문${closed ? " (폐쇄)" : ""}`;
  $("door-detail").innerHTML = [
    ["최대 대기 시간", closed ? "-" : fmtWait(r.res.maxWait[k] ?? 0)],
    ["최대 줄 인원", closed ? "-" : `${num(r.res.maxQueue[k] ?? 0)}명`],
    ["통과 인원", `${num(r.res.doorCounts[d] ?? 0)}명`],
  ].map(([t, v]) => `<div class="cell"><span>${t}</span><b>${v}</b></div>`).join("");
}

function drawDoorBars() {
  const r = state.last, closed = new Set(r.sc["닫는_문"] ?? []);
  const doors = doorIds();
  const max = Math.max(1, ...doors.map((d) => r.res.doorCounts[d] ?? 0));
  $("door-bars").innerHTML = doors
    .map((d) => {
      const n = r.res.doorCounts[d] ?? 0;
      const pct = r.res.total ? (n / r.res.total) * 100 : 0;
      return `<button type="button" class="bar ${d === state.selDoor ? "sel" : ""} ${closed.has(d) ? "shut" : ""}" data-door="${d}"><span class="pct">${pct.toFixed(1)}%</span><span class="col"><i style="height:${(n / max) * 100}%"></i></span><b>${d}</b><small>${closed.has(d) ? "폐쇄" : `${num(n)}명`}</small></button>`;
    })
    .join("");
}
$("door-bars").addEventListener("click", pickDoor);

function drawCurve(res, cursor = null) {
  if (!res.total) {
    $("curve").innerHTML = '<text x="200" y="110" text-anchor="middle">판매 좌석 0석</text>';
    return;
  }
  const W = 400, H = 200, L = 40, B = 26, T = 10, R = 12;
  const pts = res.outByStep;
  const maxT = Math.max(5, Math.ceil((pts.length * res.dt) / 60 / 5) * 5);
  const x = (m) => L + (m / maxT) * (W - L - R);
  const y = (f) => H - B - f * (H - B - T);
  let svg = "";
  for (const f of [0, 0.25, 0.5, 0.75, 1]) svg += `<line x1="${L}" x2="${W - R}" y1="${y(f)}" y2="${y(f)}" class="grid"/><text x="${L - 6}" y="${y(f) + 4}" class="axis" text-anchor="end">${f * 100}%</text>`;
  const step = maxT > 30 ? 10 : 5;
  for (let m = 0; m <= maxT; m += step) svg += `<text x="${x(m)}" y="${H - 8}" class="axis" text-anchor="middle">${m}분</text>`;
  const line = [`${x(0)},${y(0)}`, ...pts.map((v, i) => `${x(((i + 1) * res.dt) / 60).toFixed(1)},${y(v / res.total).toFixed(1)}`)].join(" ");
  svg += `<polyline points="${line}" class="curve"/>`;
  const t90 = res.t90S / 60;
  svg += `<line x1="${x(t90)}" x2="${x(t90)}" y1="${y(0)}" y2="${y(0.9)}" class="mark"/><text x="${x(t90) + 4}" y="${y(0.9) - 4}" class="axis">90% ${t90.toFixed(1)}분</text>`;
  if (cursor !== null && cursor >= 0 && cursor < pts.length && res.total > 0) {
    const cx = x(((cursor + 1) * res.dt) / 60), cy = y(pts[cursor] / res.total);
    svg += `<polyline points="${[`${x(0)},${y(0)}`, ...pts.slice(0, cursor + 1).map((v, i) => `${x(((i + 1) * res.dt) / 60).toFixed(1)},${y(v / res.total).toFixed(1)}`)].join(" ")}" class="curve-live"/>`;
    svg += `<line x1="${cx}" x2="${cx}" y1="${T}" y2="${H - B}" class="cursor"/><circle cx="${cx}" cy="${cy}" r="4.5" class="cursor-dot"/>`;
  }
  $("curve").innerHTML = svg;
}

// ---------------------------------------------------------------- 공연장 밖
function fillDestInputs() {
  const dests = state.outside?.destinations ?? [];
  $("dest-inputs").tBodies[0].innerHTML = dests
    .map((d, i) => `<tr title="${esc(d.도보_근거 ?? "")}"><td>${esc(d.id)}</td><td><input type="number" min="0" step="1" data-i="${i}" data-k="비율" value="${d.비율}" aria-label="${esc(d.id)} 비율(%)"></td>${(state.outside.게이트 ?? []).map((g) => `<td><input type="number" min="0" step="1" data-i="${i}" data-g="${g}" value="${d.도보_분_게이트?.[g] ?? d.도보_분}" aria-label="${esc(d.id)} ${esc(g)}에서 도보(분)"></td>`).join("")}</tr>`)
    .join("");
}
$("dest-inputs").addEventListener("change", (e) => {
  const el = e.target;
  const d = state.outside.destinations[Number(el.dataset.i)];
  if (el.dataset.g) (d.도보_분_게이트 ??= {})[el.dataset.g] = Number(el.value);
  else if (el.dataset.k) d[el.dataset.k] = Number(el.value);
  else return;
  renderOutside();
  renderAdvice();
  renderReport();
});

const DEST_COLORS = ["#1b2433", "#3f7fbf", "#8fbbe3", "#4a6285", "#b8bfca", "#6b7482"];
const DEST_DASH = (id) => (/주차|차량/.test(id) ? "6 4" : "");

function drawOutsideChart(id, bins, curves) {
  const W = 640, H = 260, L = 52, B = 28, T = 10, R = 10;
  const raw = Math.max(1, ...curves.flatMap((r) => r.series));
  const mag = 10 ** Math.floor(Math.log10(raw / 3)), step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((s) => raw / s <= 4), step1 = Math.max(1, step);
  const maxV = Math.ceil(raw / step1) * step1;
  const ticks = Array.from({ length: Math.round(maxV / step1) + 1 }, (_, i) => i * step1);
  const nb = bins.length;
  const x = (i) => L + ((i + 0.5) / nb) * (W - L - R);
  const y = (v) => H - B - (v / maxV) * (H - B - T);
  let svg = "";
  for (const v of ticks) svg += `<line x1="${L}" x2="${W - R}" y1="${y(v)}" y2="${y(v)}" class="grid"/><text x="${L - 6}" y="${y(v) + 4}" class="axis" text-anchor="end">${num(v)}</text>`;
  bins.forEach((m, i) => { if (i % 2 === 0) svg += `<text x="${x(i)}" y="${H - 8}" class="axis" text-anchor="middle">${m}분</text>`; });
  curves.forEach((r, k) => {
    const pts = r.series.map((v, i) => `${x(i).toFixed(1)},${y(v).toFixed(1)}`).join(" ");
    svg += `<polyline points="${pts}" fill="none" stroke="${DEST_COLORS[k % DEST_COLORS.length]}" stroke-width="${k === 0 ? 3 : 2}" stroke-dasharray="${DEST_DASH(r.id ?? "")}" stroke-linejoin="round"/>`;
  });
  $(id).innerHTML = svg;
}

const timeBand = (r) => r.first == null ? "—" : `${r.first}~${r.last}분`;
const peakBand = (r, width) => r.first == null ? "—" : `${r.peakFrom}~${r.peakFrom + width}분`;

function renderOutside() {
  if (!state.last || !state.outside) return;
  const flow = outsideFlow(state.last.res, state.outside.destinations, state.outside.binMin ?? 5, state.outside.문_게이트);
  state.lastOutside = flow;
  drawOutsideChart("outside-chart", flow.bins, flow.rows.map((r) => ({ ...r.arrival, id: r.id })));
  $("outside-caption").textContent = `${flow.binMin}분 동안 도착하는 인원, 가로축은 공연이 끝난 뒤 지난 시간`;
  $("outside-legend").innerHTML = flow.rows.map((r, k) => `<span><i class="ln${DEST_DASH(r.id) ? " dash" : ""}" style="${DEST_DASH(r.id) ? `border-top:2px dashed ${DEST_COLORS[k % DEST_COLORS.length]}` : `background:${DEST_COLORS[k % DEST_COLORS.length]}`}"></i>${esc(r.id)}</span>`).join("");
  $("outside-table").tBodies[0].innerHTML = flow.rows
    .map((r) => {
      const a = r.arrival;
      return `<tr><td>${esc(r.id)}</td><td>${num(a.total)}명</td><td>${timeBand(a)}</td><td>${peakBand(a, flow.binMin)}</td><td>${num(a.peak)}명</td></tr>`;
    })
    .join("");
  const parking = flow.rows.filter((r) => r.vehicles);
  drawOutsideChart("parking-chart", flow.bins, parking.map((r) => r.vehicles));
  $("parking-summary").textContent = parking.map((r) => `${r.id} · 출차 약 ${num(r.vehicles.total)}대 · 출차 시간대 ${timeBand(r.vehicles)} · 최대 ${peakBand(r.vehicles, flow.binMin)} (${num(r.vehicles.peak)}대) · 최대 대기 ${num(r.maxQueueCars)}대`).join(" / ");
}

// ---------------------------------------------------------------- ③ 비교
function renderCompare() {
  const runs = state.runs, base = runs.S0;
  if (!runs[state.ab.A]) state.ab.A = "S0";
  if (!runs[state.ab.B]) state.ab.B = "현재";
  $("compare").tBodies[0].innerHTML = Object.values(runs)
    .map((r) => {
      const d = r.res.finishS - base.res.finishS;
      const change = r.name === "S0" ? "기준값" : `${d >= 0 ? "+" : "−"}${Math.abs(d / 60).toFixed(1)}분`;
      const pick = ["A", "B"].map((k) => `<button type="button" class="ab ${state.ab[k] === r.name ? "on" : ""}" data-ab="${k}" data-sc="${r.name}" aria-pressed="${state.ab[k] === r.name}">${k}</button>`).join("");
      const tag = r.name === "S0" ? ' <span class="tag">기준</span>' : "";
      return `<tr class="${state.ab.A === r.name || state.ab.B === r.name ? "picked" : ""}"><td class="ab-cell">${pick}</td><td><b>${scTitle(r.name)}</b>${tag}<br><small>${esc(r.sc["설명"] ?? "")}</small></td><td>${esc(condText(r.sc))}</td><td>${fmtMin(r.res.finishS)}</td><td>${fmtMin(r.res.t90S)}</td><td><i class="dot ${level(r.maxW)}"></i>${fmtWait(r.maxW)}</td><td>${num(r.maxQ)}명</td><td class="${d > 0 && r.name !== "S0" ? "worse" : ""}">${change}</td></tr>`;
    })
    .join("");
  renderAB();
}
$("compare").addEventListener("click", (e) => {
  const b = e.target.closest("[data-ab]");
  if (!b) return;
  state.ab[b.dataset.ab] = b.dataset.sc;
  renderCompare();
});

function miniPlan(r) {
  const closed = new Set(r.sc["닫는_문"] ?? []);
  return `<svg viewBox="${PLAN_VIEW_LARGE}" class="mini-plan" role="group" aria-label="${esc(scTitle(r.name))} 문별 혼잡">` +
    planMarkup((d) => ({ cls: closed.has(d) ? "shut" : level(r.res.maxWait[`${d}→${OUT}`] ?? 0) }), { size: "large" }) + "</svg>";
}

function renderAB() {
  const A = state.runs[state.ab.A], B = state.runs[state.ab.B];
  const panel = (k, r) => `<h3><i class="letter">${k}</i>${scTitle(r.name)}</h3>${miniPlan(r)}<div class="grid2 mini"><div class="cell"><span>전원 퇴장</span><b>${fmtMin(r.res.finishS)}</b></div><div class="cell"><span>최대 대기</span><b>${fmtWait(r.maxW)}</b></div></div>`;
  $("ab-a").innerHTML = panel("A", A);
  $("ab-b").innerHTML = panel("B", B);
  const rows = [
    ["전원 퇴장 시간", A.res.finishS / 60, B.res.finishS / 60, "분", 1],
    ["90% 퇴장 시간", A.res.t90S / 60, B.res.t90S / 60, "분", 1],
    ["최대 대기 시간", A.maxW, B.maxW, "초", 0],
    ["최대 대기 인원", A.maxQ, B.maxQ, "명", 0],
  ];
  $("ab-diff").innerHTML = `<h3>핵심 지표 차이</h3>` + rows
    .map(([t, a, b, u, dp]) => {
      const f = (v) => (dp ? v.toFixed(dp) : num(v));
      const d = b - a;
      return `<div class="diff-row"><span>${t}</span><p><b class="a">A ${f(a)}</b> vs <b class="b">B ${f(b)}</b></p><em class="${d > 0 ? "worse" : d < 0 ? "better" : ""}">차이 ${d > 0 ? "+" : d < 0 ? "−" : "±"}${f(Math.abs(d))}${u}</em></div>`;
    })
    .join("") + `<p class="hint">차이 = B − A</p>`;
}

// 결과 범위: 시나리오 × 문 폭 × 문 통과 속도. 계산이 많아 나눠서 돌립니다.
let rangeToken = 0;
function renderRange(params) {
  const token = ++rangeToken;
  const cols = WIDTHS.flatMap((w) => FLOWS.map((f) => [w, f]));
  $("range").tHead.innerHTML = `<tr><th rowspan="2">상황</th>${WIDTHS.map((w) => `<th colspan="${FLOWS.length}" class="grp">문 폭 ${w}m</th>`).join("")}<th rowspan="2">범위</th></tr><tr>${cols.map(([, f]) => `<th class="sub-h">${f}명</th>`).join("")}</tr>`;
  const names = Object.keys(state.runs);
  const results = {};
  $("range").tBodies[0].innerHTML = names.map((n) => `<tr data-n="${n}"><td>${scTitle(n)}</td>${cols.map(() => "<td>…</td>").join("")}<td>…</td></tr>`).join("");
  $("range-note").textContent = "계산 중…";
  let i = 0;
  const step = () => {
    if (token !== rangeToken) return;
    if (i >= names.length) {
      const all = Object.values(results).flat();
      $("range-note").textContent = `모든 경우를 합치면 ${Math.min(...all).toFixed(1)}분에서 ${Math.max(...all).toFixed(1)}분 사이입니다. 숫자는 흔들려도 가장 먼저 막히는 쪽은 모든 경우에서 동쪽, 다음은 서쪽입니다(북쪽은 줄 없음).`;
      state.range = { cols, results };
      renderReport();
      renderFollow(params);
      return;
    }
    const n = names[i++];
    const sc = state.runs[n].sc;
    const vals = cols.map(([w, f]) => simulate(state.net, params, { ...sc, 문_폭_m: w, 문_통과량: f }).finishS / 60);
    results[n] = vals;
    const tr = $("range").tBodies[0].querySelector(`tr[data-n="${n}"]`);
    tr.innerHTML = `<td>${scTitle(n)}</td>${vals.map((v, k) => `<td class="${k === 0 ? "base" : ""}">${v.toFixed(1)}</td>`).join("")}<td><b>${Math.min(...vals).toFixed(1)}~${Math.max(...vals).toFixed(1)}분</b></td>`;
    setTimeout(step, 0);
  };
  setTimeout(step, 0);
}

// 구역별 출구 배정을 따르는 비율별 결과: 0%(배정 없음)~100%
function renderFollow(params) {
  const s4 = state.runs?.S4?.sc;
  if (!s4) { $("follow").hidden = true; return; }
  const rows = [0, 0.3, 0.5, 0.7, 1].map((f) => {
    const res = simulate(state.net, params, { ...s4, 배정_따름_비율: f });
    return { f, q: Math.max(0, ...Object.values(res.maxQueue)), w: Math.max(0, ...Object.values(res.maxWait)), fin: res.finishS / 60 };
  });
  const top = Math.max(...rows.map((r) => r.q)) || 1;
  $("follow-rows").innerHTML = rows.map((r) => `
    <div class="frow"><span class="fl">${r.f ? `${Math.round(r.f * 100)}%가 따를 때` : "배정 없음"}</span>
      <span class="ftrack"><i class="${level(r.w)}" style="width:${((r.q / top) * 100).toFixed(1)}%"></i></span>
      <span class="fv">가장 긴 줄 <b>${num(r.q)}명</b> · 대기 ${fmtWait(r.w)} · 전원 ${r.fin.toFixed(1)}분</span></div>`).join("");
  const half = rows.find((r) => r.f === 0.5);
  $("follow-note").textContent = `절반만 따라도 가장 긴 줄이 ${num(rows[0].q)}명에서 ${num(half.q)}명으로 줄어듭니다. 배정한 구역 앞 안내 인력과 전광판 안내로 따르는 비율을 높이는 것이 핵심입니다.`;
  $("follow").hidden = false;
}

// ---------------------------------------------------------------- ④ 보고서
function fillReportSelects() {
  const opts = Object.keys(state.runs).map((n) => `<option value="${n}">${scTitle(n)}</option>`).join("");
  const keep = [$("rep-base").value, $("rep-cmp").value];
  $("rep-base").innerHTML = opts;
  $("rep-cmp").innerHTML = opts;
  $("rep-base").value = state.runs[keep[0]] ? keep[0] : "S0";
  $("rep-cmp").value = state.runs[keep[1]] ? keep[1] : "현재";
}
["rep-base", "rep-cmp"].forEach((id) => $(id).addEventListener("change", renderReport));

function renderReport() {
  if (!state.runs) return;
  const base = state.runs[$("rep-base").value] ?? state.runs.S0;
  const cmp = state.runs[$("rep-cmp").value] ?? state.last;
  const today = new Date().toLocaleDateString("sv-SE"); // 사용자 지역 날짜(YYYY-MM-DD)
  const label = (r) => scTitle(r.name);
  const top = cmp.summary["병목_상위5"];
  const kpi = kpiCards(cmp).map(([t, v, u]) => `<div class="cell"><span>${t}</span><b>${v}</b> ${u}</div>`).join("");
  const metric = (t, a, b, f, u) => {
    const d = b - a;
    return `<tr><td>${t}</td><td>${f(a)}</td><td>${f(b)}</td><td>${d > 0 ? "+" : d < 0 ? "−" : "±"}${f(Math.abs(d))}${u}</td></tr>`;
  };
  const m1 = (v) => (v / 60).toFixed(1);
  const cmpTable = `<table class="tbl"><thead><tr><th>지표</th><th>${esc(label(base))}</th><th>${esc(label(cmp))}</th><th>변화</th></tr></thead><tbody>
    ${metric("전원 퇴장(분)", base.res.finishS, cmp.res.finishS, m1, "분")}
    ${metric("90% 퇴장(분)", base.res.t90S, cmp.res.t90S, m1, "분")}
    ${metric("최대 대기(초)", base.maxW, cmp.maxW, (v) => num(v), "초")}
    ${metric("대기 인원(명)", base.maxQ, cmp.maxQ, (v) => num(v), "명")}</tbody></table>`;
  const d = (cmp.res.finishS - base.res.finishS) / 60;
  const rg = state.range?.results?.[cmp.name];
  const out = state.lastOutside && cmp === state.last ? state.lastOutside.rows.map((r) => {
    const arrival = `${r.id} 도착 ${num(r.arrival.total)}명(최대 ${peakBand(r.arrival, state.lastOutside.binMin)})`;
    return r.vehicles ? `${arrival}, 차량 출차 약 ${num(r.vehicles.total)}대(최대 ${peakBand(r.vehicles, state.lastOutside.binMin)})` : arrival;
  }).join(" · ") : "현재 입력 기준으로만 계산";
  const p = state.params_used;
  const pre = cmp.sc.premove_min ?? p.premove_min;
  $("report").innerHTML = `
    <h1>KSPO DOME 퇴장 안전 시뮬레이션 보고서</h1>
    <p class="meta">분석일 ${today} · 비교 대상 ${esc(label(base))} vs ${esc(label(cmp))} · 관객 수 좌석 배치 기준 ${num(cmp.res.total)}명</p>
    <div class="cond">분석 조건 <span>${esc(condText(cmp.sc))}</span></div>
    <div class="kpis4">${kpi}</div>
    <div class="two">
      <div><h2 class="a4h">병목 지도 (${esc(label(cmp))})</h2>${miniPlan(cmp)}<p class="legend"><span><i class="sw ok"></i>원활</span> <span><i class="sw mid"></i>주의</span> <span><i class="sw bad"></i>혼잡</span> <span><i class="sw shut"></i>폐쇄</span></p></div>
      <div><h2 class="a4h">시나리오 비교 (${esc(label(base))} 기준)</h2>${cmpTable}</div>
    </div>
    <h2 class="a4h">주요 분석 결과</h2>
    <table class="tbl kv"><tbody>
      <tr><th>핵심 병목 위치</th><td>${top[0] ? `${esc(gatePlace(top[0]["선"]))} — 최대 ${fmtWait(top[0]["최대_대기_초"])} 대기, ${top[0]["선"].endsWith(`→${OUT}`) ? "문마다 " : ""}줄 ${num(top[0]["최대_대기_인원"])}명 → 안내 인력 우선 배치 검토` : "-"}</td></tr>
      <tr><th>비교 결과</th><td>${esc(label(cmp))}${josa(label(cmp), "은", "는")} ${esc(label(base))}${Math.abs(d) < 0.05 ? `${josa(label(base), "과", "와")} 전원 퇴장 시간이 같습니다` : `보다 전원 퇴장이 ${Math.abs(d).toFixed(1)}분 ${d > 0 ? "늦습니다" : "빠릅니다"}`}.</td></tr>
      <tr><th>안내 인력 우선</th><td>${(() => { const a = operationAdvice(cmp); return a.staff.length ? a.staff.map((x) => `${esc(x.where)}(종료 후 ${Math.max(0, x.from)}~${x.to}분, ${x.perDoor ? "문마다 " : ""}최대 ${num(x.max)}명)`).join(", ") : "줄 50명 이상인 곳 없음"; })()}</td></tr>
      <tr><th>관객 안내 문구</th><td>${esc(operationAdvice(cmp).notice)}</td></tr>
      <tr><th>병목 상위</th><td>${[...new Map(top.map((b) => [gatePlace(b["선"]), b])).entries()].map(([w, b]) => `${esc(w)} ${fmtWait(b["최대_대기_초"])}`).join(", ") || "대기 없음"}</td></tr>
      <tr><th>결과 범위</th><td>${rg ? `문 폭 1.8~2.35m, 통과 속도 0.92~1.3을 바꾸면 전원 퇴장 ${Math.min(...rg).toFixed(1)}~${Math.max(...rg).toFixed(1)}분` : "계산 중"}</td></tr>
      <tr><th>공연장 밖</th><td>${esc(out)}</td></tr>
      <tr><th>계산 기준값</th><td>출발 퍼짐 ${pre[0]}~${pre[1]}분 · 통과 속도 문 ${cmp.sc["문_통과량"] ?? p.specific_flow["문"]}, 계단 ${p.specific_flow["계단"]}명/초/m · 문 폭 ${cmp.sc["문_폭_m"] ?? 2.35}m(추정값, 기관 회신 11/23)</td></tr>
    </tbody></table>
    <p class="fine">${cmp.sc["입력_근거"] ? esc(cmp.sc["입력_근거"]) + " " : ""}문헌 기준값과 가정값으로 계산한 계획용 추정이며, 문별 실측으로 검증된 값이 아닙니다. 재해대처계획의 인명피해 방지조치(밀집 관리·안내 인력) 검토 자료로 활용할 수 있으며, 화재 등 비상 대피 계산은 포함하지 않습니다.</p>
    <p class="page-foot"><span>KSPO DOME 공연 퇴장 안전 시뮬레이터</span><span>1 / 1</span></p>`;
}
$("print").addEventListener("click", () => window.print());
// A4 미리보기를 화면 폭에 맞게 통째로 줄입니다(글자 배치는 인쇄물과 같게 유지)
function fitA4() {
  const a4 = $("report"), wrap = a4.parentElement;
  a4.style.zoom = "";
  const avail = wrap.clientWidth - parseFloat(getComputedStyle(wrap).paddingLeft) - parseFloat(getComputedStyle(wrap).paddingRight);
  const k = Math.min(1, avail / a4.offsetWidth);
  if (k < 1) a4.style.zoom = k.toFixed(3);
}
new ResizeObserver(fitA4).observe(document.querySelector(".a4-wrap"));

// ---------------------------------------------------------------- 실제 공연과 맞춰 보기
async function renderTruth() {
  const v = await loadText("data/validation.json").then(JSON.parse).catch(() => null);
  if (!v?.공연?.length) { $("truth").hidden = true; $("band-truth").hidden = true; return; }
  // 공연(가수)별로 묶습니다. 라벨 "1121_로이킴" → 날짜 11/21, 이름 로이킴
  const groups = {};
  for (const s of v.공연) {
    const [d, name] = s.공연.split("_");
    (groups[name] ??= []).push({ ...s, 날짜: `${Number(d.slice(0, 2))}/${Number(d.slice(2))}` });
  }
  const names = Object.keys(groups);
  const first = names[0];
  const tabs = $("truth-tabs");
  tabs.hidden = names.length < 2;
  tabs.innerHTML = names.map((n) => `<button type="button" data-g="${esc(n)}">${esc(n)} (${groups[n].map((s) => s.날짜).join("·")})</button>`).join("");
  const pre = (r) => `${r[0]}~${r[1]}분`;
  const draw = (name) => {
    tabs.querySelectorAll("button").forEach((b) => b.classList.toggle("on", b.dataset.g === name));
    const list = groups[name], a = list[0];
    const W = 560, H = 280, L = 40, R = 14, T = 12, B = 28, maxT = 60;
    const x = (m) => L + (Math.min(m, maxT) / maxT) * (W - L - R);
    const y = (f) => H - B - f * (H - B - T);
    const path = (pts) => pts.filter(([m]) => m <= maxT).map(([m, f]) => `${x(m).toFixed(1)},${y(f).toFixed(1)}`).join(" ");
    let svg = "";
    for (const f of [0, 0.5, 0.9, 1]) svg += `<line x1="${L}" x2="${W - R}" y1="${y(f)}" y2="${y(f)}" class="grid"/><text x="${L - 6}" y="${y(f) + 4}" class="axis" text-anchor="end">${Math.round(f * 100)}%</text>`;
    for (let m = 0; m <= maxT; m += 10) svg += `<text x="${x(m)}" y="${H - 8}" class="axis" text-anchor="middle">${m}분</text>`;
    // 같은 공연의 회차는 배치·관객 수가 같아 계산 곡선이 같습니다
    svg += `<polyline points="${path(a.기본.곡선)}" class="t-base"/>`;
    svg += `<polyline points="${path(a.보정.곡선)}" class="t-fit"/>`;
    for (const s of list) {
      svg += `<polyline points="${path(s.실측_곡선)}" class="t-obs"/>`;
      svg += s.실측_곡선.filter(([m]) => m <= maxT).map(([m, f]) => `<circle cx="${x(m).toFixed(1)}" cy="${y(f).toFixed(1)}" r="2.6" class="t-dot"/>`).join("");
    }
    // 범례 대신 선 옆에 바로 이름을 붙입니다
    svg += `<text x="${x(19.5)}" y="${y(0.93)}" class="t-lab-base">계산 · 모두 ${pre(v.기본_출발_분)} 안에 일어남</text>`;
    svg += `<text x="${x(33)}" y="${y(0.4)}" class="t-lab-fit">계산 · ${pre(v.보정_출발_분)}에 나눠 일어남</text>`;
    svg += `<text x="${x(46)}" y="${y(0.8)}" class="t-lab-obs">● 실측 ${list.map((s) => s.날짜).join("·")}</text>`;
    $("truth-chart").innerHTML = svg;
    const obs50 = list.map((s) => s.실측["50%_빠진_분"]).join("·");
    const obs90 = list.map((s) => s.실측["90%_빠진_분"]).join("·");
    const avg90 = list.reduce((t, s) => t + s.실측["90%_빠진_분"], 0) / list.length;
    const gap = list.map((s) => Math.abs(s.보정["90%_빠진_분"] - s.실측["90%_빠진_분"]).toFixed(1)).join("·");
    const reused = name !== first; // 보정값은 첫 공연(로이킴)에서 정했고, 다른 공연에는 그대로 씁니다
    $("truth-sub").textContent = `${name} 공연(${list.map((s) => s.날짜).join("·")})이 끝난 뒤 올림픽공원 인구가 줄어든 모습을 5분마다 직접 모아, 계산과 겹쳐 봤습니다.`;
    $("truth-notes").innerHTML = `
      <div><dt>실제로는</dt><dd>공연이 끝나고 절반이 빠지는 데 ${obs50}분, 90%가 빠지는 데 ${obs90}분 걸렸습니다.</dd></div>
      <div><dt>기본 계산은 더 빠릅니다</dt><dd>관객이 모두 ${pre(v.기본_출발_분)} 안에 자리에서 일어난다고 두면 90%가 ${a.기본["90%_빠진_분"]}분에 빠집니다. 실제보다 ${Math.round(avg90 - a.기본["90%_빠진_분"])}분쯤 빠릅니다.</dd></div>
      <div><dt>${reused ? `${esc(first)}에서 정한 값을 그대로 쓰면` : "일어나는 시간을 넓히면 맞습니다"}</dt><dd>${reused ? `${esc(first)} 공연으로 정한 ${pre(v.보정_출발_분)}을 고치지 않고 넣으면` : `자리에서 일어나 공원을 떠나기까지를 ${pre(v.보정_출발_분)}으로 넓히면`} 90% ${a.보정["90%_빠진_분"]}분으로, 실측과 ${gap}분 차이입니다. 이때는 문 앞에 줄이 생기지 않습니다.</dd></div>
      <div><dt>그래서 계획은 기본값으로 세웁니다</dt><dd>병목·안내 인력은 관객이 한꺼번에 몰리는 기본 조건으로 계산해 여유를 둡니다. 실제 공연은 그보다 천천히 퍼져 나갑니다.</dd></div>`;
    return { obs90, avg90 };
  };
  tabs.onclick = (e) => { const b = e.target.closest("[data-g]"); if (b) draw(b.dataset.g); };
  const all90 = names.map((n) => `${n} ${groups[n].map((s) => s.실측["90%_빠진_분"]).join("·")}분`).join(", ");
  $("truth-link").innerHTML = `실제 공연에서는 90%가 빠지는 데 ${esc(all90)} 걸렸습니다. 관객이 한꺼번에 일어나지 않고 공원에 머물다 가기 때문으로 보입니다. <a href="#truth">계산과 실측 비교 보기</a>`;
  $("truth-link").hidden = false;
  draw(names[names.length - 1]);
  $("truth-fine").textContent = `${v.주의} 실측 50%·90% 시각은 공원 인구가 가장 많이 줄어든 양을 100%로 본 값입니다.`;
}

// ---------------------------------------------------------------- 시작
(async () => {
  try {
    state.datasets = JSON.parse(await loadText("data/index.json"));
    $("dataset").innerHTML = state.datasets.map((d) => `<option value="${d.id}">${esc(d.name)}</option>`).join("");
    $("dataset").addEventListener("change", (e) => loadDataset(e.target.value));
    await loadDataset(state.datasets[0].id);
    state.nextView = "S0";
    $("form").requestSubmit();
    renderTruth();
    // 넓은 화면에서는 첫 화면을 3D로 엽니다(모델 4.9MB). 휴대폰·움직임 줄이기 설정·WebGL 없음이면 평면도 그대로
    const gl = (() => { try { return !!document.createElement("canvas").getContext("webgl2"); } catch { return false; } })();
    if (gl && !REDUCED && window.matchMedia("(min-width: 900px)").matches) document.querySelector('.view-toggle [data-view="3d"]').click();
  } catch (err) {
    $("error").textContent = err.message;
    console.error(err);
  }
})();
