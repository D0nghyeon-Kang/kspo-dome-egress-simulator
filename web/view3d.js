// 3D 보기: 기관 실감형 콘텐츠(KSPO DOME 3D 모델)를 띄우고, 외부 문 위치에 재생 상태를 기둥으로 표시합니다.
// 퇴장 흐름은 층 높이를 따라 그립니다: 1층 플로어, 2층 객석과 복도, 3층 객석(모델 표면에서 잰 높이).
// 모델은 기관 실감형 콘텐츠를 정리한 kspodome.glb를 웹용으로 줄인 것(models/kspodome.glb, meshopt 압축).
// 평면도 그림(img/plan2f.png) 좌표 → 모델 좌표: 1m = 8.36px, 그림 중심 (770, 790) = 모델 (106, -71). 위쪽이 북쪽(-z).
import * as THREE from "three";
import { GLTFLoader } from "three/addons/loaders/GLTFLoader.js";
import { MeshoptDecoder } from "three/addons/libs/meshopt_decoder.module.js";
import { OrbitControls } from "three/addons/controls/OrbitControls.js";
import { PX_PER_M, MIN_RATE, LEVEL, THRUST_M, flowStyle, sourceRates, jamRadius, blockOutline, heartOutline } from "./flow.js";
import { crowdLook } from "./space.js";

const PLAN_C = [770, 790], MODEL_C = [106, -71], FLOOR2_Y = 5.5, CUT_Y = 14;
const TOP_SAFE = 52; // 위쪽 버튼 영역(px)
const COLORS = { ok: 0x3fa866, mid: 0xe3ae18, bad: 0xd64545, shut: 0xb8bfca, idle: 0xffffff, open: 0x4a6285 };
const toModel = ([px, py]) => new THREE.Vector3(MODEL_C[0] + (px - PLAN_C[0]) / PX_PER_M, FLOOR2_Y, MODEL_C[1] + (py - PLAN_C[1]) / PX_PER_M);

// 위에서 내려다본 모델 표면의 높이(지붕을 걷어 낸 높이 아래)를 잰다. 객석 구역의 흐름을 객석 표면에 올리는 데 쓴다.
function measureHeights(renderer, scene, plan) {
  const N = 256, TOP = 60, FAR = 80;
  const w = plan.w / PX_PER_M, h = plan.h / PX_PER_M, c = toModel([plan.w / 2, plan.h / 2]);
  const cam = new THREE.OrthographicCamera(-w / 2, w / 2, h / 2, -h / 2, .1, FAR);
  cam.position.set(c.x, TOP, c.z);
  cam.up.set(0, 0, -1); // 그림의 위쪽이 북쪽(-z)
  cam.lookAt(c.x, 0, c.z);
  const target = new THREE.WebGLRenderTarget(N, N);
  const buf = new Uint8Array(N * N * 4);
  const color = new THREE.Color(), alpha = renderer.getClearAlpha(), before = scene.overrideMaterial;
  renderer.getClearColor(color);
  try {
    scene.overrideMaterial = new THREE.MeshDepthMaterial({ depthPacking: THREE.RGBADepthPacking, side: THREE.DoubleSide });
    renderer.setRenderTarget(target);
    renderer.setClearColor(0xffffff, 1);
    renderer.clear();
    renderer.render(scene, cam);
    renderer.readRenderTargetPixels(target, 0, 0, N, N, buf);
  } finally {
    scene.overrideMaterial = before;
    renderer.setRenderTarget(null);
    renderer.setClearColor(color, alpha);
    target.dispose();
  }
  const cell = (col, row) => {
    if (col < 0 || row < 0 || col >= N || row >= N) return null;
    const i = ((N - 1 - row) * N + col) * 4; // 읽은 줄은 아래쪽부터
    const d = buf[i] / 255 + buf[i + 1] / 65025 + buf[i + 2] / 16581375 + buf[i + 3] / 4228250625;
    return d >= .9999 ? null : TOP - (.1 + d * (FAR - .1));
  };
  // 도면 픽셀 → 높이(m). 주변 9칸의 가운데값으로 난간·벽 같은 튀는 값을 거른다
  return (px, py) => {
    const col = Math.floor((px / plan.w) * N), row = Math.floor((py / plan.h) * N), found = [];
    for (let dy = -1; dy <= 1; dy++) for (let dx = -1; dx <= 1; dx++) { const v = cell(col + dx, row + dy); if (v != null) found.push(v); }
    return found.length ? found.sort((x, y) => x - y)[found.length >> 1] : FLOOR2_Y;
  };
}

