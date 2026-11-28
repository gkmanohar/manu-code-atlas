/* Optional 3D "Codebase City" (Three.js). Uses only measured data from the scan. */
import * as THREE from "../vendor/three/three.module.js";
import { OrbitControls } from "../vendor/three/OrbitControls.js";

const host = document.getElementById("city");
const tip = document.getElementById("c-tip");
const info = document.getElementById("c-info");
const css = getComputedStyle(document.documentElement);
const LANG = { python: 0x5b6cff, javascript: 0xf5b231, typescript: 0x8e6cf5 };
const dark = () => document.documentElement.getAttribute("data-theme") === "dark";

const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true });
renderer.setPixelRatio(Math.min(devicePixelRatio, 2));
renderer.shadowMap.enabled = true; renderer.shadowMap.type = THREE.PCFSoftShadowMap;
renderer.toneMapping = THREE.ACESFilmicToneMapping; renderer.toneMappingExposure = 1.05;
host.appendChild(renderer.domElement);
const scene = new THREE.Scene();
const camera = new THREE.PerspectiveCamera(45, 1, 0.1, 5000);
const controls = new OrbitControls(camera, renderer.domElement);
controls.enableDamping = true;
scene.add(new THREE.HemisphereLight(0xffffff, 0xc9c3e6, 1.5));
const sun = new THREE.DirectionalLight(0xfff4e0, 2.0); sun.position.set(160, 300, 120); sun.castShadow = true;
sun.shadow.mapSize.set(2048, 2048); sun.shadow.radius = 4; sun.shadow.bias = -0.0005; scene.add(sun);
const rim = new THREE.DirectionalLight(0xb8c2ff, 0.7); rim.position.set(-200, 120, -160); scene.add(rim);

let data = null, buildings = [], districts = {}, linkGroup = new THREE.Group(), cityGroup = new THREE.Group();
scene.add(cityGroup); scene.add(linkGroup);

const CC = [new THREE.Color(0x2eb88a), new THREE.Color(0xf5b231), new THREE.Color(0xe0466a)];
function ccColor(cc) {
  const t = Math.min(1, (cc || 0) / 20);
  return t < 0.5 ? CC[0].clone().lerp(CC[1], t * 2) : CC[1].clone().lerp(CC[2], (t - 0.5) * 2);
}

function build() {
  cityGroup.clear(); linkGroup.clear(); buildings = []; districts = {};
  const mode = document.getElementById("c-color").value;
  const lang = document.getElementById("c-lang").value;
  const ds = data.districts.map(d => ({ ...d, files: d.files.filter(f => !lang || f.lang === lang) })).filter(d => d.files.length);
  const cols = Math.ceil(Math.sqrt(ds.length || 1));
  let maxSpan = 0;
  ds.forEach(d => { d.span = Math.ceil(Math.sqrt(d.files.length)) * 14 + 16; maxSpan = Math.max(maxSpan, d.span); });
  const cell = maxSpan + 24;
  ds.forEach((d, i) => {
    const cx = (i % cols - (cols - 1) / 2) * cell, cz = (Math.floor(i / cols) - (cols - 1) / 2) * cell;
    const plate = new THREE.Mesh(new THREE.BoxGeometry(d.span, 1.5, d.span),
      new THREE.MeshPhysicalMaterial({ color: dark() ? 0x2a2b4a : 0xffffff, roughness: 0.25, clearcoat: 1, clearcoatRoughness: 0.2,
        transparent: true, opacity: dark() ? 0.7 : 0.62 }));
    plate.receiveShadow = true;
    plate.position.set(cx, 0, cz); plate.userData = { district: d.name, count: d.files.length };
    cityGroup.add(plate);
    districts[d.name] = { x: cx, z: cz, plate };
    const n = Math.ceil(Math.sqrt(d.files.length));
    d.files.sort((a, b) => b.loc - a.loc).forEach((f, j) => {
      const w = Math.max(2, Math.min(12, Math.sqrt(f.loc || 1) * 0.9));
      const h = Math.max(1, Math.min(160, (f.loc || 1) * 0.25));
      const color = mode === "cc" ? ccColor(f.complexity) : new THREE.Color(LANG[f.lang] || 0x9aa0b5);
      const m = new THREE.Mesh(new THREE.BoxGeometry(w, h, w), new THREE.MeshPhysicalMaterial({ color, roughness: 0.32, metalness: 0.05, clearcoat: 0.8, clearcoatRoughness: 0.25, sheen: 0.3 }));
      m.castShadow = true; m.receiveShadow = true;
      m.position.set(cx - d.span / 2 + 10 + (j % n) * 14, h / 2 + 0.75, cz - d.span / 2 + 10 + Math.floor(j / n) * 14);
      m.userData = { ...f, district: d.name };
      cityGroup.add(m); buildings.push(m);
    });
  });
  if (document.getElementById("c-links").checked) {
    data.links.forEach(l => {
      const a = districts[l.a], b = districts[l.b];
      if (!a || !b) return;
      const mid = new THREE.Vector3((a.x + b.x) / 2, 40 + Math.min(80, l.count * 4), (a.z + b.z) / 2);
      const curve = new THREE.QuadraticBezierCurve3(new THREE.Vector3(a.x, 2, a.z), mid, new THREE.Vector3(b.x, 2, b.z));
      const geo = new THREE.BufferGeometry().setFromPoints(curve.getPoints(32));
      linkGroup.add(new THREE.Line(geo, new THREE.LineBasicMaterial({ color: 0xf29c38, transparent: true, opacity: Math.min(0.9, 0.25 + l.count * 0.05) })));
    });
  }
  resetView(cell * cols);
}

