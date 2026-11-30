// 화면: 입력 → 계산(egress.js) → 병목 결과·공연장 밖(outside.js) → 시나리오 비교 → 보고서.
// 화면 구성은 팀 와이어프레임(Figma, 2026-11-22)을 따릅니다.
import {releaseFrame} from "./release-replay.js?v=release-replay-2";
import { comparePlans, readShow } from "./venue-plan.js";
import { parseCSV, readSeats, readLinks, mergeParams, simulate, summarize, OUT } from "./egress.js?v=release-replay-2";
import { stationProfile, destinationsFor, routeScenario, gateOrder, splitParking, PARKING_CASES, STATION, WEIGHTS } from "./station-modes.js";
import { outsideFlow, peakBand } from "./outside.js";
import { fiveMinuteExits, PROFILE_NAMES, renderExitChart, setExitCursor, showObservation } from "./departure-view.js?v=release-replay-2";
import { FLOW_SCALE, PX_PER_M, LEVEL, MIN_RATE, flowPaths, drawFlowOn, sourceRates, jamSpots, drawJamsOn, blockOutline, blockCuts, outlineCenter, floorLayout, heartPath, passagePaths, sectionSpan } from "./flow.js";
import { makeSpace, makeCrowd, drawCrowdOn, SPEED, MAX_STEP_S } from "./space.js";

const $ = (id) => document.getElementById(id);
const state = {
  net: null, params: null, seatsRows: null, datasets: [], layout: null, outside: null,
  unsold: new Set(), closed: new Set(), last: null, runs: null, ab: { A: "S1", B: "S2" },
  selDoor: null, filter: "all", modeOverrides: new Map(), sessionByArtist: {},
  floor: null, // 공연별 플로어 블록 {F1: {좌석, 출구}} (프리셋에서 옴)
  floorExits: null, // 플로어 관객이 쓸 수 있는 계단실(프리셋의 플로어_출구). 없으면 전부
  thrust: null, // 플로어 한가운데 돌출 무대 모양(프리셋의 플로어_무대, 예: "하트"). 없으면 그리지 않음
  fixed: null, // 공연별 구역 인원 {S01: 168} (프리셋에서 옴)
  nodes: {}, // 출입구·계단의 도면 위치 {P2-C01: {deg: 0, r: 393}} (id_map.csv, 흐름 그림용. r은 도면 픽셀)
  flowFields: new Map(), // 선 구성별 흐름 그림의 길 목록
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
  // 층 사이 계단실(플로어 둘레)과 1층 문 쪽 길
  const gate = (id) => `${id.slice(2)}문`;
  if (/^FX-/.test(b)) return corr.test(a) ? "2층 복도에서 1층으로 내려가는 계단실" : "플로어에서 둘레 계단실로 가는 통로";
  if (/^FX-/.test(a)) return /^G-1-/.test(b) ? `계단실에서 1층 ${gate(b)}으로 가는 통로` : /^G-2-/.test(b) ? `플로어에서 2층 ${gate(b)}으로 올라가는 계단실` : "플로어에서 2층 복도로 올라가는 계단실";
  if (/^G-/.test(a) && /^E-/.test(b)) return `${gate(a)} 게이트 홀에서 ${b} 문으로`;
  return `${a} → ${b}`;
};

function showTab(name) {
  if (name !== "compare") pauseReleasePlayback();
  if (name !== "result" && state.pb?.playing) { stopPlayback(); renderFrame(); }
  if ((name === "compare" || name === "report") && state.rangePending) {
    const p = state.rangePending;
    state.rangePending = null;
    renderRange(p);
  }
  document.querySelectorAll(".steps button").forEach((button) => {
    const active = button.dataset.tab === name;
    button.classList.toggle("active", active);
    if (active) button.setAttribute("aria-current", "page");
    else button.removeAttribute("aria-current");
  });
  document.querySelectorAll(".tab").forEach((s) => s.classList.toggle("active", s.id === `tab-${name}`));
  window.scrollTo({ top: 0 });
  if (name === "result" && state.pb) drawPlan(); // 흐름 입자를 다시 움직인다
  if (name === "report" && state.runs) { fillReportSelects(); renderReport(); } // 지금 보고 있던 시나리오를 비교 대상으로
}
document.querySelectorAll(".steps button").forEach((b) => b.addEventListener("click", () => showTab(b.dataset.tab)));
$("truth-link").addEventListener("click", (e) => {
  if (!e.target.closest("a")) return;
  e.preventDefault();
  revealSection("band-truth");
});
document.querySelectorAll("[data-go]").forEach((b) => b.addEventListener("click", () => showTab(b.dataset.go)));

// ---------------------------------------------------------------- 데이터
async function loadText(path) {
  const r = await fetch(path, { cache: "no-cache" }); // 자료를 고친 뒤 예전 값이 남지 않게 매번 확인
  if (!r.ok) throw new Error(`${path}를 불러오지 못했습니다 (${r.status})`);
  return r.text();
}

async function loadDataset(id) {
  releaseWorker?.terminate();
  releaseWorker = releaseContext = null;
  clearReleaseResult();
  const base = `data/${id}/`;
  const [seats, links, params] = await Promise.all(["seats.csv", "links.csv", "params.json"].map((f) => loadText(base + f)));
  state.seatsRows = parseCSV(seats);
  state.net = { zones: readSeats(state.seatsRows), links: readLinks(parseCSV(links)) };
  state.params = mergeParams(JSON.parse(params));
  state.layout = await loadText(base + "layout.json").then(JSON.parse).catch(() => null);
  state.planMask ??= await loadText("data/plan_mask.json").then(JSON.parse).catch(() => null); // 평면도 그림에서 읽은 객석·통로 격자
  state.outside ??= await loadText("data/outside.json").then(JSON.parse).catch(() => null);
  state.modeBundle ??= await loadText("data/station_modes.json").then(JSON.parse);
  state.realDoors = id === "real";
  $("rail-inputs").hidden = $("rail-group-field").hidden = !state.realDoors;
  $("rail-date").disabled = !state.realDoors;
  $("rail-date").value ||= new Intl.DateTimeFormat("sv-SE", {timeZone: "Asia/Seoul"}).format(new Date());
  state.last = null;
  state.runs = null;
  state.nodes = await loadText(base + "id_map.csv")
    .then((t) => Object.fromEntries(parseCSV(t).filter((r) => r["모델ID"] !== "-" && r["반지름_m"])
      .map((r) => [r["모델ID"], { deg: Number(r["각도_도"]), r: Number(r["반지름_m"]) * PX_PER_M }])))
    .catch(() => ({}));
  state.flowFields.clear();
  if (!state.paintFlow) prepareFlowMap();
  const info = state.datasets.find((d) => d.id === id);
  $("dataset-note").textContent = info?.note ?? "";
  $("data-badge").textContent = info?.badge ?? (info?.temporary ? "임시 데이터" : "실제 데이터");
  $("data-badge").classList.toggle("warn", !!info?.temporary);
  state.unsold = new Set();
  state.closed = new Set(Object.keys(PLAN.levels)); // 1층 문은 쓰는지 확인 전이라 닫아 둔 채로 시작
  state.floor = null;
  state.thrust = null;
  state.floorExits = null;
  state.fixed = null;
  state.importedVenue = false;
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
// 고른 공연 배치에서 그 구역에 앉는 좌석 수 (없으면 기관 좌석배치도 값)
const seatsOf = (s) => state.fixed?.[s.id] ?? s.seats;
const floorBlocks = (floor = state.floor) => Object.entries(floor ?? {}).map(([id, b]) => ({ id, seats: Number(b["좌석"]), exit: b["출구"], size: b["크기"], cuts: blockCuts(b) }));
// 시나리오의 플로어 요약: 제외되지 않은 블록 수와 좌석 수
function floorText(sc) {
  const excl = new Set(sc["제외_구역"] ?? []);
  const on = floorBlocks(sc["플로어"] ?? null).filter((b) => !excl.has(b.id)); // 플로어가 없는 조건에 지금 불러온 배치의 블록이 붙지 않게
  const typed = sc["플로어_인원"]; // 플로어 관객 수를 직접 넣은 경우
  if (!on.length) return typed > 0 ? `플로어 ${num(typed)}명` : "";
  return typed != null ? `플로어 ${on.length}블록 ${num(typed)}명` : `플로어 ${on.length}블록 ${num(on.reduce((s, b) => s + b.seats, 0))}석`;
}
// 판매 중인 플로어 블록의 좌석 수, 그리고 플로어 관객 수(입력란에 값이 있으면 그 값, 없으면 블록 좌석 수)
const blockSeats = () => floorBlocks().filter((b) => !state.unsold.has(b.id)).reduce((s, b) => s + b.seats, 0);
const floorPeople = () => ($("floor-n").value === "" ? blockSeats() : Number($("floor-n").value) || 0);

// ---------------------------------------------------------------- ① 입력
function fillForm() {
  const p = state.params;
  $("pre0").value = p.premove_min[0];
  $("pre1").value = p.premove_min[1];
  $("departure-profile").value = "uniform";
  $("flow-flat").value = p.specific_flow["평지"];
  $("flow-stair").value = p.specific_flow["계단"];
  $("speed-flat").value = p.speed_mps["평지"];
  $("speed-stair").value = p.speed_mps["계단"];
  $("boundary").value = p.boundary_m;
  $("door-width").value = state.net.links.find((l) => l.kind === "문")?.width_m ?? 2.35;
  const presets = Object.entries(p.scenarios).filter(([, sc]) => sc["공연_프리셋"]);
  $("preset").innerHTML = '<option value="all">전 좌석 판매 (기본)</option>' + presets
    .map(([k, sc]) => `<option value="${esc(k)}">${esc(sc["공연_프리셋"])}</option>`).join("");
  $("venue-name").value = $("venue-end").value = $("venue-status").textContent = "";
  $("audience").value = "";
  $("floor-n").value = "";
  $("preset-note").hidden = true;
  $("zone-count").textContent = ringSections().length;
  drawSeatMap();
  drawDoorPicker();
  updateSummary();
}

$("preset").addEventListener("change", (e) => {
  state.importedVenue = false;
  $("venue-status").textContent = "";
  const sc = state.params.scenarios[e.target.value] ?? {};
  $("venue-file").value = "";
  $("venue-end").value = "";
  $("venue-name").value = sc.공연_프리셋 ?? "";
  const artist = sc.공연_프리셋?.includes("로이킴") ? "로이킴" : sc.공연_프리셋?.includes("조용필") ? "조용필" : "";
  const session = Object.values(state.modeBundle.shows).find((v) => v.artist === artist);
  if (session) { $("rail-date").value = session.day; $("rail-group").value = session.group; }
  state.unsold = new Set(sc["제외_구역"] ?? []);
  state.floor = sc["플로어"] ?? null;
  state.thrust = sc["플로어_무대"] ?? null;
  state.floorExits = sc["플로어_출구"] ?? null;
  state.fixed = sc["구역_인원"] ?? null;
  $("audience").value = sc["관객_수"] ?? "";
  $("floor-n").value = sc["플로어_인원"] ?? ""; // 블록 배치가 있으면 비워 두고 블록 좌석 수를 씀
  const [start, end] = sc.premove_min ?? state.params.premove_min;
  $("pre0").value = start;
  $("pre1").value = end;
  $("departure-profile").value = sc.premove_profile ?? "uniform";
  $("preset-note").textContent = sc["입력_근거"] ?? "";
  $("preset-note").hidden = !sc["입력_근거"];
  drawSeatMap();
  drawDoorPicker(); // 출입문 평면도에도 플로어 구조를 다시 그린다
  updateSummary();
});
$("venue-file").addEventListener("change", async (event) => {
  const file = event.target.files[0];
  if (!file) return;
  try {
    const spec = JSON.parse((await file.text()).replace(/^\uFEFF/, ""));
    const cfg = readShow(spec, new Map([...sections()].map(([k, section]) => [k, section.seats])));
    $("preset").value = "all";
    $("preset-note").hidden = true;
    $("venue-name").value = spec.공연명;
    $("venue-end").value = spec.예정종료_KST.replace(" ", "T");
    $("rail-date").value = spec.예정종료_KST.slice(0, 10);
    state.fixed = cfg.sold;
    state.unsold = new Set(cfg.excluded);
    state.closed = new Set(state.params.scenarios.S0.닫는_문 ?? []);
    state.floor = Object.keys(cfg.blocks).length ? cfg.blocks : null;
    state.floorExits = state.thrust = null;
    state.importedVenue = true;
    $("audience").value = spec.예상관객_명;
    $("floor-n").value = "";
    [$("pre0").value, $("pre1").value] = cfg.span;
    $("release-mode").value = cfg.mode;
    $("venue-dt").value = cfg.step;
    $("departure-profile").value = "uniform";
    for (const floor of [1, 2, 3]) $("delay" + floor).value = cfg.delay["Z" + floor + "-"] ?? 0;
    drawSeatMap(); drawDoorPicker(); updateSummary();
    $("venue-status").textContent = "공연 입력을 불러왔습니다.";
  } catch (error) {
    $("venue-status").textContent = error.message;
  }
  event.target.value = "";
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
const visibleSections = () => [...sections().values(), ...(state.filter === "all" ? floorBlocks() : [])]
  .filter((s) => state.filter === "all" || s.floor === state.filter);

function soldPeople() {
  let t = 0;
  for (const s of sections().values()) if (!state.unsold.has(s.id)) t += seatsOf(s);
  return t + floorPeople();
}

// 좌석 배치도: 예매처 좌석도와 같은 방향(위쪽이 무대)으로 그립니다.
// 안쪽 고리 S01~S22(2층, 예매 1F)는 S19가 무대 뒤 가운데, 바깥 고리 S23~S52(3층, 예매 2F)는 S48·S49 사이가 무대 뒤 가운데.
// 번호는 시계 방향으로 커지고 S08(안쪽)·S33~S34(바깥)가 무대 맞은편(2-2문 쪽)입니다.
function arcPath(cx, cy, r0, r1, a0, a1) {
  const p = (r, a) => [cx + r * Math.sin(a), cy - r * Math.cos(a)];
  const [x0, y0] = p(r1, a0), [x1, y1] = p(r1, a1), [x2, y2] = p(r0, a1), [x3, y3] = p(r0, a0);
  const large = a1 - a0 > Math.PI ? 1 : 0;
  return `M${x0},${y0} A${r1},${r1} 0 ${large} 1 ${x1},${y1} L${x2},${y2} A${r0},${r0} 0 ${large} 0 ${x3},${y3}Z`;
}
const SEAT_RINGS = { 2: { r0: 108, r1: 160, top: 19 }, 3: { r0: 168, r1: 238, top: 48.5 } }; // top: 무대 뒤 가운데에 오는 구역 번호

function drawSeatMap() {
  const cx = 320, cy = 262;
  const secs = ringSections();
  const ring = (floor) => secs.filter((s) => s.floor === floor).sort((a, b) => a.id.localeCompare(b.id, "ko", { numeric: true }));
  const blocks = floorBlocks();
  let svg = `<circle cx="${cx}" cy="${cy}" r="98" class="floor-area"/><rect x="${cx - 62}" y="${cy - 72}" width="124" height="24" rx="4" class="stage"/><text x="${cx}" y="${cy - 56}" class="stage-t">STAGE</text>`;
  if (blocks.length) {
    // 플로어 블록: 예매처 좌석도처럼 앞줄·뒷줄 두 줄로 왼쪽부터 놓는다. 폭은 같고(한 줄에 5블록이어도 플로어 안에 들어가게 줄임),
    // 길이는 자료의 블록 크기(남북)에 비례하며, 깎은 모서리도 자료를 따른다. 앞줄은 통로 쪽(아래)을, 뒷줄은 통로 쪽(위)을 맞춘다.
    // 돌출 무대가 있는 공연이면 한가운데에 하트 모양 무대를 얹는다
    const cols = Math.ceil(blocks.length / 2), gap = 3, w = Math.min(36, (156 - (cols - 1) * gap) / cols), x0 = cx - (cols * w + (cols - 1) * gap) / 2, y0 = cy - 41;
    const deepest = Math.max(...blocks.map((b) => b.size?.[1] ?? 0)), heightOf = (b) => (deepest && b.size?.[1] ? (46 * b.size[1]) / deepest : 46);
    const h = Math.max(...blocks.slice(0, cols).map(heightOf)); // 앞줄 높이
    const turn = (corner) => (corner[0] === "남" ? "북" : "남") + (corner[1] === "동" ? "서" : "동"); // 좌석도는 위가 남쪽·왼쪽이 동쪽
    blocks.forEach((b, i) => {
      const col = i % cols, row = Math.floor(i / cols), bh = heightOf(b), x = x0 + col * (w + gap), y = row ? y0 + h + gap : y0 + h - bh;
      const cuts = b.size ? b.cuts.map((c) => ({ corner: turn(c.corner), sx: (c.sx / b.size[0]) * w, sy: (c.sy / b.size[1]) * bh })) : [];
      const rim = blockOutline({ x, y, w, h: bh, cuts }), d = rim.map((p, k) => `${k ? "L" : "M"}${p[0].toFixed(1)},${p[1].toFixed(1)}`).join("");
      const [tx, ty] = outlineCenter(rim);
      const off = state.unsold.has(b.id);
      svg += `<g class="sec fblock ${off ? "unsold" : "sold"}${state.filter !== "all" ? " dim" : ""}" data-sec="${esc(b.id)}" tabindex="0" role="button" aria-pressed="${!off}"><path d="${d}Z"/><text x="${tx.toFixed(1)}" y="${(ty - 3).toFixed(1)}">${esc(b.id)}</text><text class="n" x="${tx.toFixed(1)}" y="${(ty + 8).toFixed(1)}">${b.seats}</text></g>`;
    });
    const hx = cx, hy = y0 + h + gap / 2, s = 12.5;
    if (state.thrust) svg += `<path class="thrust" d="M${hx},${hy + .95 * s}C${hx - 1.45 * s},${hy + .05 * s} ${hx - .8 * s},${hy - 1.15 * s} ${hx},${hy - .42 * s}C${hx + .8 * s},${hy - 1.15 * s} ${hx + 1.45 * s},${hy + .05 * s} ${hx},${hy + .95 * s}Z"><title>돌출 무대</title></path>`;
  } else {
    svg += `<text x="${cx}" y="${cy + 6}" class="floor-t">플로어</text><text x="${cx}" y="${cy + 24}" class="note" text-anchor="middle">공연 배치를 고르면 표시</text>`;
  }
  const draw = (list, floor) => {
    const { r0, r1, top } = SEAT_RINGS[floor];
    const step = (2 * Math.PI) / list.length, gap = 0.012;
    list.forEach((s) => {
      const am = (Number(s.id.slice(1)) - top) * step, a0 = am - step / 2 + gap, a1 = am + step / 2 - gap, rm = (r0 + r1) / 2;
      const dim = state.filter !== "all" && state.filter !== floor;
      const off = state.unsold.has(s.id);
      const cls = `sec ${off ? "unsold" : "sold"}${dim ? " dim" : ""}`;
      svg += `<g class="${cls}" data-sec="${s.id}" tabindex="0" role="button" aria-pressed="${!off}"><path d="${arcPath(cx, cy, r0, r1, a0, a1)}"/><text x="${cx + rm * Math.sin(am)}" y="${cy - rm * Math.cos(am) - 2}">${s.id}</text><text class="n" x="${cx + rm * Math.sin(am)}" y="${cy - rm * Math.cos(am) + 9}">${seatsOf(s)}</text></g>`;
    });
  };
  draw(ring("2"), "2");
  draw(ring("3"), "3");
  const extra = [...sections().values()].filter((s) => !/^S\d+$/.test(s.id));
  extra.forEach((s, i) => {
    const label = s.id === "ACC" ? "장애인석 (2층)" : s.id === "BOX" ? "BOX 합계 (3층)" : s.id;
    svg += `<g class="sec chip ${state.unsold.has(s.id) ? "unsold" : "sold"}" data-sec="${s.id}" tabindex="0" role="button"><rect x="470" y="${14 + i * 30}" width="160" height="24" rx="6"/><text x="550" y="${30 + i * 30}">${label} ${seatsOf(s)}</text></g>`;
  });
  svg += `<text x="14" y="22" class="note">안쪽 2층(예매 1F) · 바깥쪽 3층(예매 2F)</text><text x="14" y="38" class="note">위쪽이 무대(남쪽)</text>`;
  // 게이트 방향: 위가 남쪽이라 2-2문(북)은 아래, 2-3문(동)은 왼쪽, 2-1문(서)은 오른쪽
  svg += `<text x="${cx}" y="514" class="gate-t" text-anchor="middle">2-2문 (북)</text><text x="84" y="${cy + 72}" class="gate-t" text-anchor="end">2-3문 (동)</text><text x="556" y="${cy + 72}" class="gate-t">2-1문 (서)</text>`;
  $("seat-map").innerHTML = svg;
  $("sold-count").textContent = secs.filter((s) => !state.unsold.has(s.id)).length;
  const total = soldPeople();
  $("seat-hint").textContent = state.floor || state.fixed
    ? `고른 공연 배치의 좌석 수입니다(예매처 좌석 선택 화면 기준). 판매 좌석 ${num(total)}석${floorText({ "플로어": state.floor, "제외_구역": [...state.unsold] }) ? `, 그중 ${floorText({ "플로어": state.floor, "제외_구역": [...state.unsold] })}` : ""}.`
    : `좌석 수는 기관 좌석배치도 기준입니다. 판매 좌석 ${num(total)}석(플로어 제외).`;
}
function toggleSection(e) {
  const g = e.target.closest("[data-sec]");
  if (!g) return;
  const id = g.dataset.sec;
  state.unsold.has(id) ? state.unsold.delete(id) : state.unsold.add(id);
  $("preset").value = "all";
  $("preset-note").hidden = true;
  drawSeatMap();
  drawDoorPicker();
  updateSummary();
}
$("seat-map").addEventListener("click", toggleSection);
$("seat-map").addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); toggleSection(e); } });