// 띠에 입히는 무늬: 진행 방향 화살촉이 반복된다. 색은 띠마다 곱해 쓴다
function arrowTexture() {
  const c = document.createElement("canvas");
  c.width = 128; c.height = 64;
  const g = c.getContext("2d");
  g.fillStyle = "rgb(212,212,212)";
  g.fillRect(0, 0, 128, 64);
  g.strokeStyle = "#fff"; g.lineWidth = 9; g.lineCap = "round"; g.lineJoin = "round";
  g.beginPath(); g.moveTo(48, 12); g.lineTo(80, 32); g.lineTo(48, 52); g.stroke();
  const texture = new THREE.CanvasTexture(c);
  texture.colorSpace = THREE.SRGBColorSpace;
  texture.wrapS = THREE.RepeatWrapping;
  return texture;
}

// 퇴장 흐름을 3D로 그린다: 좌석 구역은 객석 표면에, 길은 층 높이를 따라가는 띠로.
function makeFlowLayer(scene, plan, heightAt) {
  const group = new THREE.Group();
  scene.add(group);
  const arrow = arrowTexture();
  const LIFT = .55, STEP_PX = 14, REPEAT_M = 7;
  const world = (x, y, h) => { const p = toModel([x, y]); p.y = (h ?? Math.max(0, heightAt(x, y))) + LIFT; return p; };
  const material = (map) => new THREE.MeshBasicMaterial({ map, transparent: true, opacity: .95, depthTest: false, depthWrite: false, side: THREE.DoubleSide, toneMapped: false });
  let current = null, ribbons = [], sources = new Map();
  // 흐르는 입자: 둥근 점. 색은 그 길의 통과량
  const MAX_POINTS = 6000;
  const dot = document.createElement("canvas");
  dot.width = dot.height = 32;
  { // 테두리 없이 부드럽게 번지는 얼룩: 겹칠수록 짙어져 물결처럼 보인다
    const g = dot.getContext("2d"), fill = g.createRadialGradient(16, 16, 0, 16, 16, 16);
    fill.addColorStop(0, "rgba(255,255,255,1)"); fill.addColorStop(.45, "rgba(255,255,255,.5)"); fill.addColorStop(1, "rgba(255,255,255,0)");
    g.fillStyle = fill; g.fillRect(0, 0, 32, 32);
  }
  const pointGeometry = new THREE.BufferGeometry();
  pointGeometry.setAttribute("position", new THREE.BufferAttribute(new Float32Array(MAX_POINTS * 3), 3));
  pointGeometry.setAttribute("color", new THREE.BufferAttribute(new Float32Array(MAX_POINTS * 3), 3));
  pointGeometry.setDrawRange(0, 0);
  const points = new THREE.Points(pointGeometry, new THREE.PointsMaterial({ size: 5.2, opacity: .3, map: new THREE.CanvasTexture(dot), vertexColors: true, transparent: true, depthTest: false, depthWrite: false, sizeAttenuation: true, toneMapped: false }));
  points.renderOrder = 8;
  points.frustumCulled = false;
  scene.add(points);
  const tint = new THREE.Color();
  // 혼잡 표시: 계산 모델에서 줄이 선 곳에 붉은 원(크기 = 기다리는 인원). 항상 카메라를 향한다
  const glow = document.createElement("canvas");
  glow.width = glow.height = 64;
  { const g = glow.getContext("2d"), fill = g.createRadialGradient(32, 32, 4, 32, 32, 31); fill.addColorStop(0, "rgba(214,40,40,.9)"); fill.addColorStop(.6, "rgba(230,70,40,.55)"); fill.addColorStop(1, "rgba(240,120,60,0)"); g.fillStyle = fill; g.fillRect(0, 0, 64, 64); g.strokeStyle = "rgba(150,15,15,.9)"; g.lineWidth = 3; g.beginPath(); g.arc(32, 32, 22, 0, 2 * Math.PI); g.stroke(); }
  const glowMap = new THREE.CanvasTexture(glow);
  glowMap.colorSpace = THREE.SRGBColorSpace;
  const jamSprites = [];
  function showJams(spots) {
    spots.forEach((s, i) => {
      const sprite = jamSprites[i] ?? (jamSprites[i] = new THREE.Sprite(new THREE.SpriteMaterial({ map: glowMap, transparent: true, depthTest: false, depthWrite: false, toneMapped: false })));
      if (!sprite.parent) { sprite.renderOrder = 9; scene.add(sprite); }
      const p = toModel([s.x, s.y]), size = (jamRadius(s.people) * 2.4) / PX_PER_M;
      sprite.position.set(p.x, (s.h ?? Math.max(0, heightAt(s.x, s.y))) + 2.2, p.z);
      sprite.scale.set(size, size, 1);
      sprite.visible = true;
    });
    for (let i = spots.length; i < jamSprites.length; i++) jamSprites[i].visible = false;
  }
  let look = null, looked = null;

  function ribbon(path) {
    // 꺾은선을 촘촘히 나눠 높이를 매긴다. 높이가 정해지지 않은 점(객석)은 그 자리의 표면 높이
    const centers = [], along = [0], along2d = []; // along2d: 각 점까지 도면에서 잰 거리(px)
    let walked = 0;
    const pts = path.points, level = (p) => p.h ?? Math.max(0, heightAt(p.x, p.y));
    for (let i = 0; i + 1 < pts.length; i++) {
      const a = pts[i], b = pts[i + 1], n = Math.max(1, Math.ceil(Math.hypot(b.x - a.x, b.y - a.y) / STEP_PX));
      const span = Math.hypot(b.x - a.x, b.y - a.y);
      for (let j = i ? 1 : 0; j <= n; j++) {
        const t = j / n, x = a.x + t * (b.x - a.x), y = a.y + t * (b.y - a.y);
        along2d.push(walked + t * span);
        centers.push(world(x, y, a.h == null && b.h == null ? null : level(a) + t * (level(b) - level(a))));
      }
      walked += span;
    }
    for (let i = 1; i < centers.length; i++) along.push(along[i - 1] + centers[i].distanceTo(centers[i - 1]));
    const sides = centers.map((c, i) => {
      const d = new THREE.Vector3().subVectors(centers[Math.min(i + 1, centers.length - 1)], centers[Math.max(i - 1, 0)]).setY(0).normalize();
      return new THREE.Vector3(d.z, 0, -d.x);
    });
    const geometry = new THREE.BufferGeometry();
    const uv = new Float32Array(centers.length * 4), index = [];
    centers.forEach((_, i) => { uv.set([along[i] / REPEAT_M, 0, along[i] / REPEAT_M, 1], i * 4); if (i) index.push(2 * i - 2, 2 * i - 1, 2 * i, 2 * i - 1, 2 * i + 1, 2 * i); });
    geometry.setAttribute("position", new THREE.BufferAttribute(new Float32Array(centers.length * 6), 3));
    geometry.setAttribute("uv", new THREE.BufferAttribute(uv, 2));
    geometry.setIndex(index);
    const mesh = new THREE.Mesh(geometry, material(arrow));
    mesh.userData.fade = !!path.fade;
    mesh.renderOrder = 7;
    mesh.frustumCulled = false;
    mesh.visible = false;
    group.add(mesh);
    return { key: path.key, mesh, centers, sides, half: -1, along2d };
  }
  function setHalfWidth(item, half) {
    const position = item.mesh.geometry.attributes.position;
    item.centers.forEach((c, i) => {
      const s = item.sides[i];
      position.setXYZ(2 * i, c.x - s.x * half, c.y, c.z - s.z * half);
      position.setXYZ(2 * i + 1, c.x + s.x * half, c.y, c.z + s.z * half);
    });
    position.needsUpdate = true;
    item.half = half;
  }
  function sourceMesh(shape) {
    if (shape.kind === "rect") return sourceSurface(blockOutline(shape).map(([x, y]) => world(x, y, shape.level)), null); // 플로어 블록: 테두리를 부채꼴로 채움
    // 구역 모양을 격자로 나눠 객석 표면 높이에 올린다
    const grid = [], cols = shape.kind === "sector" ? 5 : 2, rows = shape.kind === "sector" ? 6 : 2;
    for (let r = 0; r < rows; r++) for (let c = 0; c < cols; c++) {
      const u = c / (cols - 1), v = r / (rows - 1);
      if (shape.kind === "sector") {
        const deg = shape.a0 + u * (shape.a1 - shape.a0), rad = shape.r0 + v * (shape.r1 - shape.r0), a = (deg * Math.PI) / 180;
        grid.push(world(plan.center[0] + rad * Math.sin(a), plan.center[1] - rad * Math.cos(a), null));
      } else {
        grid.push(world(shape.x + (u - .5) * 2 * shape.r, shape.y + (v - .5) * 2 * shape.r, null));
      }
    }
    const index = [];
    for (let r = 0; r + 1 < rows; r++) for (let c = 0; c + 1 < cols; c++) {
      const i = r * cols + c;
      index.push(i, i + 1, i + cols, i + 1, i + cols + 1, i + cols);
    }
    return sourceSurface(grid, index);
  }
  function sourceSurface(points, index) {
    const geometry = new THREE.BufferGeometry().setFromPoints(points);
    geometry.setIndex(index ?? points.slice(2).flatMap((_, i) => [0, i + 1, i + 2]));
    const mesh = new THREE.Mesh(geometry, material(null));
    mesh.material.opacity = .2; // 출발 구역은 옅게만 칠해 입자와 객석이 보이게
    mesh.renderOrder = 6;
    mesh.frustumCulled = false;
    mesh.visible = false;
    group.add(mesh);
    return mesh;
  }
  // 플로어 한가운데 하트 모양 돌출 무대: 바닥에서 STAGE_H만큼 올린 단. 볼록한 쪽이 무대(남쪽)를 향한다
  function thrustStage() {
    const STAGE_H = 1.4, [cx, cy] = plan.center;
    const rim = heartOutline(THRUST_M * PX_PER_M).map(([dx, dy]) => [cx + dx, cy - dy]), n = rim.length;
    const at = ([x, y], h) => { const p = toModel([x, y]); p.y = h; return p; };
    const top = LEVEL.floor + STAGE_H, verts = [at([cx, cy - .15 * THRUST_M * PX_PER_M], top)], shade = [[84, 94, 122]], index = [];
    for (const p of rim) { verts.push(at(p, top)); shade.push([84, 94, 122]); }
    for (const p of rim) { verts.push(at(p, top)); shade.push([52, 60, 84]); } // 옆면 위쪽(윗면보다 어둡게)
    for (const p of rim) { verts.push(at(p, LEVEL.floor)); shade.push([52, 60, 84]); }
    for (let i = 0; i < n; i++) {
      const j = (i + 1) % n;
      index.push(0, 1 + i, 1 + j); // 윗면
      index.push(1 + n + i, 1 + 2 * n + i, 1 + n + j, 1 + n + j, 1 + 2 * n + i, 1 + 2 * n + j); // 옆면
    }
    const geometry = new THREE.BufferGeometry().setFromPoints(verts);
    geometry.setIndex(index);
    geometry.setAttribute("color", new THREE.Float32BufferAttribute(shade.flatMap((rgb) => new THREE.Color().setRGB(rgb[0] / 255, rgb[1] / 255, rgb[2] / 255, THREE.SRGBColorSpace).toArray()), 3));
    const mesh = new THREE.Mesh(geometry, new THREE.MeshBasicMaterial({ vertexColors: true, side: THREE.DoubleSide, toneMapped: false }));
    mesh.frustumCulled = false;
    const edge = new THREE.LineLoop(new THREE.BufferGeometry().setFromPoints(rim.map((p) => at(p, top + .03))), new THREE.LineBasicMaterial({ color: 0xffffff, toneMapped: false }));
    edge.frustumCulled = false;
    group.add(mesh, edge);
  }
  function build(paths) {
    for (const child of [...group.children]) { child.geometry.dispose(); child.material.dispose(); group.remove(child); }
    pointGeometry.setDrawRange(0, 0);
    ribbons = paths.map(ribbon);
    sources = new Map([...sourceRates(paths, {})].map(([name, { shape }]) => [name, sourceMesh(shape)]));
    if (paths.some((p) => p.shape?.hole)) thrustStage(); // 돌출 무대가 있는 공연 배치에만
    current = paths;
  }
  const paint = (mesh, rgb) => mesh.material.color.setRGB(rgb[0] / 255, rgb[1] / 255, rgb[2] / 255, THREE.SRGBColorSpace);
  return {
    update(flow, visible) {
      showJams(visible && flow?.jams ? flow.jams : []);
      group.visible = !!(visible && flow?.paths);
      points.visible = group.visible && !flow.reduced;
      if (!group.visible) return;
      if (flow.paths !== current) build(flow.paths);
      arrow.offset.x = flow.reduced ? 0 : -((flow.elapsed % 40) / 40); // 화살촉이 진행 방향으로 흐른다
      for (const item of ribbons) {
        const rate = flow.rates[item.key] ?? 0;
        item.mesh.visible = rate >= MIN_RATE;
        if (!item.mesh.visible) continue;
        const { width, rgb } = flowStyle(rate), half = (width / PX_PER_M) * .6;
        if (Math.abs(half - item.half) > .04) setHalfWidth(item, half);
        paint(item.mesh, rgb);
        // 사람 입자가 공간을 따라 흐를 때는 미리 정한 길(띠)을 그리지 않는다
        item.mesh.visible = !!flow.reduced;
        item.mesh.material.opacity = item.mesh.userData.fade ? .6 : .95;
      }
      for (const [name, { rate }] of sourceRates(flow.paths, flow.rates)) {
        const mesh = sources.get(name);
        mesh.visible = rate >= MIN_RATE;
        if (mesh.visible) paint(mesh, flowStyle(rate).rgb);
      }
    },
    // 공간을 따라 움직이는 사람 입자: 층에 맞는 높이(1층 바닥, 2층 객석 표면·복도, 3층 객석 표면)에 놓는다
    drawCrowd(crowd) {
      if (!points.visible) return;
      if (crowd !== looked) { look = crowdLook(crowd); looked = crowd; }
      const position = pointGeometry.attributes.position, color = pointGeometry.attributes.color, at = look(heightAt);
      const n = Math.min(crowd.count, MAX_POINTS);
      for (let i = 0; i < n; i++) {
        const { h, rgb } = at(i), p = toModel([crowd.x[i], crowd.y[i]]);
        position.setXYZ(i, p.x, h + LIFT + .25, p.z);
        tint.setRGB(rgb[0] / 255, rgb[1] / 255, rgb[2] / 255, THREE.SRGBColorSpace);
        color.setXYZ(i, tint.r, tint.g, tint.b);
      }
      pointGeometry.setDrawRange(0, n);
      position.needsUpdate = true;
      color.needsUpdate = true;
    },
    // (띠를 따라가는 입자: 지금은 쓰지 않음) 길을 따라 간 거리 → 그 길의 층 높이를 따라가는 중심선 위
    drawParticles(particles, rates) {
      if (!points.visible || particles.paths !== current) return;
      const position = pointGeometry.attributes.position, color = pointGeometry.attributes.color;
      const colors = particles.paths.map((p) => { const { rgb } = flowStyle(rates[p.key] ?? 0); tint.setRGB(rgb[0] / 255, rgb[1] / 255, rgb[2] / 255, THREE.SRGBColorSpace); return [tint.r, tint.g, tint.b]; });
      const n = Math.min(particles.count, MAX_POINTS);
      for (let i = 0; i < n; i++) {
        const item = ribbons[particles.path[i]], d = particles.dist[i], along = item.along2d;
        let lo = 0, hi = along.length - 1;
        while (hi - lo > 1) { const mid = (lo + hi) >> 1; if (along[mid] <= d) lo = mid; else hi = mid; }
        const t = Math.max(0, Math.min(1, (d - along[lo]) / ((along[hi] - along[lo]) || 1)));
        const a = item.centers[lo], b = item.centers[hi], s = item.sides[lo], off = (particles.side[i] * particles.widthAt(i)) / PX_PER_M;
        position.setXYZ(i, a.x + t * (b.x - a.x) + s.x * off, a.y + t * (b.y - a.y) + .25, a.z + t * (b.z - a.z) + s.z * off);
        const c = colors[particles.path[i]];
        color.setXYZ(i, c[0], c[1], c[2]);
      }
      pointGeometry.setDrawRange(0, n);
      position.needsUpdate = true;
      color.needsUpdate = true;
    },
  };
}

