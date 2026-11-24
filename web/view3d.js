// 3D 보기: 기관 실감형 콘텐츠(KSPO DOME 3D 모델)를 띄우고, 외부 문 위치에 재생 상태를 기둥으로 표시합니다.
// 모델은 정희원이 정리한 kspodome.glb를 웹용으로 줄인 것(models/kspodome.glb, meshopt 압축).
// 평면도 그림(img/plan2f.png) 좌표 → 모델 좌표: 1m = 8.36px, 그림 중심 (770, 790) = 모델 (106, -71). 위쪽이 북쪽(-z).
import * as THREE from "three";
import { GLTFLoader } from "three/addons/loaders/GLTFLoader.js";
import { MeshoptDecoder } from "three/addons/libs/meshopt_decoder.module.js";
import { OrbitControls } from "three/addons/controls/OrbitControls.js";

const PX_PER_M = 8.36, PLAN_C = [770, 790], MODEL_C = [106, -71], FLOOR2_Y = 5.5, CUT_Y = 14;
const TOP_SAFE = 52; // 위쪽 버튼 영역(px)
const COLORS = { ok: 0x3fa866, mid: 0xe3ae18, bad: 0xd64545, shut: 0xb8bfca, idle: 0xffffff, open: 0x4a6285 };
const toModel = ([px, py]) => new THREE.Vector3(MODEL_C[0] + (px - PLAN_C[0]) / PX_PER_M, FLOOR2_Y, MODEL_C[1] + (py - PLAN_C[1]) / PX_PER_M);

export async function mount(host, doorsPx, onProgress) {
  const canvas = host.querySelector("canvas");
  const labels = host.querySelector(".labels");
  const renderer = new THREE.WebGLRenderer({ canvas, antialias: true, alpha: true });
  renderer.setPixelRatio(Math.min(window.innerWidth < 700 ? 1.5 : 2, window.devicePixelRatio));
  renderer.localClippingEnabled = false;
  renderer.clippingPlanes = [new THREE.Plane(new THREE.Vector3(0, -1, 0), CUT_Y)]; // 지붕을 걷어 내부를 보이게
  const scene = new THREE.Scene();
  scene.add(new THREE.HemisphereLight(0xffffff, 0xd8dde6, 2.2));
  const sun = new THREE.DirectionalLight(0xffffff, 1.6);
  sun.position.set(60, 120, 40);
  scene.add(sun);
  const camera = new THREE.PerspectiveCamera(35, 1, 1, 2000);
  camera.position.set(MODEL_C[0], 150, MODEL_C[1] + 170); // 남쪽 위에서 북쪽을 보도록: 평면도와 같은 방향
  const controls = new OrbitControls(camera, canvas);
  controls.target.set(MODEL_C[0], 4, MODEL_C[1]);
  controls.enableDamping = true;
  controls.maxPolarAngle = Math.PI * 0.47;
  controls.minDistance = 60;
  controls.maxDistance = 420;

  const loader = new GLTFLoader();
  loader.setMeshoptDecoder(MeshoptDecoder);
  const gltf = await loader.loadAsync("models/kspodome.glb", (e) => e.total && onProgress?.(e.loaded / e.total));
  scene.add(gltf.scene);

  // 문마다 기둥(높이 = 대기 줄)과 바닥 원
  const markers = {};
  for (const [d, px] of Object.entries(doorsPx)) {
    const p = toModel(px);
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

  const resize = () => {
    const w = host.clientWidth, h = host.clientHeight;
    renderer.setSize(w, h, false);
    camera.aspect = w / h;
    // 좁은 화면(휴대폰)에서도 공연장 좌우가 잘리지 않게 가로 시야를 넓은 화면과 같게 맞춤
    const half = Math.tan(THREE.MathUtils.degToRad(17.5)) * Math.max(1.5, camera.aspect);
    camera.fov = Math.min(70, THREE.MathUtils.radToDeg(2 * Math.atan(half / camera.aspect)));
    camera.updateProjectionMatrix();
  };
  new ResizeObserver(resize).observe(host);
  resize();

  const v = new THREE.Vector3();
  let running = true;
  const loop = () => {
    if (!running) return;
    controls.update();
    const W = host.clientWidth, H = host.clientHeight;
    const placed = [];
    for (const m of Object.values(markers)) {
      m.pillar.scale.y += (m.h - m.pillar.scale.y) * 0.25; // 부드럽게
      m.pillar.position.y = m.p.y + m.pillar.scale.y / 2;
      v.set(m.p.x, m.p.y + m.pillar.scale.y + 2.5, m.p.z).project(camera);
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
      let y = m.sy;
      for (let guard = 0; guard < 12; guard++) {
        const hit = boxes.find((b) => Math.abs(b.x - m.sx) < (b.w + m.w) / 2 + 4 && Math.abs(b.y - y) < 24);
        if (!hit) break;
        y = hit.y - 24;
      }
      boxes.push({ x: m.sx, y, w: m.w });
      // 화면 밖으로 나가거나 위쪽 평면도/3D 버튼에 가리지 않게 안쪽으로 붙잡음
      const cx = Math.min(W - m.w / 2 - 6, Math.max(m.w / 2 + 6, m.sx));
      const cy = Math.max(TOP_SAFE + 22, y);
      m.tag.style.transform = `translate(-50%, -100%) translate(${cx}px, ${cy}px)`;
      m.tag.style.visibility = m.hidden ? "hidden" : "visible";
    }
    renderer.render(scene, camera);
    requestAnimationFrame(loop);
  };
  loop();

  return {
    // states: {문ID: {cls, text, q}}  q = 지금 줄 선 인원
    update(states) {
      for (const [d, s] of Object.entries(states)) {
        const m = markers[d];
        if (!m) continue;
        const key = s.cls.split(" ")[0];
        const col = COLORS[key] ?? COLORS.open;
        m.pillar.material.color.setHex(col);
        m.disc.material.color.setHex(col);
        m.h = Math.max(1, Math.min(40, Math.sqrt(s.q ?? 0) * 2.2));
        m.tag.textContent = `${d} ${s.text ?? ""}`;
        m.tag.className = `tag3d ${key}${s.cls.includes("sel") ? " sel" : ""}`;
      }
    },
    stop() { running = false; },
    start() { if (!running) { running = true; loop(); } },
  };
}