function resetView(extent) {
  const e = extent || 200;
  const sc = sun.shadow.camera; sc.left = -e; sc.right = e; sc.top = e; sc.bottom = -e; sc.near = 1; sc.far = 1200; sc.updateProjectionMatrix();
  camera.position.set(e * 0.8, e * 0.7, e * 0.9);
  controls.target.set(0, 0, 0);
  controls.update();
}

function resize() {
  const r = host.getBoundingClientRect();
  renderer.setSize(r.width, r.height, false);
  renderer.domElement.style.width = r.width + "px"; renderer.domElement.style.height = r.height + "px";
  camera.aspect = r.width / Math.max(1, r.height); camera.updateProjectionMatrix();
}
new ResizeObserver(resize).observe(host);

const ray = new THREE.Raycaster(), mouse = new THREE.Vector2();
function pick(ev) {
  const r = renderer.domElement.getBoundingClientRect();
  mouse.set(((ev.clientX - r.left) / r.width) * 2 - 1, -((ev.clientY - r.top) / r.height) * 2 + 1);
  ray.setFromCamera(mouse, camera);
  return ray.intersectObjects(cityGroup.children)[0];
}
renderer.domElement.addEventListener("mousemove", ev => {
  const hit = pick(ev);
  if (!hit) { tip.style.display = "none"; return; }
  const u = hit.object.userData;
  tip.textContent = u.path ? `${u.path}\n${u.loc} lines · max complexity ${u.complexity} · imported by ${u.fan_in} file(s)` : `${u.district}: ${u.count} files`;
  tip.style.whiteSpace = "pre-line"; tip.style.display = "block";
  const r = host.getBoundingClientRect();
  tip.style.left = (ev.clientX - r.left + 14) + "px"; tip.style.top = (ev.clientY - r.top + 14) + "px";
});
renderer.domElement.addEventListener("click", ev => {
  const hit = pick(ev);
  if (!hit || !hit.object.userData.path) return;
  const u = hit.object.userData;
  info.innerHTML = "";
  const a = document.createElement("a"); a.href = host.dataset.explorer + "?file=" + encodeURIComponent(u.path); a.textContent = u.path; a.className = "path";
  const d = document.createElement("a"); d.href = host.dataset.deps + "?file=" + encodeURIComponent(u.path); d.textContent = "dependencies";
  info.append(a, document.createElement("br"), `${u.language || u.lang} · ${u.loc} lines · max complexity ${u.complexity} · `, d);
});
renderer.domElement.addEventListener("dblclick", ev => {
  const hit = pick(ev);
  if (!hit) return;
  const dname = hit.object.userData.district;
  const d = districts[dname];
  if (!d) return;
  controls.target.set(d.x, 0, d.z);
  camera.position.set(d.x + 60, 70, d.z + 80);
  controls.update();
});
["c-color", "c-lang", "c-links"].forEach(id => document.getElementById(id).addEventListener("change", build));
document.addEventListener("atlas:theme", () => { if (data) build(); });
document.getElementById("c-reset").addEventListener("click", () => build());

fetch(host.dataset.src, { credentials: "same-origin" }).then(r => r.json()).then(d => { data = d; resize(); build(); });
(function loop() { requestAnimationFrame(loop); controls.update(); renderer.render(scene, camera); })();