export async function mount(host, plan, onProgress) {
  const canvas = host.querySelector("canvas");
  const labels = host.querySelector(".labels");
  const renderer = new THREE.WebGLRenderer({ canvas, antialias: true, alpha: true, logarithmicDepthBuffer: true });
  renderer.setPixelRatio(Math.min(window.innerWidth < 700 ? 1.5 : 2, window.devicePixelRatio));
  renderer.localClippingEnabled = false;
  renderer.clippingPlanes = [new THREE.Plane(new THREE.Vector3(0, -1, 0), CUT_Y)]; // 지붕을 걷어 내부를 보이게
  const scene = new THREE.Scene();
  scene.add(new THREE.HemisphereLight(0xffffff, 0xd8dde6, 2.2));
  const sun = new THREE.DirectionalLight(0xffffff, 1.6);
  sun.position.set(60, 120, 40);
  scene.add(sun);
  const camera = new THREE.PerspectiveCamera(35, 1, 6, 900) /* 가까운·먼 한계를 좁혀 겹친 면(중앙 바닥)이 번갈아 보이며 깜빡이지 않게 */;
  camera.position.set(MODEL_C[0], 150, MODEL_C[1] - 170); // 북쪽 위에서 남쪽(무대)을 보도록: 예매처 좌석도처럼 무대가 위쪽에 온다 // 남쪽 위에서 북쪽을 보도록: 평면도와 같은 방향
  const controls = new OrbitControls(camera, canvas);
  // 돌리거나 확대하는 동안에는 이름표를 옅게 한다(이름표가 서로 자리를 바꾸며 깜빡이지 않게)
  let settle = 0;
  const moving = (on) => { clearTimeout(settle); if (on) labels.classList.add("moving"); else settle = setTimeout(() => labels.classList.remove("moving"), 350); };
  controls.addEventListener("start", () => moving(true));
  controls.addEventListener("end", () => moving(false));
  canvas.addEventListener("wheel", () => { moving(true); moving(false); }, { passive: true });
  controls.target.set(MODEL_C[0], 4, MODEL_C[1]);
  controls.enableDamping = true;
  controls.maxPolarAngle = Math.PI * 0.47;
  controls.minDistance = 60;
  controls.maxDistance = 420;

  const loader = new GLTFLoader();
  loader.setMeshoptDecoder(MeshoptDecoder);
  // 압축 모델이 안 열리는 환경(WebAssembly 차단 등)에 대비해 다음 후보로 넘어갑니다
  const MODELS = window.KSPO_MODELS ?? ["models/kspodome.glb"];
  let gltf, lastErr;
  for (const url of MODELS) {
    try {
      if (url.endsWith(".b64.txt")) {
        // 미리보기처럼 .glb 파일을 못 올리고 data: 주소도 막힌 곳: GLB를 base64 글자로 받아 직접 풉니다
        const text = await (await fetch(url)).text();
        const bin = Uint8Array.from(atob(text.trim()), (c) => c.charCodeAt(0));
        gltf = await loader.parseAsync(bin.buffer, "");
      } else {
        gltf = await loader.loadAsync(url, (e) => e.total && onProgress?.(e.loaded / e.total));
      }
      break;
    }
    catch (err) { lastErr = err; console.warn("3D 모델 불러오기 실패:", url, err); }
  }
  if (!gltf) throw lastErr;
  scene.add(gltf.scene);
  // 모델에서 넓고 평평한 면(바깥 땅, 공연장 바닥)이 같은 높이로 겹쳐 있으면 카메라가 움직일 때 번갈아 보이며 깜빡인다.
  // 평평한 면들을 넓은 순으로 조금씩 아래로 내려 서로 겹치지 않게 한다(가장 좁은 면 = 공연장 바닥은 그대로).
  {
    const flats = [], box = new THREE.Box3(), size = new THREE.Vector3();
    gltf.scene.updateMatrixWorld(true);
    gltf.scene.traverse((o) => {
      if (!o.isMesh) return;
      box.setFromObject(o).getSize(size);
      if (size.y < .6 && Math.min(size.x, size.z) > 30 && box.max.y < 1.5) flats.push([size.x * size.z, o]);
    });
    flats.sort((p, q) => q[0] - p[0]);
    flats.forEach(([, o], i) => { o.position.y -= .12 * (flats.length - 1 - i) / Math.max(1, o.parent?.getWorldScale(size).y ?? 1); });
    window.__kspoFlats = flats.map(([area]) => Math.round(area));
  }
  // 모델만 있는 지금 높이를 재 둔다(기둥·흐름을 얹기 전). 잴 수 없는 기기에서는 2층 높이에 평평하게 그린다
  let heightAt = () => FLOOR2_Y;
  try { heightAt = measureHeights(renderer, scene, plan); } catch (err) { console.warn("객석 높이를 재지 못했습니다:", err); }
  const flowLayer = makeFlowLayer(scene, plan, heightAt);

  // 문마다 기둥(높이 = 대기 줄)과 바닥 원
  const markers = {};
  for (const [d, px] of Object.entries(plan.doors)) {
    const p = toModel(px);
    if (plan.levels?.[d] != null) p.y = plan.levels[d]; // 1층 문은 플로어 높이
    // 문은 2층 바깥벽 안쪽에 있어 벽에 가려지므로, 기둥은 벽을 뚫고 보이게 그립니다
    const mat = new THREE.MeshStandardMaterial({ color: COLORS.open, transparent: true, opacity: 0.85, roughness: 0.6, depthTest: false });
    const pillar = new THREE.Mesh(new THREE.CylinderGeometry(1.6, 1.6, 1, 24), mat);
    pillar.position.copy(p);
    const disc = new THREE.Mesh(new THREE.CircleGeometry(3.2, 32), new THREE.MeshBasicMaterial({ color: COLORS.open, transparent: true, opacity: 0.5, depthTest: false }));
    pillar.renderOrder = 10; disc.renderOrder = 9;
    disc.rotation.x = -Math.PI / 2;
    disc.position.set(p.x, p.y + 0.05, p.z);
    scene.add(pillar, disc);
    const tag = document.createElement("div");
    tag.className = "tag3d";
    labels.appendChild(tag);
    markers[d] = { p, pillar, disc, tag, h: 1 };
  }

  // 좁은 화면에서는 문 9개 대신 게이트 3곳으로 묶어 이름표를 답니다
  const GATES = [["서쪽 2-1문", ["E-1", "E-2", "E-3"]], ["북쪽 2-2문", ["E-4", "E-5", "E-6"]], ["동쪽 2-3문", ["E-7", "E-8", "E-9"]],
    ["1층 1-1문", ["E-10", "E-11", "E-12"]], ["1층 1-2문", ["E-13", "E-14"]], ["1층 1-3문", ["E-15", "E-16"]]];
  const RANK = { bad: 4, mid: 3, ok: 2, idle: 1, open: 1, shut: 0 };
  const gates = GATES.map(([name, ds]) => {
    const tag = document.createElement("div");
    tag.className = "tag3d gate";
    labels.appendChild(tag);
    const ms = ds.map((d) => markers[d]).filter(Boolean);
    return { name, ds, ms, tag, p: ms.reduce((a, m) => a.add(m.p), new THREE.Vector3()).divideScalar(ms.length || 1) };
  });
  let narrow = false;
  const resize = () => {
    const w = host.clientWidth, h = host.clientHeight;
    narrow = w < 560;
    host.classList.toggle("narrow", narrow);
    renderer.setSize(w, h, false);
    camera.aspect = w / h;
    // 좁은 화면(휴대폰)에서도 공연장 좌우가 잘리지 않게 가로 시야를 넓은 화면과 같게 맞춤
    const half = Math.tan(THREE.MathUtils.degToRad(17.5)) * Math.max(narrow ? 1.2 : 1.5, camera.aspect);
    camera.fov = Math.min(70, THREE.MathUtils.radToDeg(2 * Math.atan(half / camera.aspect)));
    camera.updateProjectionMatrix();
  };
  new ResizeObserver(resize).observe(host);
  resize();

  const v = new THREE.Vector3();
  let dirty = true;
  controls.addEventListener("change", () => (dirty = true));
  new ResizeObserver(() => (dirty = true)).observe(host);
  let running = true;
  const loop = () => {
    if (!running) return;
    // 움직임이 없으면 다시 그리지 않습니다(휴대폰 배터리·발열). 카메라 이동·기둥 변화·크기 변경 때만 그림
    const moved = controls.update();
    const growing = Object.values(markers).some((m) => Math.abs(m.h - m.pillar.scale.y) > 0.01);
    if (!moved && !growing && !dirty) { requestAnimationFrame(loop); return; }
    dirty = false;
    const W = host.clientWidth, H = host.clientHeight;
    const placed = [];
    const items = narrow
      ? gates.map((g) => ({ ...g, tagH: Math.max(...g.ms.map((m) => m.pillar.scale.y)), ref: g }))
      : Object.values(markers).map((m) => ({ ...m, tagH: m.pillar.scale.y, ref: m }));
    for (const m of Object.values(markers)) {
      m.pillar.scale.y += (m.h - m.pillar.scale.y) * 0.25; // 부드럽게
      m.pillar.position.y = m.p.y + m.pillar.scale.y / 2;
      m.tag.style.visibility = narrow ? "hidden" : m.tag.style.visibility;
    }
    for (const g of gates) g.tag.style.visibility = narrow ? g.tag.style.visibility : "hidden";
    for (const it of items) {
      const m = it.ref;
      if (m.off) { m.tag.style.visibility = "hidden"; continue; } // 자리도 차지하지 않게 겹침 계산에서 뺌
      v.set(m.p.x, m.p.y + it.tagH + 2.5, m.p.z).project(camera);
      m.hidden = v.z > 1;
      m.sx = ((v.x + 1) / 2) * W;
      m.sy = ((1 - v.y) / 2) * H;
      m.w = m.tag.offsetWidth || 90;
      placed.push(m);
    }
    // 이름표가 겹치면 위로 비켜 쌓습니다 (아래쪽 이름표부터 자리를 잡음)
    placed.sort((a, b) => b.sy - a.sy);
    const boxes = [];
    for (const m of placed) {
      // 오른쪽 위 평면도/3D 버튼과 겹칠 수 있는 이름표만 버튼 아래로 제한
      const minY = m.sx + m.w / 2 > W - 140 ? TOP_SAFE + 22 : 26;
      let y = Math.max(minY, m.sy), dir = -1;
      for (let guard = 0; guard < 16; guard++) {
        const hit = boxes.find((b) => Math.abs(b.x - m.sx) < (b.w + m.w) / 2 + 4 && Math.abs(b.y - y) < 27);
        if (!hit) break;
        y = hit.y + dir * 27;
        if (y < minY) { dir = 1; y = hit.y + 27; } // 위쪽 버튼 영역에 닿으면 아래로 비켜 쌓음
      }
      boxes.push({ x: m.sx, y, w: m.w });
      // 화면 밖으로 나가지 않게 가로만 안쪽으로 붙잡음
      const cx = Math.min(W - m.w / 2 - 6, Math.max(m.w / 2 + 6, m.sx));
      const cy = y;
      m.tag.style.transform = `translate(-50%, -100%) translate(${cx}px, ${cy}px)`;
      m.tag.style.visibility = m.hidden ? "hidden" : "visible";
    }
    renderer.render(scene, camera);
    requestAnimationFrame(loop);
  };
  loop();

  return {
    // states: {문ID: {cls, text, q}}  q = 지금 줄 선 인원
    // flow: {paths, rates, elapsed, reduced} — 평면도와 같은 길 목록과 선별 통과량
    update(states, showFlow, flow) {
      dirty = true;
      flowLayer.update(flow, showFlow);
      for (const [d, s] of Object.entries(states)) {
        const m = markers[d];
        if (!m) continue;
        const key = s.cls.split(" ")[0];
        const col = COLORS[key] ?? COLORS.open;
        m.pillar.material.color.setHex(col);
        m.disc.material.color.setHex(col);
        // 기둥 높이는 줄 선 인원에 정비례(300명부터 같은 높이). 화면·기획서의 "기둥 높이 = 줄 선 인원" 설명과 맞춤
        m.h = 1 + Math.min(300, s.q ?? 0) * 0.13;
        m.off = !!s.baseShut; // 1층 문처럼 기본으로 닫아 둔 문은 이름표를 숨김
        m.tag.textContent = `${d} ${s.text ?? ""}`;
        m.tag.className = `tag3d ${key}${s.cls.includes("sel") ? " sel" : ""}`;
      }
      for (const g of gates) {
        const ss = g.ds.map((d) => states[d]).filter(Boolean);
        const open = ss.filter((s) => !s.cls.startsWith("shut"));
        const worst = ss.map((s) => s.cls.split(" ")[0]).sort((a, b) => (RANK[b] ?? 1) - (RANK[a] ?? 1))[0] ?? "open";
        const total = ss.reduce((t, s) => t + (s.n ?? 0), 0);
        g.off = ss.length > 0 && ss.every((s) => s.baseShut);
        g.tag.className = `tag3d gate ${open.length ? worst : "shut"}`;
        g.tag.innerHTML = `<b>${g.name}</b> ${open.length ? `${Math.round(total).toLocaleString("ko-KR")}명` : "폐쇄"}`;
      }
    },
    drawCrowd(crowd) { flowLayer.drawCrowd(crowd); dirty = true; },
    stop() { running = false; },
    start() { if (!running) { running = true; loop(); } },
  };
}