// 2층 평면도(Figma 'PlanImage 2F') 위에 외부 문 칩을 올립니다. 좌표는 그림 픽셀 기준.
const PLAN = {
  src: "img/plan2f.png", w: 1560, h: 1440, center: [770, 790],
  view: "-280 -110 2120 1790",
  doors: { "E-1": [247, 644], "E-2": [261, 601], "E-3": [277, 558], "E-4": [664, 229], "E-5": [770, 229], "E-6": [870, 229], "E-7": [1260, 557], "E-8": [1275, 601], "E-9": [1290, 644] },
  chips: { "E-3": [-150, 480], "E-2": [-150, 600], "E-1": [-150, 720], "E-4": [590, -30], "E-5": [770, -30], "E-6": [950, -30], "E-7": [1710, 480], "E-8": [1710, 600], "E-9": [1710, 720] },
  gates: [["2-1문 (E-1~3) · 서쪽", -150, 830], ["2-2문 (E-4~6) · 북쪽", 1250, -30], ["2-3문 (E-7~9) · 동쪽", 1710, 830],
    ["1-2문 (E-13~14) · 1층", -150, 1230], ["1-1문 (E-10~12) · 1층 남쪽", 1280, 1590], ["1-3문 (E-15~16) · 1층", 1710, 1230]],
  levels: {}, // 문 → 높이(m). 없으면 2층
};
// 1층 문(1-1·1-2·1-3문): 1층 평면도에서 읽은 방위각으로 바깥벽 위에 놓습니다. 2층 평면도 그림 위에 겹쳐 표시합니다.
{
  const at = (deg) => [Math.round(770 + 552 * Math.sin((deg * Math.PI) / 180)), Math.round(790 - 552 * Math.cos((deg * Math.PI) / 180))];
  const low = { "E-10": [176, [590, 1590]], "E-11": [180, [770, 1590]], "E-12": [184, [950, 1590]], "E-13": [235, [-150, 1000]], "E-14": [239, [-150, 1120]], "E-15": [125, [1710, 1000]], "E-16": [121, [1710, 1120]] };
  for (const [d, [deg, chip]] of Object.entries(low)) { PLAN.doors[d] = at(deg); PLAN.chips[d] = chip; PLAN.levels[d] = LEVEL.floor; }
}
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
  if (["E-10", "E-11", "E-12"].includes(d)) return [770 + (x - 770) * gap, y + 150];
  return [x + (x < 0 ? -60 : 60), 600 + (y - 600) * gap];
}
// 평면도 위의 3층 객석: 바탕 그림이 2층 평면도라 3층 객석이 없으므로, 3층 구역(S23~)을 고리 모양으로 겹쳐 그린다.
// 3층 객석은 2층의 방과 복도 위에 있어 그 그림을 덮는다. 구역 경계는 한 바퀴를 같은 폭으로 나눈 개략 형상이고,
// 작은 점은 2층 복도로 내려가는 3층 계단(도면에서 읽은 위치)이다. sc의 제외 구역은 흐리게 그린다.
function upperMarkup(sc) {
  const list = ringSections().filter((s) => sectionSpan(s.id)?.upper);
  if (!list.length) return "";
  const excl = new Set(sc?.["제외_구역"] ?? []), [cx, cy] = PLAN.center, rad = (deg) => (deg * Math.PI) / 180;
  let svg = "";
  for (const s of list) {
    const { a0, a1, r0, r1 } = sectionSpan(s.id), mid = rad((a0 + a1) / 2), rm = (r0 + r1) / 2;
    // 좌석 줄을 떠올리게 구역 안에 호를 두 줄 긋는다
    const rows = [1, 2].map((k) => { const r = r0 + ((r1 - r0) * k) / 3; return `M${cx + r * Math.sin(rad(a0))},${cy - r * Math.cos(rad(a0))} A${r},${r} 0 0 1 ${cx + r * Math.sin(rad(a1))},${cy - r * Math.cos(rad(a1))}`; }).join("");
    svg += `<g class="up-sec${excl.has(s.id) ? " off" : ""}"><path d="${arcPath(cx, cy, r0, r1, rad(a0), rad(a1))}"/><path class="rows" d="${rows}"/><text x="${(cx + rm * Math.sin(mid)).toFixed(1)}" y="${(cy - rm * Math.cos(mid)).toFixed(1)}">${esc(s.id.slice(1))}</text></g>`;
  }
  for (const [id, n] of Object.entries(state.nodes ?? {})) {
    if (!/^S3-/.test(id)) continue;
    const r = Math.min(Math.max(n.r, 384), 466), a = rad(n.deg);
    svg += `<circle class="up-stair" cx="${(cx + r * Math.sin(a)).toFixed(1)}" cy="${(cy - r * Math.cos(a)).toFixed(1)}" r="6"><title>3층 계단(2층 복도로 내려감)</title></circle>`;
  }
  return `<g class="upper-plan" aria-label="3층 객석">${svg}</g>`;
}
// 평면도 위의 플로어 구조: 무대(개략), 블록과 이름, 돌출 무대. 플로어 블록 배치가 있는 공연 조건에서만 그린다.
// 퇴장 흐름을 꺼도 보이게 흐름 그림판이 아니라 평면도의 한 층으로 둔다.
function floorMarkup(sc) {
  const layout = floorLayout(PLAN, sc?.["플로어"], sc?.["플로어_무대"]);
  if (!layout) return "";
  const excl = new Set(sc["제외_구역"] ?? []), { stage, thrust } = layout;
  let svg = `<rect class="fp-stage" x="${stage.x.toFixed(1)}" y="${stage.y.toFixed(1)}" width="${stage.w.toFixed(1)}" height="${stage.h.toFixed(1)}" rx="6"/><text class="fp-stage-t" x="${(stage.x + stage.w / 2).toFixed(1)}" y="${(stage.y + stage.h / 2).toFixed(1)}">STAGE</text>`;
  for (const b of layout.blocks) {
    const rim = blockOutline(b), [tx, ty] = outlineCenter(rim);
    svg += `<path class="fp-block${excl.has(b.id) ? " off" : ""}" d="${rim.map((p, k) => `${k ? "L" : "M"}${p[0].toFixed(1)},${p[1].toFixed(1)}`).join("")}Z"/><text class="fp-block-t" x="${tx.toFixed(1)}" y="${ty.toFixed(1)}">${esc(b.id)}</text>`;
  }
  if (thrust) svg += `<path class="fp-thrust" d="${heartPath(thrust.x, thrust.y, thrust.size)}"/>`;
  // 플로어 관객이 쓰는 계단실: 모서리 통로 끝에서 이 계단으로 2층에 올라간다(1층 문을 연 조건이면 1층 복도로도 이어진다)
  for (const id of sc["플로어_출구"] ?? Object.keys(state.nodes ?? {}).filter((k) => /^FX-/.test(k))) {
    const n = state.nodes?.[id];
    if (!n) continue;
    const a = (n.deg * Math.PI) / 180, x = PLAN.center[0] + n.r * Math.sin(a), y = PLAN.center[1] - n.r * Math.cos(a);
    svg += `<g class="fp-stair"><rect x="${(x - 40).toFixed(1)}" y="${(y - 17).toFixed(1)}" width="80" height="34" rx="17"/><text x="${x.toFixed(1)}" y="${y.toFixed(1)}">계단 ↑2층</text></g>`;
  }
  return `<g class="floor-plan" aria-label="플로어 배치">${svg}</g>`;
}
function planImage() {
  return `<image href="${PLAN.src}" x="0" y="0" width="${PLAN.w}" height="${PLAN.h}" preserveAspectRatio="xMidYMid meet" opacity="0.9"/>`;
}
// sc: 플로어 구조를 함께 그릴 공연 조건(없으면 평면도만)
function planMarkup(chipFor, { sub = false, size = "normal", floor = true, sc = null } = {}) {
  const z = CHIP_SIZES[size];
  const W = z.W, H = sub ? z.H + 32 : z.H;
  let svg = floor ? planImage() + upperMarkup(sc) + floorMarkup(sc) : "";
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
const PLAN_VIEW_LARGE = "-460 -150 2480 2080";

function drawDoorPicker() {
  $("door-map").setAttribute("viewBox", PLAN_VIEW_LARGE);
  $("door-map").innerHTML = planMarkup((d) => ({ cls: state.closed.has(d) ? "shut" : "open" }), { size: "large", sc: { "플로어": state.floor, "플로어_무대": state.thrust, "제외_구역": [...state.unsold] } });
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

function delayText(d2, d3, d1 = 0) {
  const parts = [["플로어", d1], ["2층", d2], ["3층", d3]].filter(([, d]) => d > 0);
  return parts.map(([floor, d]) => floor + " " + d + "분").join(" · ") || "시차 없음";
}
function updateSummary() {
  const aud = $("audience").value;
  $("s-people").textContent = `${num(aud === "" ? soldPeople() : Number(aud))} 명`;
  const floorOn = floorBlocks().filter((b) => !state.unsold.has(b.id)).length;
  $("s-zones").textContent = `${ringSections().filter((s) => !state.unsold.has(s.id)).length}구역${floorOn ? ` + 플로어 ${floorOn}블록` : ""}`;
  // 결과 화면과 같은 기준: 1층 문(E-10~E-16)의 기본 닫힘은 '폐쇄'로 세지 않고, 따로 닫은 문만 적는다
  const shut = shownClosed({ "닫는_문": [...state.closed] });
  const baseKept = baseShut().length && baseShut().every((d) => state.closed.has(d));
  $("s-doors").textContent = (shut.join(", ") || "없음") + (baseKept ? " (1층 문은 기본 닫힘)" : "");
  $("floor-pill").textContent = floorText({ "플로어": state.floor, "제외_구역": [...state.unsold] }) || "플로어 블록 없음";
  $("floor-n").placeholder = blockSeats() ? num(blockSeats()) : "0"; // 비워 두면 블록 좌석 수 그대로
  $("s-delay").textContent = delayText(Number($("delay2").value), Number($("delay3").value), Number($("delay1").value));
  $("pre-range").textContent = `${$("pre0").value}~${$("pre1").value}`;
  drawDepart();
}
function drawDepart() {
  const p0 = Number($("pre0").value) || 0, p1 = Number($("pre1").value) || 0;
  const d2 = Number($("delay2").value) || 0, d3 = Number($("delay3").value) || 0;
  const cue = $("release-mode").value === "안내방송";
  const end = Math.max(cue ? Math.max(p1, d2, d3) : p1 + Math.max(d2, d3), 10);
  const span = Math.ceil(end / 10) * 10;
  const pct = (v) => `${(v / span) * 100}%`;
  for (const [id, d] of [["dep2", d2], ["dep3", d3]]) {
    const first = cue ? Math.max(d, p0) : d + p0;
    const last = cue ? Math.max(d, p1) : d + p1;
    $(id).style.left = pct(first);
    $(id).style.width = pct(Math.max(last - first, 0.1));
  }
  $("dep-axis").innerHTML = Array.from({ length: span / 10 + 1 }, (_, i) => `<span style="left:${pct(i * 10)}">${i * 10}분</span>`).join("");
}
["audience", "floor-n", "delay1", "delay2", "delay3", "pre0", "pre1", "release-mode"].forEach((id) => $(id).addEventListener("input", updateSummary));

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
  if (Number($("delay1").value)) delay["Z1-"] = Number($("delay1").value);
  if (d2) delay["Z2-"] = d2;
  if (d3) delay["Z3-"] = d3;
  const sc = { 설명: "사용자 설정 조건", premove_min: [Number($("pre0").value), Number($("pre1").value)], premove_profile: $("departure-profile").value };
  sc.공연명 = $("venue-name").value.trim() || "현재 공연";
  sc.예정종료_KST = $("venue-end").value;
  sc.입력시차 = delay;
  sc.시차_방식 = $("release-mode").value;
  sc.계산간격_초 = Number($("venue-dt").value);
  if (state.realDoors && !state.importedVenue) {
    sc.교통회차 = { day: $("rail-date").value, group: $("rail-group").value };
    sc.정체_모델 = { 문밖_가중: 0.25 };
  }
  if (state.closed.size) sc["닫는_문"] = [...state.closed];
  if (Object.keys(delay).length) sc["구역_출발_지연_분"] = delay;
  if (state.unsold.size) sc["제외_구역"] = [...state.unsold];
  if (state.floor) sc["플로어"] = state.floor;
  if (state.floor && state.thrust) sc["플로어_무대"] = state.thrust;
  if (state.floor && state.floorExits) sc["플로어_출구"] = state.floorExits; // 불러온 배치에서 플로어 관객이 쓰는 계단실(무대 뒤쪽은 뺌)
  if (state.fixed) sc["구역_인원"] = state.fixed;
  if ($("audience").value !== "") sc["관객_수"] = Number($("audience").value);
  // 플로어 관객 수는 직접 넣었을 때만 넘긴다: 블록이 있으면 블록 좌석 수에 비례해 그 인원으로 맞추고, 없으면 가정 경로(플로어_기본경로)로 나감
  const typedFloor = $("floor-n").value === "" ? null : Number($("floor-n").value) || 0;
  if (typedFloor != null && (blockSeats() ? typedFloor !== blockSeats() : typedFloor > 0)) sc["플로어_인원"] = typedFloor;
  if (sc["관객_수"] != null) {
    const cap = soldPeople(); // 판매 좌석 + 플로어 관객
    if (sc["관객_수"] > cap) throw new Error(`전체 관객 수 ${num(sc["관객_수"])}명이 판매한 좌석과 플로어를 합한 ${num(cap)}명보다 많습니다. 판매 구역이나 플로어 관객 수를 확인하세요.`);
  }
  const preset = state.params.scenarios[$("preset").value];
  if (preset?.["입력_근거"] && preset["관객_수"] === sc["관객_수"] && sc.premove_profile === (preset.premove_profile ?? "uniform")
      && sc.premove_min.every((v, i) => v === (preset.premove_min ?? state.params.premove_min)[i])) {
    sc["입력_근거"] = preset["입력_근거"];
  }
  if (Number($("door-width").value)) sc["문_폭_m"] = Number($("door-width").value);
  if (Number($("door-flow").value)) sc["문_통과량"] = Number($("door-flow").value);
  return sc;
}

// 시나리오 한 개 계산 + 화면에 쓰는 지표
function run(name, sc, params) {
  const artist = { J1120: "로이킴", J1127: "조용필" }[name];
  const sessions = artist ? Object.values(state.modeBundle.shows).filter((v) => v.artist === artist) : [];
  const show = sessions.find((v) => v.day === state.sessionByArtist[artist]) ?? sessions[0] ?? sc.교통회차;
  const profile = show && stationProfile(state.modeBundle, show.day, show.group);
  const mixKey = show ? show.day + "/" + show.group : "기본";
  const dests = destinationsFor(state.outside?.destinations ?? [], profile);
  const manual = state.modeOverrides.get(mixKey);
  if (manual) dests.forEach((d) => { d.비율 = manual.get(d.id) ?? d.비율; });
  if (state.outside && sc.정체_모델) sc = routeScenario(sc, dests, state.outside.문_게이트);
  if (sc.계산간격_초) params = {...params, dt_s: sc.계산간격_초};
  const res = simulate(state.net, params, sc);
  const summary = summarize(res, name, sc);
  const maxQ = Math.max(0, ...Object.values(res.maxQueue));
  const maxW = Math.max(0, ...Object.values(res.maxWait));
  return { name, sc, res, summary, maxQ, maxW, params, show, sessions, profile, mixKey, dests, bins: fiveMinuteExits(res) };
}

// 1층 문(E-10~E-16)은 모든 시나리오에서 기본으로 닫아 둡니다. 이 기본값은 '폐쇄'로 세지 않고,
// 공연 조건에서 따로 닫은 문만 보여 줍니다(관객 안내 문구에 "오늘은 E-10…E-16 이용 불가"가 늘 붙지 않게).
function baseShut() {
  return Object.entries(state.outside?.문_게이트 ?? {}).filter(([, g]) => g.startsWith("1-")).map(([d]) => d);
}
function shownClosed(sc) {
  const list = sc["닫는_문"] ?? [], base = baseShut();
  return base.length && base.every((d) => list.includes(d)) ? list.filter((d) => !base.includes(d)) : list;
}
function condText(sc) {
  const excl = new Set(sc["제외_구역"] ?? []);
  const sold = ringSections().filter((s) => !excl.has(s.id)).length;
  const closed = shownClosed(sc).length ? `폐쇄 ${shownClosed(sc).join("·")}` : "폐쇄 없음";
  const dl = sc["구역_출발_지연_분"] ?? {};
  const d2 = dl["Z2-"] ?? dl["Z2"] ?? 0, d3 = dl["Z3-"] ?? dl["Z3"] ?? 0;
  const parts = [`판매 ${sold}구역${floorText(sc) ? ` + ${floorText(sc)}` : ""}`, closed, delayText(d2, d3, dl["Z1-"] ?? 0)];
  if (sc.시차_방식) parts.push(sc.시차_방식 + " · " + sc.계산간격_초 + "초 계산");
  if (sc["관객_수"]) parts.push(`관객 ${num(sc["관객_수"])}명`);
  if (sc.premove_min) parts.push(`${sc.premove_min.join("~")}분 · ${PROFILE_NAMES[sc.premove_profile ?? "uniform"]}`);
  const zg = Object.keys(sc["구역_게이트"] ?? {}).length;
  if (zg) parts.push(`출구 배정 ${zg}구역`);
  return parts.join(" · ");
}

const SC_TITLES = { S0: "기본 운영", S1: "서쪽 게이트 폐쇄", S2: "3층 5분 늦게 퇴장", S4: "구역별 출구 배정", S3: "로이킴 0~10분", R1120: "로이킴 · 균등", R1120C: "로이킴 · 중간 집중", J1120: "로이킴 · 정체 모델", C1127: "조용필 0~10분", R1127: "조용필 · 균등", J1127: "조용필 · 정체 모델", 현재: "내 조건" };
const SC_ORDER = Object.keys(SC_TITLES);
const scTitle = (n) => SC_TITLES[n] ?? n;
const isRoyProfile = (name) => name === "R1120" || name === "R1120C";
// 탭을 묶는 법: 운영 조건(만석 기준 계산과 내 조건) / 공연별(실제 좌석 배치).
// slow·jam은 같은 공연을 두 가지 가정으로 계산한 탭(천천히 일어남 / 곧 일어나 안에서 밀림), measured는 실측과 비교한 공연.
const SC_GROUPS = [
  { name: "운영 조건", runs: ["S0", "S1", "S2", "S4", "현재"] },
  { name: "로이킴 11/20~22", runs: ["S3", "R1120", "R1120C", "J1120"], slow: ["R1120", "R1120C"], jam: ["J1120"], measured: true },
  { name: "조용필 11/27~29", runs: ["C1127", "R1127", "J1127"], slow: ["R1127"], jam: ["J1127"] },
];
const groupOf = (n) => SC_GROUPS.find((g) => g.runs.includes(n));
// 묶음 안에서 쓰는 짧은 탭 이름(묶음 이름이 공연을 말해 주므로 가정만 적는다). 표와 보고서에는 scTitle의 긴 이름을 쓴다
const SC_SHORT = { S3: "0~10분에 일어남", R1120: "0~38분 · 균등", R1120C: "0~38분 · 중간 집중", J1120: "정체 모델", C1127: "0~10분에 일어남", R1127: "0~38분 · 균등", J1127: "정체 모델" };
// 폼의 입력이 아니라 고정된 공연 조건(params.json)으로 계산한 시나리오
function referenceSeries() {
  return [["R1120","uniform"],["R1120C","centered"]].map(([key,profile]) => ({
    name: PROFILE_NAMES[profile], profile, bins: state.runs[key].bins,
  }));
}

$("form").addEventListener("invalid", event => {
  for (let node = event.target.parentElement; node; node = node.parentElement) {
    if (node instanceof HTMLDetailsElement) node.open = true;
  }
}, true);
$("form").addEventListener("input", () => { $("error").textContent = ""; });
$("form").addEventListener("submit", (e) => {
  e.preventDefault();
  $("error").textContent = "";
  try {
    const params = baseParams();
    const runs = {};
    for (const [n, sc] of Object.entries(params.scenarios).filter(([n]) => /^S\d$/.test(n))) runs[n] = run(n, sc, params);
    if (state.params.scenarios.R1120) {
      // 검증에 쓰인 고정 조건. 폼에서 바꾼 운용 입력은 '내 조건'에 적용된다.
      const roy = state.params.scenarios.R1120;
      runs.R1120 = run("R1120", roy, state.params);
      runs.R1120C = run("R1120C", { ...roy, premove_profile:"centered", 설명:"로이킴 8,000명 · 19분 정점 대칭 삼각분포" }, state.params);
    }
    // 정체 모델: 곧 일어나고 좌석 통로·대기 공간·문 고르기로 밀린다고 보는 조건(가정이 많아 따로 보여 줌)
    if (state.params.scenarios.J1120) runs.J1120 = run("J1120", state.params.scenarios.J1120, state.params);
    // 조용필 11/27~29: 0~10분(기준), 0~38분(로이킴 보정), 회차별 교통 비중을 반영한 정체 모델.
    for (const n of ["C1127", "R1127", "J1127"]) if (state.params.scenarios[n]) runs[n] = run(n, state.params.scenarios[n], state.params);
    runs["현재"] = run("현재", currentScenario(), params);
    state.runs = runs;
    fillScenarioPicker();
    $("venue-scenario").value = "현재";
    state.params_used = params;
    state.last = runs["현재"];
    state.selDoor = null;
    renderCompare();
    renderProfilePanel();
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
// 결과 첫머리 숫자 카드: [제목, 값, 단위, 설명, 꼬리표 색]
function heroCards(r, where) {
  const qTop = Object.entries(r.res.maxQueue ?? {}).sort((a, b) => b[1] - a[1])[0];
  return [
    ["가장 오래 기다리는 시간", fmtWait(r.maxW), "", where ? `${level(r.maxW) === "bad" ? "혼잡" : level(r.maxW) === "mid" ? "주의" : "원활"} · ${where}` : "줄 거의 없음", level(r.maxW)],
    ["가장 긴 줄", num(r.maxQ), "명", qTop && qTop[1] >= 1 ? gatePlace(qTop[0]) : "줄 거의 없음", "info"],
    ["모두 나가는 데 걸리는 시간", (r.res.finishS / 60).toFixed(1), "분", `90%는 ${(r.res.t90S / 60).toFixed(1)}분`, "plain"],
  ];
}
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
  const side = ({ "2-1문": "서쪽", "2-2문": "북쪽", "2-3문": "동쪽", "1-1문": "1층 남쪽", "1-2문": "1층 남서쪽", "1-3문": "1층 남동쪽" })[g] ?? "";
  return `${side} ${g}(${ds[0]}~${ds[ds.length - 1]})`.trim();
}

// 실측(공원 인구) 문장은 실제 공연 배치 시나리오에서만 보입니다. 기본 운영(만석·0~10분) 결과 옆에 두면
// "14.7분인데 실측은 40분?"처럼 서로 다른 조건의 숫자를 바로 비교하게 됩니다.
// 실측 문장은 로이킴 실측에서 나온 것이라, 실측과 비교한 공연(SC_GROUPS의 measured)의 탭에서만 보인다.
function isRealShow(r) { return !!groupOf(r.name)?.measured; }
// 실제 공연 배치는 두 가지 가정으로 계산해 둔다: 천천히 일어난다(공원 인구 감소에 맞춘 0~38분) / 곧 일어나 건물 안에서 밀린다(정체 모델).
// 같은 공연인데 한 탭은 "줄이 없다", 다른 탭은 "5분 기다린다"고 나오므로, 어느 가정의 결과인지와 다른 가정의 탭을 알려 준다.
function assumptionNote(r) {
  const [p0, p1] = r.sc.premove_min ?? state.params.premove_min;
  const group = groupOf(r.name);
  if (!group?.slow) return "";
  const others = (names) => names.filter((n) => state.runs?.[n]).map((n) => `'${SC_SHORT[n] ?? scTitle(n)}'`).join("·");
  // 아직 실측과 비교하지 않은 공연은 예측임을 먼저 밝힌다
  const ahead = group.measured ? "" : "공연 전 예측입니다(실측과 비교하기 전). ";
  if (group.jam.includes(r.name)) {
    const slow = others(group.slow);
    return `${ahead}관객이 종료 후 ${p0}~${p1}분 안에 일어나 좌석 통로·계단·문에서 밀린다고 본 계산입니다(통로와 계단 폭은 가정).`
      + (slow ? ` 관객이 천천히 일어난다고 본 계산은 ${slow} 시나리오에서 확인할 수 있습니다. 공원 인구 자료만으로는 어느 쪽이 맞는지 가려내지 못합니다.` : "");
  }
  if (group.slow.includes(r.name)) {
    const jam = others(group.jam);
    const basis = group.measured ? "공원 인구가 줄어든 속도에 맞춘 가정" : "로이킴 공연의 공원 인구에 맞춘 가정을 그대로 쓴 것";
    return `${ahead}관객이 종료 후 ${p0}~${p1}분에 걸쳐 천천히 일어난다고 본 계산입니다(${basis}). 줄이 거의 없는 것은 이 가정의 결과입니다.`
      + (jam ? ` 곧바로 일어나 건물 안에서 밀린다고 본 계산은 ${jam} 시나리오에서 확인할 수 있습니다.` : "");
  }
  return ahead.trim();
}
function renderResult(elapsedStep) {
  const r = state.last;
  $("truth-link").hidden = !(state.truthReady && isRealShow(r));
  const sc = r.sc;
  const excl = new Set(sc["제외_구역"] ?? []);
  $("cond-strip").innerHTML = [
    ["전원 퇴장", fmtWait(r.res.finishS)],
    ["출발 분포", `${(sc.premove_min ?? state.params_used.premove_min).join("~")}분 · ${PROFILE_NAMES[sc.premove_profile ?? "uniform"]}`],
    ["판매 구역", (excl.size ? `${ringSections().filter((s) => !excl.has(s.id)).length}구역` : "전체") + (floorText(sc) ? ` + ${floorText(sc)}` : "")],
    ["폐쇄 문", shownClosed(sc).join(", ") || "없음"],
    ["퇴장 시차", (() => { const dl = sc["구역_출발_지연_분"] ?? {}; return delayText(dl["Z2-"] ?? dl["Z2"] ?? 0, dl["Z3-"] ?? dl["Z3"] ?? 0, dl["Z1-"] ?? 0); })()],
  ].map(([k, v]) => `<span>${k} <b>${esc(v)}</b></span>`).join("");
  // 결과를 한 문장으로: 몇 명이 몇 분 만에, 어디서 가장 오래 기다리나
  const top = r.summary["병목_상위5"][0];
  const where = top ? gatePlace(top["선"]) : "";
  const queued = top && r.maxW >= 1;
  const [p0, p1] = sc.premove_min ?? state.params_used.premove_min;
  const title = r.name === "현재" ? sc.공연명 : scTitle(r.name);
  $("result-eyebrow").textContent = `${title || "현재 공연"} · 관객 ${num(r.res.total)}명 · 모델 예측`;
  $("result-head").innerHTML = queued
    ? `<em>${esc(where.trim())}</em>에서 가장 오래 기다려요`
    : "어느 문에서도 줄이 거의 생기지 않아요";
  $("result-sub").textContent = `관객이 종료 후 ${p0}~${p1}분 사이에 자리에서 일어난다고 보면, ${fmtWait(r.res.finishS)} 만에 모두 나가요.`;
  $("kpis").innerHTML = heroCards(r, queued ? where.trim() : "").map(([t, v, u, s, lv]) => `<div class="kpi"><span>${t}</span><p><b>${v}</b>${u ? ` ${u}` : ""}</p><small class="tag ${lv}">${esc(s)}</small></div>`).join("");
  $("result-note").textContent = assumptionNote(r);
  $("result-note").hidden = !$("result-note").textContent;

  $("bottlenecks").tBodies[0].innerHTML = r.summary["병목_상위5"]
    .map((b, i) => `<tr><td>${i + 1}</td><td><i class="dot ${level(b["최대_대기_초"])}"></i>${esc(prettyLink(b["선"]))}</td><td>${fmtWait(b["최대_대기_초"])}</td><td>${num(b["최대_대기_인원"])}명</td></tr>`)
    .join("") || '<tr><td colspan="4">계산 구간에서 대기가 발생하지 않았습니다.</td></tr>';
  const doors = doorIds();
  if (!state.selDoor) {
    const open = doors.filter((d) => !(sc["닫는_문"] ?? []).includes(d));
    state.selDoor = open.sort((a, b) => (r.res.maxWait[`${b}→${OUT}`] ?? 0) - (r.res.maxWait[`${a}→${OUT}`] ?? 0))[0] ?? doors[0];
  }
  const profile = sc.premove_profile ?? "uniform";
  renderExitChart($("result-exits"), [{ name: PROFILE_NAMES[profile] ?? "선택한 조건", profile, bins: r.bins }]);
  buildPlayback(r, elapsedStep);
  drawDoorBars();
  drawDoorDetail();
}

// ---------------------------------------------------------------- 상황 고르기 (재생 화면 위)
function fillScenarioPicker() {
  const select = $("result-scenario");
  select.replaceChildren();
  const known = new Set(SC_GROUPS.flatMap(group => group.runs));
  const extra = Object.keys(state.runs).filter(name => !known.has(name));
  for (const [i, group] of SC_GROUPS.entries()) {
    const names = (i === 0 ? [...group.runs, ...extra] : group.runs).filter(name => state.runs[name]);
    if (!names.length) continue;
    const options = document.createElement("optgroup");
    options.label = group.name;
    for (const name of names) options.append(new Option(scTitle(name), name));
    select.append(options);
  }
}
function selectScenario(name) {
  if (!state.runs?.[name]) name = "현재";
  const sameClock = isRoyProfile(state.view) && isRoyProfile(name) && state.pb;
  const elapsed = sameClock ? state.pb.step : undefined;
  const resume = sameClock && state.pb.playing;
  state.view = name;
  state.last = state.runs[name];
  state.selDoor = null;
  $("result-scenario").value = name;
  $("mine").hidden = name !== "현재";
  syncMine();
  renderResult(elapsed);
  renderGateRank(state.last);
  fillDestInputs();
  renderOutside();
  renderAdvice();
  if (resume && state.pb.step < state.pb.n) startPlayback();
}
$("result-scenario").addEventListener("change", e => selectScenario(e.target.value));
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
const GATE_NAME = { "2-1문": "서쪽 2-1문", "2-2문": "북쪽 2-2문", "2-3문": "동쪽 2-3문", "1-1문": "1층 남쪽 1-1문", "1-2문": "1층 남서쪽 1-2문", "1-3문": "1층 남동쪽 1-3문" };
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
  const closed = shownClosed(r.sc);
  if (closed.length) lines.push(`오늘은 ${closed.join(", ")} 출구를 이용할 수 없습니다.`);
  // 모두에게 '조금 머물다 출발'을 권하면 역 혼잡이 그대로 뒤로 밀릴 뿐이라, 같은 노선을 탈 수 있는 다른 역을 함께 알립니다.
  const alt = state.outside?.destinations?.find((d) => d.id.startsWith("한성백제"));
  const altMin = alt ? Math.min(...Object.values(alt.도보_분_게이트 ?? { x: alt.도보_분 })) : null;
  if (station?.arrival.peakRanges.length) lines.push(`올림픽공원역에는 공연 종료 후 ${peakBand(station.arrival)}에 가장 많은 관객이 도착할 것으로 예상합니다.${altMin ? ` 9호선은 한성백제역(걸어서 약 ${altMin}분)에서도 탈 수 있습니다.` : ""}`);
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
const motionPreference = window.matchMedia("(prefers-reduced-motion: reduce)");
let REDUCED = motionPreference.matches;
motionPreference.addEventListener("change", ({matches}) => {
  REDUCED = matches;
  if (matches && state.pb) { stopPlayback(); renderFrame(); }
});
function buildPlayback(r, elapsedStep) {
  stopPlayback();
  const res = r.res, n = res.total ? res.outByStep.length : 0;
  const cum = {};
  for (const [d, arr] of Object.entries(res.doorOutByStep ?? {})) {
    let c = 0;
    cum[d] = Array.from({ length: n }, (_, i) => (c += arr[i] ?? 0));
  }
  const cumLink = {}; // 선 → 스텝별 누적 통과 인원
  for (const [k, arr] of Object.entries(res.linkPassByStep ?? {})) {
    let c = 0;
    cumLink[k] = Float32Array.from({ length: n }, (_, i) => (c += arr[i] ?? 0));
  }
  const qMin = {}; // 선 → 분별 대기 인원
  for (const t of res.timeline) (qMin[t.선] ??= [])[t.분] = t.대기_인원;
  const cap = {}; // 문 → 초당 통과 인원 (최대 줄 ÷ 최대 대기)
  for (const d of doorIds()) {
    const k = `${d}→${OUT}`;
    if (res.maxWait[k] > 0) cap[d] = res.maxQueue[k] / res.maxWait[k];
  }
  const crossingSteps = new Map();
  for (const button of document.querySelectorAll("[data-crossing]")) {
    const fraction = Number(button.dataset.crossing);
    const first = res.total > 0 ? res.outByStep.findIndex(count => count >= fraction * res.total) : -1;
    button.disabled = first < 0;
    if (first >= 0) crossingSteps.set(fraction, first + 1);
  }
  $("jump-status").textContent = "";
  state.pb = {
    n, step: Math.min(n, elapsedStep ?? crossingSteps.get(.5) ?? 0), crossingSteps, playing: false, raf: 0, cum, cap, cumLink, field: flowFieldFor(r.sc, Object.keys(res.linkPassByStep)), rates: {}, qMin,
    hotAt: (elapsed) => {
      const m = Math.floor(elapsed * res.dt / 60);
      let best = null;
      for (const [k, arr] of Object.entries(qMin)) if ((arr[m] ?? 0) > (best?.[1] ?? 0.5)) best = [k, arr[m]];
      return best;
    },
  };
  const sl = $("pb-slider");
  sl.max = String(n);
  sl.value = String(state.pb.step);
  renderFrame();
}
function renderFrame() {
  const pb = state.pb, r = state.last, res = r.res;
  const step = pb.step - 1, live = pb.step < pb.n;
  const sec = pb.step * res.dt;
  $("pb-time").textContent = `${Math.floor(sec / 60)}분 ${String(Math.round(sec % 60)).padStart(2, "0")}초`;
  const out = res.outByStep[step] ?? 0;
  $("pb-out").textContent = num(out);
  $("pb-of").textContent = `명이 문을 나섰습니다 (전체 ${num(res.total)}명)`;
  $("pb-fill").style.width = `${res.total ? (out / res.total) * 100 : 0}%`;
  const hot = live ? pb.hotAt(pb.step) : null;
  const peak = r.summary["병목_상위5"][0];
  $("pb-hot").innerHTML = live
    ? hot ? `지금 가장 긴 줄: <b>${esc(prettyLink(hot[0]))}</b> ${num(hot[1])}명` : "지금 줄 선 곳 없음"
    : peak ? `가장 오래 기다린 곳: <b>${esc(gatePlace(peak["선"]))}</b> ${fmtWait(r.maxW)}` : "이 조건에서 계산된 대기열 없음";
  $("pb-slider").value = String(pb.step);
  $("pb-slider").setAttribute("aria-valuetext", $("pb-time").textContent);
  $("pb-play").textContent = pb.playing ? "멈춤" : pb.step >= pb.n ? "처음부터 재생" : "이어서 재생";
  drawPlan();
  drawCurve(res, live ? step : null);
  setExitCursor($("result-exits"), sec);
}
function stopPlayback() {
  if (state.pb?.raf) cancelAnimationFrame(state.pb.raf);
  if (state.pb) { state.pb.playing = false; state.pb.raf = 0; }
}
function startPlayback() {
  const pb = state.pb;
  if (!pb.n) return;
  if (pb.step >= pb.n) pb.step = 0;
  pb.playing = true;
  const startStep = pb.step, t0 = performance.now();
  const tick = (now) => {
    if (!pb.playing) return;
    // 모든 분포에서 실제 1초 = 모델 2분. 분포 전환·정지 시 경과 시간을 보존한다.
    const next = Math.min(pb.n, startStep + Math.floor((now - t0) * (PLAY_RATE / 1000) / state.last.res.dt));
    if (next !== pb.step) { pb.step = next; renderFrame(); }
    if (pb.step >= pb.n) { pb.playing = false; renderFrame(); return; }
    pb.raf = requestAnimationFrame(tick);
  };
  pb.raf = requestAnimationFrame(tick);
  renderFrame();
}
$("pb-play").addEventListener("click", () => (state.pb.playing ? (stopPlayback(), renderFrame()) : startPlayback()));
document.querySelector(".milestones").addEventListener("click", event => {
  const button = event.target.closest("[data-crossing]");
  if (!button || !state.pb) return;
  const step = state.pb.crossingSteps.get(Number(button.dataset.crossing));
  if (step === undefined) return;
  stopPlayback();
  state.pb.step = step;
  renderFrame();
  $("jump-status").textContent = button.textContent + " · 종료 후 " + $("pb-time").textContent;
});
$("pb-slider").addEventListener("input", (e) => {
  stopPlayback();
  state.pb.step = Number(e.target.value);
  renderFrame();
});

// 지금 재생 시점의 문별 상태 (평면도와 3D가 같이 씀)
function doorStates() {
  const r = state.last, closed = new Set(r.sc["닫는_문"] ?? []);
  const hidden = new Set(closed.size ? (r.sc["닫는_문"] ?? []).filter((d) => !shownClosed(r.sc).includes(d)) : []);
  const pb = state.pb, step = pb.step - 1;
  const out = {};
  for (const d of doorIds()) {
    const sel = d === state.selDoor ? " sel" : "";
    if (closed.has(d)) { out[d] = { cls: "shut" + sel, text: "폐쇄", q: 0, n: 0, baseShut: hidden.has(d) }; continue; }
    const q = r.res.doorQueueByStep[d]?.[step] ?? 0;
    const n = pb.cum[d]?.[step] ?? 0;
    const prior = pb.cum[d]?.[step - Math.floor(60 / r.res.dt)] ?? 0;
    const wait = pb.cap[d] ? q / pb.cap[d] : 0;
    out[d] = { cls: (q > 0.5 ? level(wait) : "idle") + sel, text: `누적 ${num(n)}명`, n, q, recent: n-prior, r: 12 + Math.min(70, Math.sqrt(q) * 3.2) };
  }
  return out;
}
// 흐름 그림의 길 목록: 선 구성(데이터·플로어 배치·닫은 문)이 같으면 다시 쓰고, 다르면 새로 만든다
function flowFieldFor(sc, keys) {
  keys.sort();
  const floor = sc["플로어"] ?? {};
  const thrust = sc["플로어_무대"] ?? null;
  const id = `${JSON.stringify(floor)}#${thrust}#${keys.join(";")}`;
  if (!state.flowFields.has(id)) {
    if (state.flowFields.size >= 12) state.flowFields.clear();
    state.flowFields.set(id, flowPaths(PLAN, { nodes: state.nodes, floor, thrust, passages: passagePaths(PLAN, state.params.floor_passages) }, keys));
  }
  return state.flowFields.get(id);
}
// 지금 재생 시점의 선별 직전 60초 통과 인원
function linkRates() {
  const pb = state.pb, step = pb.step - 1, back = step - Math.floor(60 / state.last.res.dt);
  const rates = {};
  for (const [k, cum] of Object.entries(pb.cumLink)) rates[k] = (cum[step] ?? 0) - (cum[back] ?? 0);
  return rates;
}
function prepareFlowMap() {
  $("plan").innerHTML = planImage() + `<g id="plan-upper"></g><g id="plan-floor"></g><foreignObject id="flow-layer" width="${PLAN.w}" height="${PLAN.h}" pointer-events="none"><div xmlns="http://www.w3.org/1999/xhtml" id="flow-stack"><canvas id="flow-surface" aria-hidden="true"></canvas><canvas id="flow-particles" aria-hidden="true"></canvas></div></foreignObject><g id="plan-chips"></g>`;
  state.paintParticles = drawCrowdOn($("flow-particles"), PLAN);
  state.paintFlow = drawFlowOn($("flow-surface"), PLAN);
  $("flow-ramp").style.backgroundImage = `linear-gradient(90deg, ${FLOW_SCALE.map(s => `rgb(${s.rgb.join(",")})`).join(",")})`;
  $("flow-ticks").innerHTML = FLOW_SCALE.map((s, i) => `<span>${s.value}${i === FLOW_SCALE.length - 1 ? "+" : ""}</span>`).join("");
}
function drawPlan() {
  const states = doorStates();
  const phone = PHONE?.matches;
  const showFlow = $("show-flow").checked && !!state.paintFlow;
  const elapsed = state.pb.step * state.last.res.dt;
  // 재생이 끝나면(모두 퇴장) 흐름도 멈춘다. 마지막 1분의 통과량으로 계속 흐르지 않게 한다
  const done = state.pb.step >= state.pb.n;
  const rates = showFlow && !done ? linkRates() : {};
  $("plan").setAttribute("viewBox", phone ? PLAN_VIEW_LARGE : PLAN.view);
  $("plan").classList.toggle("editable", state.view === "현재");
  const chips = $("plan-chips");
  (chips ?? $("plan")).innerHTML = planMarkup((d) => states[d] ?? { cls: "open" }, { sub: true, size: phone ? "large" : "normal", floor: !chips, sc: state.last.sc });
  if ($("plan-floor")) $("plan-floor").innerHTML = floorMarkup(state.last.sc); // 흐름을 꺼도 플로어 구조는 보인다
  if ($("plan-upper")) $("plan-upper").innerHTML = upperMarkup(state.last.sc); // 3층 객석(2층 평면도에는 없어 겹쳐 그림)
  if (state.paintFlow) {
    $("flow-layer").style.display = showFlow ? "" : "none";
    // 움직임을 줄인 환경에서는 입자 대신 띠와 화살촉으로 그린다
    if (showFlow) state.paintFlow(state.pb.field, rates, elapsed, { soft: !REDUCED });
    $("flow-particles").style.display = REDUCED ? "none" : "";
  }
  $("flow-key").hidden = !showFlow;
  if (showFlow) {
    const total = Object.values(states).reduce((sum, s) => sum + (s.recent ?? 0), 0);
    $("flow-total").textContent = done ? "모두 퇴장했습니다" : `직전 1분 전체 ${num(total)}명`;
    if ($("flow-readings").open) $("flow-values").textContent = Object.entries(states)
      .map(([d, s]) => `${d} ${s.cls.startsWith("shut") ? "폐쇄" : num(s.recent ?? 0) + "명"}`).join(" · ");
  }
  state.pb.rates = rates;
  // 지금 사람이 나오고 있는 좌석 구역(모델의 구역별 출발량)이 공간 흐름의 샘이 된다
  state.pb.sources = showFlow ? [...sourceRates(state.pb.field, rates).values()].filter((s) => s.rate >= MIN_RATE) : [];
  // 혼잡: 계산 모델에서 지금(이 분) 줄이 선 곳과 기다리는 인원
  const minute = Math.max(1, Math.ceil(elapsed / 60)), queues = {};
  if (showFlow && state.pb.step < state.pb.n) for (const [k, arr] of Object.entries(state.pb.qMin)) if (arr[minute] > 0) queues[k.replace("→", "|")] = arr[minute];
  const jams = jamSpots(state.pb.field, queues);
  if (showFlow) drawJamsOn($("flow-surface"), jams);
  $("flow-jams").textContent = !showFlow ? "" : jams.length
    ? `지금 줄이 선 곳 ${jams.length}곳 · 가장 긴 줄 ${num(jams.at(-1).people)}명`
    : "지금 줄이 선 곳 없음 (계산 모델 기준)";
  state.v3?.update(states, showFlow, { paths: state.pb.field, rates, elapsed, reduced: REDUCED, jams });
  if (showFlow && !REDUCED) startFlowAnimation();
}
$("show-flow").addEventListener("change", drawPlan);

// 흐름 입자: 재생을 멈춰도 그 시점의 통과량대로 계속 흐른다. 결과 화면이 보일 때만 움직인다.
// 재생 중에는 입자의 시간도 재생 속도에 맞춰 빨리 돌린다: 입자가 모델의 보행 속도로 걸어, 재생이 끝날 때 문으로 다 나가 있게 한다.
// 재생이 끝난 뒤 아직 걷고 있는 입자도 같은 빠르기로 문까지 걸어 나간다(중간에 사라지지 않음).
const PLAY_RATE = 120; // 재생 속도: 실제 1초에 모델 시간 몇 초가 흐르는지
const flowLapse = () => (PLAY_RATE * Number(state.params_used?.speed_mps?.["평지"] ?? 1) * PX_PER_M) / SPEED;
let flowFrame = 0, flowClock = 0;
function flowTick(now) {
  flowFrame = 0;
  const pb = state.pb;
  if (!pb || REDUCED || document.hidden || !$("tab-result").classList.contains("active") || !$("show-flow").checked) return;
  const dt = Math.min(.05, Math.max(0, (now - flowClock) / 1000));
  flowClock = now;
  pb.crowd ??= crowdFor(state.last);
  const done = pb.step >= pb.n;
  // 멈춰 있으면 천천히(그 시점의 흐름을 보여 줌), 재생 중이거나 끝난 뒤 남은 입자를 내보낼 때는 모델 시간에 맞춰 빠르게
  for (let left = dt * (pb.playing || done ? flowLapse() : 1); left > 1e-9; left -= MAX_STEP_S) pb.crowd.step(done ? [] : pb.sources ?? [], Math.min(left, MAX_STEP_S));
  if ($("view3d").hidden) state.paintParticles?.(pb.crowd);
  else state.v3?.drawCrowd(pb.crowd);
  flowFrame = requestAnimationFrame(flowTick);
}
// 공간(벽·열린 곳·출구)은 닫은 문과 플로어 출구 구성이 같으면 다시 쓴다. 사람 입자는 재생을 새로 만들 때마다 새로 시작
function crowdFor(r) {
  const closed = [...(r.sc["닫는_문"] ?? [])].sort(), floorExits = r.sc["플로어_출구"] ?? null;
  const floor = r.sc["플로어"] ?? null, thrust = r.sc["플로어_무대"] ?? null;
  const id = `${$("dataset").value}|${closed.join(",")}|${floorExits?.join(",") ?? "*"}|${JSON.stringify(floor)}|${thrust}`;
  // 평면도 격자(객석·통로)와 플로어 구조물(무대·블록)을 벽과 길로 쓴다. 격자는 실제 데이터의 평면도에만 맞는다
  const mask = $("dataset").value === "real" ? state.planMask : null;
  if (!state.flowFields.has(id)) state.flowFields.set(id, makeSpace(PLAN, state.nodes, { closed: new Set(closed), floorExits, mask, layout: floorLayout(PLAN, floor, thrust), passages: passagePaths(PLAN, state.params.floor_passages) }));
  // 입자가 계산 모델의 경로(나갈 문, 구역별 출구 배정, 플로어 관객의 둘레 계단실)를 따르게 한다. 객석 관객은 그 문까지 가장 짧은 길로 감
  return makeCrowd(state.flowFields.get(id), 6000, r.res.routes, { routesBy: r.res.routesBy, zoneGate: r.res.zoneGate, destShare: r.res.destShare });
}
function startFlowAnimation() {
  if (flowFrame) return;
  flowClock = performance.now();
  flowFrame = requestAnimationFrame(flowTick);
}
document.addEventListener("visibilitychange", () => { if (!document.hidden && state.pb) drawPlan(); });
$("flow-readings").addEventListener("toggle", () => { if (state.pb && $("flow-readings").open) drawPlan(); });

// 평면도 ↔ 3D 전환. 3D 모듈과 모델(약 5MB)은 처음 누를 때만 불러옵니다.
document.querySelector(".view-toggle").addEventListener("click", async (e) => {
  const b = e.target.closest("[data-view]");
  if (!b) return;
  const want3d = b.dataset.view === "3d";
  document.querySelectorAll(".view-toggle button").forEach((x) => { x.classList.toggle("on", x === b); x.setAttribute("aria-pressed", String(x === b)); });
  $("view3d").hidden = !want3d;
  $("plan").style.display = want3d ? "none" : "";
  if (!want3d) { state.v3?.stop(); return; }
  if (state.v3) { state.v3.start(); drawPlan(); return; }
  if (state.v3Loading) return;
  state.v3Loading = true;
  try {
    const { mount } = await import("./view3d.js");
    state.v3 = await mount($("view3d"), PLAN, (f) => ($("v3-status").textContent = `3D 모델을 불러오는 중입니다 ${Math.round(f * 100)}%`));
    $("v3-status").hidden = true;
    drawPlan();
    if ($("view3d").hidden) state.v3.stop();
  } catch (err) {
    console.error(err);
    $("v3-status").innerHTML = `이 기기에서는 3D를 띄울 수 없습니다. 평면도로 보세요.<br><small>${esc(String(err?.message ?? err).slice(0, 120))}</small>`;
  } finally {
    state.v3Loading = false;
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
  // 닫힌 문은 막대를 그리지 않고 아래 한 줄로 적는다(1층 문 7곳이 '0.0% 폐쇄' 막대로 자리를 차지하지 않게)
  const shutDoors = doors.filter((d) => closed.has(d));
  $("door-shut").hidden = !shutDoors.length;
  $("door-shut").textContent = shutDoors.length ? `닫힌 문 ${shutDoors.length}곳: ${doorRuns(shutDoors)} (이 조건에서는 이용하지 않음)` : "";
  $("door-bars").innerHTML = doors.filter((d) => !closed.has(d))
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
  if (!state.outside) return;
  const dests = state.last?.dests ?? state.outside.destinations;
  $("restore-shares").hidden = !state.modeOverrides.has(state.last?.mixKey);
  const gateList = state.outside.게이트 ?? [];
  $("dest-inputs").tHead.innerHTML = `<tr><th rowspan="2">목적지</th><th rowspan="2">비율(%)</th><th colspan="${gateList.length}">게이트에서 도보(분)</th></tr><tr>${gateList.map((g) => `<th>${esc(g)}</th>`).join("")}</tr>`;
  $("dest-inputs").tBodies[0].innerHTML = dests
    .map((d, i) => `<tr title="${esc(d.도보_근거 ?? "")}"><td>${esc(d.id)}</td><td><input type="number" min="0" step="any" data-i="${i}" data-k="비율" value="${Number(d.비율.toFixed(2))}" aria-label="${esc(d.id)} 비율(%)"></td>${(state.outside.게이트 ?? []).map((g) => `<td><input type="number" min="0" step="1" data-i="${i}" data-g="${g}" value="${d.도보_분_게이트?.[g] ?? d.도보_분}" aria-label="${esc(d.id)} ${esc(g)}에서 도보(분)"></td>`).join("")}</tr>`)
    .join("");
}
function refreshRoutes() {
  if (!state.runs) return;
  for (const [name, item] of Object.entries(state.runs)) state.runs[name] = run(name, item.sc, item.params);
  state.range = null;
  state.rangePending = state.params_used;
  selectScenario(state.view);
  renderCompare();
  renderReport();
}
$("dest-inputs").addEventListener("change", (e) => {
  const el = e.target;
  const item = state.last, dest = item?.dests[Number(el.dataset.i)];
  if (!dest) return;
  const value = el.valueAsNumber;
  if (!Number.isFinite(value) || value < 0) { fillDestInputs(); return; }
  if (el.dataset.g) {
    const original = state.outside.destinations.find((d) => d.id === dest.id);
    original.도보_분_게이트[el.dataset.g] = value;
  } else if (el.dataset.k === "비율") {
    const shares = new Map(item.dests.map((d) => [d.id, d.비율]));
    shares.set(dest.id, value);
    if (![...shares.values()].some((v) => v > 0)) { fillDestInputs(); return; }
    state.modeOverrides.set(item.mixKey, shares);
  } else return;
  refreshRoutes();
});
$("restore-shares").addEventListener("click", () => {
  state.modeOverrides.delete(state.last.mixKey);
  refreshRoutes();
});
function setConcertSession(item, day) {
  if (!item?.sessions.some(show => show.day === day) || item.show.day === day) return;
  state.sessionByArtist[item.show.artist] = day;
  state.runs[item.name] = run(item.name, item.sc, item.params);
  if (state.view === item.name) selectScenario(item.name);
  renderCompare();
  renderReport();
}
$("gate-session").addEventListener("change", e => setConcertSession(state.last, e.target.value));
function renderParkingRanks() {
  const panel = $("parking-split"), item = state.last;
  if (!panel.open || panel.hidden || !item || !state.realDoors) return;
  const active = item.sc.정체_모델.문밖_가중;
  const choice = $("parking-weight").value;
  const weight = choice === "active" ? active : Number(choice);
  const reverse = $("parking-access").value === "reverse";
  const map = state.outside.문_게이트;
  const p4 = $("parking-p4").valueAsNumber, p6 = $("parking-p6").valueAsNumber;
  const valid = Number.isFinite(p4) && Number.isFinite(p6) && Math.min(p4,p6) >= 0 && p4+p6 <= 100;
  const cases = valid ? [...PARKING_CASES, { label: "직접 배분", amounts: [p4, 100-p4-p6, p6] }] : PARKING_CASES;
  $("parking-remainder").textContent = valid ? "나머지 P5 " + Number((100-p4-p6).toFixed(1)) + "%" : "P4와 P6의 합을 0~100%로 입력하세요.";
  const cacheKey = [weight, reverse, valid ? p4 : "", valid ? p6 : ""].join("/");
  if (item.parkingRanks?.key !== cacheKey) {
    const rows = cases.map(({label, amounts}, index) => {
      const dests = splitParking(item.dests, amounts, reverse);
      const sc = routeScenario(item.sc, dests, map);
      sc.정체_모델.문밖_가중 = weight;
      const res = index === 0 && weight === active ? item.res : simulate(state.net, item.params, sc);
      const top = gateOrder(res.doorCounts, map, sc.닫는_문)[0];
      const total = Object.values(res.doorCounts).reduce((a, b) => a + b, 0);
      const sum = amounts.reduce((a, b) => a + b, 0);
      return { label, mix: amounts.map((n) => Number((100*n/sum).toFixed(1))+"%").join(" / "),
        lead: top?.gates.join(" · ") ?? "통과 없음", share: top && total ? (100*top.count/total).toFixed(1)+"%" : "—" };
    });
    item.parkingRanks = {key: cacheKey, rows};
  }
  const rows = item.parkingRanks.rows;
  const same = rows.slice(1).filter((r) => r.lead === rows[0].lead).length;
  $("parking-verdict").textContent = "거리 가중치 " + Math.round(100*weight) + "%에서 비교 배분 " + (rows.length-1) + "개 중 " +
    same + "개가 기존 P5 경로와 같은 1위(" + rows[0].lead + ")입니다.";
  $("parking-ranks").innerHTML = rows.map((r) => "<tr><th scope=\"row\">" + esc(r.label) +
    "</th><td>" + esc(r.mix) + "</td><td>" + esc(r.lead) + "</td><td>" + esc(r.share) + "</td></tr>").join("");
}
$("parking-split").addEventListener("toggle", renderParkingRanks);
$("parking-weight").addEventListener("change", renderParkingRanks);
$("parking-access").addEventListener("change", renderParkingRanks);
$("parking-p4").addEventListener("input", renderParkingRanks);
$("parking-p6").addEventListener("input", renderParkingRanks);

function renderGateRank(item) {
  const panel = $("station-gates");
  panel.hidden = !state.realDoors || !state.outside;
  if (panel.hidden) return;
  const map = state.outside.문_게이트;
  const order = gateOrder(item.res.doorCounts, map, item.sc.닫는_문);
  const lead = order[0]?.gates.join(" · ") ?? "통과 인원 없음";
  $("gate-top").textContent = lead;
  const enabled = Boolean(item.sc.정체_모델?.목적지?.length);
  $("parking-split").hidden = !enabled || !order.length;
  renderParkingRanks();
  $("gate-session-label").hidden = !item.sessions.length;
  if (item.sessions.length) {
    $("gate-session").replaceChildren(...item.sessions.map((v) => new Option(v.day, v.day)));
    $("gate-session").value = item.show.day;
  }
  $("gate-weights").hidden = !enabled || !order.length;
  if (!enabled) {
    $("gate-mix").textContent = "이 비교 조건은 건물 안 경로로 출구를 정합니다.";
    $("gate-stability").textContent = "공연별 역 비중과 거리 가중치 비교는 ‘내 조건’ 또는 공연의 ‘정체 모델’에서 확인하세요.";
    return;
  }
  const total = item.dests.reduce((sum, d) => sum + d.비율, 0);
  const rail = 100 * item.dests.find((d) => d.id === STATION).비율 / total;
  const evidence = state.modeOverrides.has(item.mixKey) ? "직접 입력" : item.profile
    ? "이전 단독 공연 " + item.profile.count + "회 · " + item.profile.tours + "개 투어" : "이전 참고 회차가 없어 기본 비중 사용";
  $("gate-mix").textContent = (item.show?.day ?? "") + " · 올림픽공원역 예상 이용 " + rail.toFixed(1) + "% · " + evidence;
  if (!order.length) { $("gate-stability").textContent = "통과 인원이 없어 순위를 계산할 수 없습니다."; return; }
  function draw() {
    const stable = item.ranks.every((r) => r.order[0]?.gates.join(" · ") === lead);
    $("gate-stability").textContent = stable
      ? "시험한 거리 가중치 " + item.ranks.length + "개 모두에서 " + lead + "이 1위입니다."
      : "문 밖 거리 가중치에 따라 1위 출구가 달라집니다.";
    $("gate-ranks").innerHTML = item.ranks.map(({weight, order, total}) => {
      const names = order.map((g) => g.gates.join(" = ")).join(" › ");
      return '<tr><th scope="row">' + Math.round(weight*100) + '%' + (weight === item.sc.정체_모델.문밖_가중 ? " (적용값)" : "") +
        '</th><td>' + esc(names || "통과 없음") + '</td><td>' + (total ? (order[0].count/total*100).toFixed(1)+"%" : "—") + '</td></tr>';
    }).join("");
  }
  if (item.ranks) { draw(); return; }
  $("gate-ranks").replaceChildren();
  $("gate-stability").textContent = "같은 좌석·개방 출구 조건에서 거리 가중치를 비교하고 있습니다.";
  setTimeout(() => {
    if (state.last !== item) return;
    const active = item.sc.정체_모델.문밖_가중;
    const weights = [...new Set([...WEIGHTS, active])].sort((a,b) => a-b);
    item.ranks = weights.map((weight) => {
      const res = weight === active ? item.res : simulate(state.net, item.params,
        { ...item.sc, 정체_모델: { ...item.sc.정체_모델, 문밖_가중: weight } });
      return { weight, order: gateOrder(res.doorCounts, map, item.sc.닫는_문),
        total: Object.values(res.doorCounts).reduce((sum,n) => sum+n, 0) };
    });
    draw();
  }, 0);
}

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
  bins.forEach((m, i) => { if (i % Math.max(2, Math.ceil(nb / 12)) === 0) svg += `<text x="${x(i)}" y="${H - 8}" class="axis" text-anchor="middle">${m}분</text>`; });
  curves.forEach((r, k) => {
    const pts = r.series.map((v, i) => `${x(i).toFixed(1)},${y(v).toFixed(1)}`).join(" ");
    svg += `<polyline points="${pts}" fill="none" stroke="${DEST_COLORS[k % DEST_COLORS.length]}" stroke-width="${k === 0 ? 3 : 2}" stroke-dasharray="${DEST_DASH(r.id ?? "")}" stroke-linejoin="round"/>`;
  });
  $(id).innerHTML = svg;
}

const timeBand = (r) => r.first == null ? "—" : `${r.first}~${r.last}분`;


function renderOutside() {
  if (!state.last || !state.outside) return;
  const flow = outsideFlow(state.last.res, state.last.dests, state.outside.binMin ?? 5, state.outside.문_게이트);
  state.lastOutside = flow;
  drawOutsideChart("outside-chart", flow.bins, flow.rows.map((r) => ({ ...r.arrival, id: r.id })));
  $("outside-caption").textContent = `${flow.binMin}분 동안 도착하는 인원, 가로축은 공연이 끝난 뒤 지난 시간`;
  $("outside-legend").innerHTML = flow.rows.map((r, k) => `<span><i class="ln${DEST_DASH(r.id) ? " dash" : ""}" style="${DEST_DASH(r.id) ? `border-top:2px dashed ${DEST_COLORS[k % DEST_COLORS.length]}` : `background:${DEST_COLORS[k % DEST_COLORS.length]}`}"></i>${esc(r.id)}</span>`).join("");
  $("outside-table").tBodies[0].innerHTML = flow.rows
    .map((r) => {
      const a = r.arrival;
      return `<tr><td>${esc(r.id)}</td><td>${num(a.total)}명</td><td>${timeBand(a)}</td><td>${peakBand(a)}</td><td>${num(a.peak)}명</td></tr>`;
    })
    .join("");
  const parking = flow.rows.filter((r) => r.vehicles);
  const forecasts = parking.flatMap((r) => [r.vehicles, { ...r.vehicles60, id: "보정 차량" }]);
  const n = Math.max(0, ...forecasts.map((r) => r.series.length));
  drawOutsideChart("parking-chart", Array.from({ length: n }, (_, i) => i * flow.binMin), forecasts);
  $("parking-summary").textContent = parking.map((r) => `${r.id} · 출차 약 ${num(r.vehicles.total)}대 · 기존 피크 ${peakBand(r.vehicles)} · +60분 보정 피크 ${peakBand(r.vehicles60)} · 피크 5분당 ${num(r.vehicles.peak)}대 · 최대 대기 ${num(r.maxQueueCars)}대`).join(" / ");
}

// ---------------------------------------------------------------- ③ 비교
function renderProfilePanel() {
  const panel = $("departure-profiles");
  const available = !!state.runs.R1120C;
  panel.hidden = !available;
  $("open-profile-check").hidden = !available;
  if (!available) return;
  renderExitChart($("compare-exits"), referenceSeries());
  const data = state.profileCheck;
  if (!data) {
    panel.querySelector(".profile-verdict").textContent = "회차별 검증 자료를 불러오지 못했습니다.";
    return;
  }
  showObservation(panel, data, state.obsDay ?? 0);
  const line = (label, a, b, choice) => `<tr><th scope="row">${label}</th><td>${a.toFixed(2)}</td><td>${b.toFixed(2)}</td><td>${PROFILE_NAMES[choice] ?? "동률"}</td></tr>`;
  const {days,mean_mae_pp: avg} = data;
  panel.querySelector(".profile-scores tbody").innerHTML = days.map((d) =>
    line(d.date.slice(5).replace("-","/"), d.errors.uniform.mae_pp, d.errors.centered.mae_pp, d.winner)
  ).join("") + line("두 회차 평균",avg.uniform,avg.centered,avg.uniform === avg.centered ? "tie" : avg.uniform < avg.centered ? "uniform" : "centered");
  const matched = days.filter((d) => d.selection_transferred).length;
  panel.querySelector(".profile-verdict").textContent = `한 회차에서 오차가 작았던 조건이 다른 회차에서도 우세했던 경우는 ${days.length}회 중 ${matched}회입니다.`;
  const sensitive = days.filter((d) => new Set(Object.values(d.shift_winners)).size > 1);
  panel.querySelector(".profile-limit").textContent = (sensitive.length ? `${sensitive.map((d) => d.date.slice(5).replace("-","/")).join("·")}에는 종료 시각 추정 범위 안에서 순위가 바뀝니다. ` : "") +
    "0~38분은 두 회차로 이미 보정한 범위입니다. 공원 전체 순감소에는 다른 방문객의 유입·유출도 포함됩니다.";
}

function openProfileComparison() {
  if (!$("departure-profiles").hidden) {
    revealSection("departure-profiles");
  }
}

$("open-profile-check").addEventListener("click", openProfileComparison);
$("departure-profiles").addEventListener("click", (e) => {
  const date = e.target.closest("[data-obs-day]");
  if (date && state.profileCheck) {
    state.obsDay = Number(date.dataset.obsDay);
    showObservation($("departure-profiles"), state.profileCheck, state.obsDay);
  }
  const play = e.target.closest("[data-profile-play]");
  if (play) {
    showTab("result");
    selectScenario(play.dataset.profilePlay);
    if (!REDUCED && !state.pb.playing && (state.pb.step === 0 || state.pb.step === state.pb.n)) startPlayback();
  }
});

// 시나리오 설명이 길면(공연 배치 설명은 200자가 넘는다) 첫머리만 보이고 나머지는 접어 둔다
function descMarkup(text) {
  if (text.length <= 60) return `<small>${esc(text)}</small>`;
  const colon = text.indexOf(":");
  const head = colon > 0 && colon <= 32 ? text.slice(0, colon) : `${text.slice(0, 40)}…`;
  return `<details class="sc-desc"><summary>${esc(head)}</summary><small>${esc(text)}</small></details>`;
}
// 문 번호를 이어진 것끼리 묶어 적는다: [E-10, E-11, E-12, E-14] → 'E-10~E-12, E-14'
function doorRuns(list) {
  const nums = list.map((d) => Number(d.split("-")[1])).sort((a, b) => a - b), out = [];
  for (let i = 0; i < nums.length; i++) {
    let j = i;
    while (j + 1 < nums.length && nums[j + 1] === nums[j] + 1) j++;
    out.push(j > i ? `E-${nums[i]}~E-${nums[j]}` : `E-${nums[i]}`);
    i = j;
  }
  return out.join(", ");
}
let releaseContext = null;
let releaseWorker = null;
let releaseRequest = 0;
let releasePlayback = null;

function pauseReleasePlayback() {
  if (!releasePlayback) return;
  cancelAnimationFrame(releasePlayback.raf);
  releasePlayback.raf = 0;
  $("replay-play").textContent = "동시 재생";
}

function drawReleaseFrame() {
  if (!releasePlayback) return;
  const seconds = Number($("replay-time").value);
  const selected = $("replay-follow").value;
  const follow = selected === "half" ? "50%" : "100%";
  $("replay-clock").textContent = fmtWait(seconds);
  $("replay-time").setAttribute("aria-valuetext", "공연 종료 후 " + fmtWait(seconds));
  $("replay-right-title").textContent = "추천안 · " + follow + " 준수";
  const lengths = {};
  for (const [i, key] of ["baseline", selected].entries()) {
    const frame = releaseFrame(releasePlayback.runs[key], seconds);
    lengths[key] = frame.longest;
    const {canvas, paint, stats} = releasePlayback.maps[i];
    const field = releasePlayback.fields[key];
    paint(field, frame.rates, seconds);
    drawJamsOn(canvas, jamSpots(field, frame.queues));
    stats.textContent = `현재 최장 줄 ${num(frame.longest)}명 · 누적 퇴장 ${num(frame.out)}명`;
  }
  const change = diff => diff ? `${num(Math.abs(diff))}명 ${diff < 0 ? "감소" : "증가"}` : "변화 없음";
  let difference = `같은 시각의 최장 줄 · 기본 대비 ${change(lengths[selected] - lengths.baseline)}`;
  if (selected === "half") {
    const full = releasePlayback.runs.full;
    const i = Math.floor(seconds / full.dt) - 1;
    const fullLength = Math.round(Math.max(0, ...Object.values(full.queues).map(q => q[i] ?? 0)));
    difference += ` · 100% 준수 대비 ${change(lengths.half - fullLength)}`;
  }
  $("replay-difference").textContent = difference;
  setExitCursor($("replay-exits"), seconds);
}

function displayReleasePlayback(runs) {
  const panel = $("release-comparison");
  const {sc, show} = releaseContext.run;
  $("release-comparison-title").textContent = show?.artist
    ? `${show.artist} ${show.day.slice(5).replace("-", "/")} · 기본 운영과 추천안 비교`
    : "기본 운영과 추천안 비교";
  const fields = {};
  for (const [key, run] of Object.entries(runs)) fields[key] = flowFieldFor(sc, Object.keys(run.passed));
  const background = planImage() + upperMarkup(sc) + floorMarkup(sc);
  const maps = [...panel.querySelectorAll(".release-pair article")].map(card => {
    const svg = card.querySelector("svg"), canvas = card.querySelector("canvas");
    svg.setAttribute("viewBox", `0 0 ${PLAN.w} ${PLAN.h}`);
    svg.innerHTML = background;
    return {canvas, paint: drawFlowOn(canvas, PLAN), stats: card.querySelector(".replay-stats")};
  });
  releasePlayback = {runs, fields, maps, raf: 0};
  const slider = $("replay-time");
  slider.step = runs.baseline.dt;
  slider.max = Math.max(runs.baseline.finish, runs.full.finish, runs.half.finish);
  slider.value = runs.baseline.peakAt;
  renderExitChart($("replay-exits"), [
    {name: "기본 운영", profile: "replay-base", bins: runs.baseline.bins},
    {name: "추천 50%", profile: "replay-half", bins: runs.half.bins},
    {name: "추천 100%", profile: "replay-full", bins: runs.full.bins},
  ], {from: 2, to: 1, label: "50% − 100%"});
  $("release-status").textContent = "";
  panel.hidden = false;
  drawReleaseFrame();
  if ($("plan-finder").open && $("tab-compare").classList.contains("active")) {
    $("release-comparison-title").focus({preventScroll: true});
    panel.scrollIntoView({block: "start"});
  }
}

$("replay-follow").addEventListener("change", () => { pauseReleasePlayback(); drawReleaseFrame(); });
$("replay-time").addEventListener("input", () => { pauseReleasePlayback(); drawReleaseFrame(); });
$("replay-play").addEventListener("click", () => {
  const pb = releasePlayback;
  if (!pb) return;
  if (pb.raf) { pauseReleasePlayback(); return; }
  const slider = $("replay-time"), end = Number(slider.max), dt = Number(slider.step);
  if (Number(slider.value) >= end) { slider.value = 0; drawReleaseFrame(); }
  const start = Number(slider.value), wallStart = performance.now();
  function tick(now) {
    const time = Math.min(end, start + Math.floor((now - wallStart) * 0.03 / dt) * dt);
    if (time !== Number(slider.value)) { slider.value = time; drawReleaseFrame(); }
    if (time >= end) pauseReleasePlayback();
    else pb.raf = requestAnimationFrame(tick);
  }
  $("replay-play").textContent = "일시정지";
  pb.raf = requestAnimationFrame(tick);
});
$("plan-finder").addEventListener("toggle", () => { if (!$("plan-finder").open) pauseReleasePlayback(); });
document.addEventListener("visibilitychange", () => { if (document.hidden) pauseReleasePlayback(); });

function clearReleaseResult() {
  releaseRequest++;
  pauseReleasePlayback();
  releasePlayback = null;
  $("release-comparison").hidden = true;
  $("release-progress").hidden = true;
  $("release-status").textContent = "";
  $("release-form").querySelector("button").disabled = false;
}
function setReleaseContext(run, mode, dt) {
  if (releaseContext?.run === run && releaseContext.mode === mode && releaseContext.dt === dt) return;
  releaseWorker?.terminate();
  releaseWorker = null;
  releaseContext = {run, mode, dt};
  clearReleaseResult();
  const profile = PROFILE_NAMES[run.sc.premove_profile ?? "uniform"];
  $("release-basis").textContent = `${profile} · ${mode} · ${dt}초 계산. 한 층은 시차 없이, 다른 층은 0~5분을 30초 간격으로 비교합니다. 시차 없는 기본 운영과 비교한 모델 예측입니다.`;
}

function displayRelease({baseline, active, best, half}, budget) {
  const change = (value, format, down, up) => value === 0 ? "변화 없음" : format(Math.abs(value)) + (value < 0 ? down : up);
  const queueChange = peak => change(peak - baseline.peak, n => num(n) + "명", " 감소", " 증가");
  const timeChange = t90 => change(t90 - baseline.t90, fmtWait, " 단축", " 지연");
  if (!best) {
    const reason = baseline.peak === 0 ? "기본 운영의 최대 대기 인원이 0명입니다." :
      `허용 지연 안에서 최대 대기 ${num(baseline.peak)}명을 줄이는 조합이 없습니다.`;
    $("release-status").textContent = `기본 운영 유지 · 층별 시차 없음. ${reason} 50% 준수에서도 결과는 같습니다.`;
    return;
  }
  $("release-plan").textContent = best.minutes.map((n, i) => active[i] ? ["플로어", "2층", "3층"][i] + " " + n + "분" : "").filter(Boolean).join(" · ");
  const compared = [half, best];
  const rows = [
    ["전체 퇴장 중 최장 줄", num(baseline.peak) + "명", ...compared.map(r => `${num(r.peak)}명 (${queueChange(r.peak)})`)],
    ["90% 퇴장까지", fmtWait(baseline.t90), ...compared.map(r => {
      const over = r.t90 - baseline.t90 > budget ? " · 허용 지연 초과" : "";
      return `${fmtWait(r.t90)} (${timeChange(r.t90)}${over})`;
    })],
  ];
  $("release-summary-rows").replaceChildren(...rows.map(([label, ...values]) => {
    const row = document.createElement("tr");
    const header = document.createElement("th");
    header.scope = "row";
    header.textContent = label;
    row.append(header);
    for (const value of values) row.insertCell().textContent = value;
    return row;
  }));
  $("release-status").textContent = "";
}
$("release-budget").addEventListener("input", clearReleaseResult);
$("release-form").addEventListener("submit", event => {
  event.preventDefault();
  if (!releaseContext) return;
  clearReleaseResult();
  const budget = $("release-budget").valueAsNumber * 60;
  if (!Number.isFinite(budget) || budget < 0) {
    $("release-budget").setCustomValidity("허용 지연을 0분 이상의 숫자로 입력하세요.");
    $("release-budget").reportValidity();
    $("release-budget").setCustomValidity("");
    return;
  }
  const id = releaseRequest;
  const status = $("release-status");
  const progress = $("release-progress");
  const submit = $("release-form").querySelector("button");
  const fail = message => {
    submit.disabled = false;
    progress.hidden = true;
    status.textContent = message;
  };
  status.textContent = "층별 시차를 비교하고 있습니다.";
  submit.disabled = true;
  try {
    const first = !releaseWorker;
    releaseWorker ??= new Worker(new URL("./release-worker.js?v=release-compare-direct", import.meta.url), {type: "module"});
    const worker = releaseWorker;
    worker.onmessage = ({data}) => {
      if (worker !== releaseWorker || data.id !== releaseRequest) return;
      if (data.error) return fail(data.error);
      if (data.preparingReplay) {
        progress.hidden = true;
        status.textContent = "추천 시차를 적용해 기본 운영과 비교하고 있습니다.";
        return;
      }
      if (!data.result) {
        progress.max = data.total;
        progress.value = data.done;
        progress.hidden = false;
        return;
      }
      progress.hidden = true;
      submit.disabled = false;
      displayRelease(data.result, budget);
      if (data.replay) displayReleasePlayback(data.replay);
    };
    worker.onerror = () => {
      if (worker !== releaseWorker) return;
      worker.terminate();
      releaseWorker = null;
      if (id === releaseRequest) fail("운영안 계산을 시작하지 못했습니다. 다시 시도해 주세요.");
    };
    const {run, mode, dt} = releaseContext;
    const context = first ? {net: state.net, params: {...run.params, dt_s: dt}, scenario: {...run.sc, 시차_방식: mode}} : null;
    worker.postMessage({id, context, budget});
  } catch (error) {
    releaseWorker?.terminate();
    releaseWorker = null;
    fail(error.message);
  }
});

for (const id of ["venue-scenario", "compare-release", "compare-dt", "curve-follow"]) $(id).addEventListener("change", renderVenuePlans);
function renderVenuePlans() {
  const select = $("venue-scenario");
  const labels = {"현재": "입력한 공연", R1120: "로이킴 · 좌석 출발 0~38분", J1120: "로이킴 · 정체 모델", R1127: "조용필 · 좌석 출발 0~38분", J1127: "조용필 · 정체 모델"};
  const options = Object.keys(labels).filter(key => state.runs[key]);
  if (select.options.length !== options.length) select.replaceChildren(...options.map(k => new Option(labels[k], k)));
  const current = state.runs[select.value] ?? state.runs["현재"];
  $("venue-session-label").hidden = current.sessions.length < 2;
  if (current.sessions.length) {
    $("venue-session").replaceChildren(...current.sessions.map(show => new Option(show.day, show.day)));
    $("venue-session").value = current.show.day;
  }
  const sc = current.sc;
  const defaults = {R1120: {"Z2-": 1, "Z3-": 1.5}, J1120: {"Z2-": 1, "Z3-": 1.5},
                    R1127: {"Z2-": 0.5, "Z3-": 3.5}, J1127: {"Z2-": 0.5, "Z3-": 3.5}};
  const delays = sc.구역_출발_지연_분 ?? sc.입력시차 ?? defaults[select.value] ?? {};
  const mode = $("compare-release").value || sc.시차_방식 || "개별지연";
  const dt = Number($("compare-dt").value) || current.params.dt_s;
  setReleaseContext(current, mode, dt);
  const key = mode + "/" + dt;
  current.venuePairs ??= new Map();
  if (!current.venuePairs.has(key)) {
    current.venuePairs.set(key, comparePlans(state.net, {...current.params, dt_s: dt}, {...sc, 시차_방식: mode}, delays));
  }
  const {rows, baselineCurves} = current.venuePairs.get(key);
  const follow = $("curve-follow").value;
  const curves = follow ? rows.filter(r => r.follow === Number(follow)).map(r => ({
    profile: r.profile, name: PROFILE_NAMES[r.profile], bins: r.bins,
  })) : baselineCurves;
  renderExitChart($("venue-curves"), curves);
  const end = sc.예정종료_KST;
  const clock = (t) => new Date(Date.parse(end + "Z") + t * 1000).toISOString().slice(5, 19).replace("T", " ");
  const delayText = Object.entries(delays).filter(([,n]) => n > 0)
    .map(([zone, n]) => (zone === "Z1-" ? "플로어" : zone[1] + "층") + " " + n + "분").join(" · ") || "시차 없음";
  $("venue-context").textContent = [sc.공연명 || labels[select.value], end ? "예정 종료 " + end.replace("T", " ") + " KST" : "", num(current.res.total) + "명", delayText, mode, dt + "초 계산"].filter(Boolean).join(" · ");
  const improved = rows.filter(r => r.delta[0] < 0).length;
  const worse = rows.filter(r => r.delta[0] > 0).length;
  const delay = Math.max(0, ...rows.map(r => r.delta[3]));
  $("venue-verdict").textContent = improved || worse
    ? `최대 줄 감소 ${improved}/${rows.length}조건 · 증가 ${worse}/${rows.length}조건 · 90% 통과 지연 최대 ${fmtWait(delay)}`
    : `최대 줄 변화 없음 · 90% 통과 지연 최대 ${fmtWait(delay)}`;
  $("venue-rows").innerHTML = rows.map(r => "<tr><th>" + (r.profile === "uniform" ? "균등" : "중간 집중") + "</th><td>" + Math.round(r.follow*100) + "%</td>" +
    r.before.map((n,i) => {
      const fmt = i === 0 ? v => num(v) + "명" : fmtWait;
      const timing = i === 3 && end ? "<br><small>" + clock(n) + " → " + clock(r.after[i]) + " KST</small>" : "";
      return "<td>" + fmt(n) + " → " + fmt(r.after[i]) + timing + "</td>";
    }).join("") + "</tr>").join("");
}

function renderCompare() {
  renderVenuePlans();
  const runs = state.runs, base = runs.S0;
  // 좁은 화면에서는 행을 카드처럼 그린다(style.css). 표의 뜻이 보조 기술에 그대로 전달되도록 역할을 적어 둔다
  const table = $("compare");
  table.setAttribute("role", "table");
  [table.tHead, table.tBodies[0]].forEach((part) => part.setAttribute("role", "rowgroup"));
  table.tHead.rows[0].setAttribute("role", "row");
  [...table.tHead.rows[0].cells].forEach((c) => c.setAttribute("role", "columnheader"));
  if (!runs[state.ab.A]) state.ab.A = "S0";
  if (!runs[state.ab.B]) state.ab.B = "현재";
  $("compare").tBodies[0].innerHTML = Object.values(runs)
    .map((r) => {
      const d = r.res.finishS - base.res.finishS;
      const change = r.name === "S0" ? "기준값" : `${d >= 0 ? "+" : "−"}${Math.abs(d / 60).toFixed(1)}분`;
      const pick = ["A", "B"].map((k) => `<button type="button" class="ab ${state.ab[k] === r.name ? "on" : ""}" data-ab="${k}" data-sc="${r.name}" aria-pressed="${state.ab[k] === r.name}">${k}</button>`).join("");
      const tag = r.name === "S0" ? ' <span class="tag">기준</span>' : "";
      const cell = (label, html, cls = "") => `<td role="cell" class="c-m ${cls}" data-label="${label}">${html}</td>`;
      return `<tr role="row" class="${state.ab.A === r.name || state.ab.B === r.name ? "picked" : ""}"><td role="cell" class="ab-cell">${pick}</td>`
        + `<td role="cell" class="c-name"><b>${scTitle(r.name)}</b>${tag}${descMarkup(r.sc["설명"] ?? "")}</td><td role="cell" class="c-cond">${esc(condText(r.sc))}</td>`
        + cell("전원 퇴장", fmtMin(r.res.finishS)) + cell("90% 퇴장", fmtMin(r.res.t90S))
        + cell("최대 대기", `<i class="dot ${level(r.maxW)}"></i>${fmtWait(r.maxW)}`) + cell("최대 줄", `${num(r.maxQ)}명`)
        + cell("기본 운영 대비", change, d > 0 && r.name !== "S0" ? "worse" : "") + `</tr>`;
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
    planMarkup((d) => ({ cls: closed.has(d) ? "shut" : level(r.res.maxWait[`${d}→${OUT}`] ?? 0) }), { size: "large", sc: r.sc }) + "</svg>";
}

// 지표를 화면에 보이는 값으로 맞추고(shown) 글자로 쓰는(text) 방법: 분은 소수 첫째 자리, 대기는 '3분 18초', 인원은 정수
const SHOW_MIN = [(s) => Math.round(s / 6) / 10, (v) => `${v.toFixed(1)}분`];
const SHOW_WAIT = [(s) => Math.round(s), (v) => fmtWait(v)];
const SHOW_PEOPLE = [(n) => Math.round(n), (v) => `${num(v)}명`];
function renderAB() {
  const A = state.runs[state.ab.A], B = state.runs[state.ab.B];
  const panel = (k, r) => `<h3><i class="letter">${k}</i>${scTitle(r.name)}</h3>${miniPlan(r)}<div class="grid2 mini"><div class="cell"><span>전원 퇴장</span><b>${fmtMin(r.res.finishS)}</b></div><div class="cell"><span>최대 대기</span><b>${fmtWait(r.maxW)}</b></div></div>`;
  $("ab-a").innerHTML = panel("A", A);
  $("ab-b").innerHTML = panel("B", B);
  const rows = [
    ["전원 퇴장 시간", A.res.finishS, B.res.finishS, SHOW_MIN],
    ["90% 퇴장 시간", A.res.t90S, B.res.t90S, SHOW_MIN],
    ["줄 지속 시간", A.res.queueDurationS, B.res.queueDurationS, SHOW_WAIT],
    ["최대 대기 시간", A.maxW, B.maxW, SHOW_WAIT],
    ["최대 대기 인원", A.maxQ, B.maxQ, SHOW_PEOPLE],
  ];
  $("ab-diff").innerHTML = `<h3>핵심 지표 차이</h3>` + rows
    .map(([t, a, b, [shown, text]]) => {
      const d = shown(b) - shown(a); // 화면에 보이는 값끼리 뺀다(반올림 전 값으로 빼면 198 − 48이 151로 나오는 일이 생김)
      return `<div class="diff-row"><span>${t}</span><p><b class="a">A ${text(shown(a))}</b> vs <b class="b">B ${text(shown(b))}</b></p><em class="${d > 0 ? "worse" : d < 0 ? "better" : ""}">차이 ${d > 0 ? "+" : d < 0 ? "−" : "±"}${text(Math.abs(d))}</em></div>`;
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
      $("range-note").textContent = `모든 경우를 합치면 ${Math.min(...all).toFixed(1)}분에서 ${Math.max(...all).toFixed(1)}분 사이입니다. 각 행은 같은 운영 조건에서 계산한 전원 퇴장 시간 범위입니다.`;
      state.range = { cols, results };
      renderReport();
      renderFollow(params);
      return;
    }
    const n = names[i++];
    const sc = state.runs[n].sc;
    const basis = state.runs[n].params;
    const vals = cols.map(([w, f]) => simulate(state.net, basis, { ...sc, 문_폭_m: w, 문_통과량: f }).finishS / 60);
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
  $("follow-note").textContent = `배정 안내를 따르는 비율이 0%일 때 가장 긴 줄은 ${num(rows[0].q)}명, 50%일 때는 ${num(half.q)}명입니다.`;
  $("follow").hidden = false;
}

// ---------------------------------------------------------------- ④ 보고서
function fillReportSelects() {
  const opts = Object.keys(state.runs).map((n) => `<option value="${n}">${scTitle(n)}</option>`).join("");
  const keep = [$("rep-base").value, $("rep-cmp").value];
  $("rep-base").innerHTML = opts;
  $("rep-cmp").innerHTML = opts;
  $("rep-base").value = state.runs[keep[0]] ? keep[0] : "S0";
  // 비교 대상을 직접 고른 적이 없으면: 지금 보고 있는 시나리오 → 내 조건 → 서쪽 게이트 폐쇄 가운데 기준과 결과가 다른 첫 번째.
  // (내 조건을 바꾸지 않은 채 열면 '기본 운영 vs 내 조건'이 되어 변화가 모두 ±0으로 나오던 것을 막는다)
  const base = state.runs[$("rep-base").value];
  const differs = (n) => state.runs[n] && n !== $("rep-base").value && !sameResult(state.runs[n], base);
  $("rep-cmp").value = state.repPicked && state.runs[keep[1]] ? keep[1] : [state.view, "현재", "S1"].find(differs) ?? "현재";
}
function sameResult(a, b) {
  return a.res.finishS === b.res.finishS && a.res.t90S === b.res.t90S && a.maxW === b.maxW && a.maxQ === b.maxQ && a.res.queueDurationS === b.res.queueDurationS;
}
$("rep-cmp").addEventListener("change", () => { state.repPicked = true; });
["rep-base", "rep-cmp"].forEach((id) => $(id).addEventListener("change", renderReport));

function renderReport() {
  if (!state.runs) return;
  const base = state.runs[$("rep-base").value] ?? state.runs.S0;
  const cmp = state.runs[$("rep-cmp").value] ?? state.last;
  const today = new Date().toLocaleDateString("sv-SE"); // 사용자 지역 날짜(YYYY-MM-DD)
  const label = (r) => scTitle(r.name);
  const top = cmp.summary["병목_상위5"];
  const kpi = kpiCards(cmp).map(([t, v, u]) => `<div class="cell"><span>${t}</span><b>${v}</b> ${u}</div>`).join("");
  const metric = (t, a, b, [shown, text]) => {
    const d = shown(b) - shown(a);
    return `<tr><td>${t}</td><td>${text(shown(a))}</td><td>${text(shown(b))}</td><td>${d > 0 ? "+" : d < 0 ? "−" : "±"}${text(Math.abs(d))}</td></tr>`;
  };
  const cmpTable = `<table class="tbl"><thead><tr><th>지표</th><th>${esc(label(base))}</th><th>${esc(label(cmp))}</th><th>변화</th></tr></thead><tbody>
    ${metric("전원 퇴장", base.res.finishS, cmp.res.finishS, SHOW_MIN)}
    ${metric("90% 퇴장", base.res.t90S, cmp.res.t90S, SHOW_MIN)}
    ${metric("줄 지속 시간", base.res.queueDurationS, cmp.res.queueDurationS, SHOW_WAIT)}
    ${metric("최대 대기", base.maxW, cmp.maxW, SHOW_WAIT)}
    ${metric("대기 인원", base.maxQ, cmp.maxQ, SHOW_PEOPLE)}</tbody></table>`;
  const d = (cmp.res.finishS - base.res.finishS) / 60;
  const rg = state.range?.results?.[cmp.name];
  const out = state.lastOutside && cmp === state.last ? state.lastOutside.rows.map((r) => {
    const arrival = `${r.id} 도착 ${num(r.arrival.total)}명(최대 ${peakBand(r.arrival)})`;
    return r.vehicles ? `${arrival}, 차량 출차 약 ${num(r.vehicles.total)}대(기존 피크 ${peakBand(r.vehicles)}, +60분 피크 ${peakBand(r.vehicles60)})` : arrival;
  }).join(" · ") : "현재 입력 기준으로만 계산";
  const p = cmp.params;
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
  if (!v?.공연?.length) { $("truth").hidden = true; return; }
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
  // 다른 공연 종료로 비교를 끊은 시각이 그래프(종료 후 90분) 안에 들어오는 회차만 따로 표시
  const isCut = (s) => !!s.비교_끝 && (new Date(s.비교_끝.slice(0, 16).replace(" ", "T")) - new Date(s.종료_시각.replace(" ", "T"))) / 60000 < 90;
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
      const cut = isCut(s) ? " cut" : ""; // 다른 공연이 늦게 끝나 그 전까지만 모은 회차는 점선(100% 기준이 달라 참고)
      svg += `<polyline points="${path(s.실측_곡선)}" class="t-obs${cut}"/>`;
      svg += s.실측_곡선.filter(([m]) => m <= maxT).map(([m, f]) => `<circle cx="${x(m).toFixed(1)}" cy="${y(f).toFixed(1)}" r="2.6" class="t-dot${cut}"/>`).join("");
    }
    // 범례 대신 선 옆에 바로 이름을 붙입니다
    svg += `<text x="${x(19.5)}" y="${y(0.93)}" class="t-lab-base">계산 · 모두 ${pre(v.기본_출발_분)} 안에 일어남</text>`;
    svg += `<text x="${x(33)}" y="${y(0.4)}" class="t-lab-fit">계산 · ${pre(v.보정_출발_분)}에 나눠 일어남</text>`;
    svg += `<text x="${x(46)}" y="${y(0.62)}" class="t-lab-obs">● 실측 ${list.map((s) => s.날짜).join("·")}</text>`;
    $("truth-chart").innerHTML = svg;
    const mark = (s, t) => (isCut(s) ? `(${t})` : t);
    const obs50 = list.map((s) => mark(s, s.실측["50%_빠진_분"])).join("·");
    const obs90 = list.map((s) => mark(s, s.실측["90%_빠진_분"])).join("·");
    const gap = list.map((s) => mark(s, Math.abs(s.보정["90%_빠진_분"] - s.실측["90%_빠진_분"]).toFixed(1))).join("·");
    const cuts = list.filter(isCut);
    const reused = name !== first; // 보정값은 첫 공연(로이킴)에서 정했고, 다른 공연에는 그대로 씁니다
    $("truth-sub").textContent = `${name} 공연(${list.map((s) => s.날짜).join("·")})이 끝난 뒤 올림픽공원 인구가 줄어든 모습을 5분마다 직접 모아, 계산과 겹쳐 봤습니다.`;
    $("truth-notes").innerHTML = `
      <div><dt>공원 전체 인구 순감소</dt><dd>각 회차의 기준 감소량 중 50%에 도달한 시점은 종료 후 ${obs50}분, 90%는 ${obs90}분입니다.</dd></div>
      <div><dt>좌석에서 ${pre(v.기본_출발_분)} 사이에 출발</dt><dd>도보 시간을 포함한 모델의 90% 도달 시각은 ${a.기본["90%_빠진_분"]}분입니다.</dd></div>
      <div><dt>${reused ? `${esc(first)}에서 정한 출발 범위 적용` : `좌석에서 ${pre(v.보정_출발_분)} 사이에 균등 출발`}</dt><dd>공연장 문 통과 후 도보 시간을 더한 모델의 90% 도달 시각은 ${a.보정["90%_빠진_분"]}분입니다. 각 회차의 공원 인구와 ${gap}분 차이가 납니다.</dd></div>
      ${cuts.length ? `<div><dt>괄호 안 값은 참고</dt><dd>${cuts.map((s) => s.날짜).join("·")}은 올림픽홀 공연이 ${cuts.map((s) => s.비교_끝.slice(11, 16)).join("·")}에 늦게 끝나, 그 전까지 빠진 인원만 100%로 놓고 비교했습니다(점선).</dd></div>` : ""}
      <div><dt>${reused ? "예측은 공연 전에 고정" : "다음 공연 검증"}</dt><dd>${reused ? `계산 곡선은 공연 전(11/25)에 고정해 두고, 공연이 끝난 뒤 실측과 맞대 봤습니다.` : "공연 전에 두 출발 조건의 예측을 저장하고, 공연 뒤 5분별 문 통과 인원과 공원 인구 변화를 각각 비교합니다."}</dd></div>`;
  };
  tabs.onclick = (e) => { const b = e.target.closest("[data-g]"); if (b) draw(b.dataset.g); };
  const all90 = names.map((n) => `${n} ${groups[n].map((s) => s.실측["90%_빠진_분"]).join("·")}분`).join(", ");
  $("truth-link").innerHTML = `올림픽공원 인구 순감소량의 90%에 도달한 시각은 ${esc(all90)}입니다. <a href="#truth">계산과 실측 비교 보기</a>`;
  state.truthReady = true;
  if (state.last) $("truth-link").hidden = !isRealShow(state.last);
  draw(names[names.length - 1]);
  $("truth-fine").textContent = `${v.주의} 관측 비율의 100%는 종료 무렵 공원 인구와 종료 60~90분 뒤 대표 인구의 차이입니다.`;
}

function revealSection(id) {
  const target = $(id);
  if (!target || target.hidden) return;
  const tab = target.closest(".tab");
  if (tab) showTab(tab.id.slice(4));
  for (let node = target; node; node = node.parentElement) {
    if (node instanceof HTMLDetailsElement) node.open = true;
  }
  target.scrollIntoView({block: "start"});
}

const concertReleaseLinks = new Map([["roykim-release", "J1120"], ["choyongpil-release", "J1127"]]);

$("venue-session").addEventListener("change", event => {
  const day = event.target.value;
  const scenario = $("venue-scenario").value;
  setConcertSession(state.runs[scenario], day);
  const url = new URL(location.href);
  if (concertReleaseLinks.get(url.hash.slice(1)) === scenario) {
    url.searchParams.set("date", day);
    history.replaceState(null, "", url);
  }
  if ($("plan-finder").open) $("release-form").requestSubmit();
});

$("cho-release-link").addEventListener("click", event => {
  if (event.currentTarget.hash === location.hash && !event.ctrlKey && !event.metaKey && !event.shiftKey && !event.altKey) {
    event.preventDefault();
    openFragment();
  }
});

function openFragment() {
  const id = location.hash.slice(1);
  const scenario = concertReleaseLinks.get(id);
  if (scenario) {
    revealSection("plan-finder");
    const item = state.runs?.[scenario];
    if (!item?.sessions.length) {
      $("release-status").textContent = "공연별 운영안 비교는 실제 좌석 데이터에서 열 수 있습니다.";
      return;
    }
    const requestedDay = new URLSearchParams(location.search).get("date");
    const session = item.sessions.find(show => show.day === requestedDay) ?? item.sessions[0];
    $("venue-scenario").value = scenario;
    $("compare-release").value = $("compare-dt").value = "";
    setConcertSession(item, session.day);
    renderVenuePlans();
    $("release-budget").value = "1";
    $("replay-follow").value = "half";
    $("release-form").requestSubmit();
  } else if (id === "roykim-flow") openRoyFlow();
  else if (id === "departure-profiles") openProfileComparison();
  else if (id && $(id)?.closest(".tab")) revealSection(id);
}

function openRoyFlow() {
  if (!state.runs?.R1120C) return;
  showTab("result");
  selectScenario("R1120C");
  stopPlayback();
  const bins = state.last.bins;
  const peak = bins.indexOf(Math.max(...bins));
  state.pb.step = Math.min(state.pb.n, Math.round((peak + .5) * 300 / state.last.res.dt));
  renderFrame();
  $("hero").scrollIntoView({ block: "start" });
}

// ---------------------------------------------------------------- 시작
(async () => {
  try {
    state.datasets = JSON.parse(await loadText("data/index.json"));
    $("dataset").innerHTML = state.datasets.map((d) => `<option value="${d.id}">${esc(d.name)}</option>`).join("");
    $("dataset").addEventListener("change", (e) => loadDataset(e.target.value));
    const [check] = await Promise.all([
      loadText("data/departure_profiles.json").then(JSON.parse).catch(() => null),
      loadDataset(state.datasets[0].id),
    ]);
    state.profileCheck = check;
    state.nextView = location.hash === "#roykim-flow" ? "R1120C" : location.hash === "#departure-profiles" ? "R1120" : "현재";
    $("form").requestSubmit();
    openFragment();
    window.addEventListener("hashchange", openFragment);
    renderTruth();
    // 넓은 화면에서는 첫 화면을 3D로 엽니다(모델 4.9MB). 휴대폰·움직임 줄이기 설정·WebGL 없음이면 평면도 그대로
    const gl = (() => { try { return !!document.createElement("canvas").getContext("webgl2"); } catch { return false; } })();
    if (!location.hash && gl && !REDUCED && window.matchMedia("(min-width: 900px)").matches) document.querySelector('.view-toggle [data-view="3d"]').click();
  } catch (err) {
    $("error").textContent = err.message;
    console.error(err);
  }
})();
