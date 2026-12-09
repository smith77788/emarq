/* Минти — 3D-талисман MINT (тот же персонаж, что в «Колесе Фортуны», web/wheel3d.py).
 * Переиспользуемый модуль для мини-апок (регистрация, депозит, вывод).
 *
 *   import {mountMinti} from "/wheel-assets/minti3d.js";
 *   const mi = await mountMinti(document.getElementById("mint3d"));   // null → нет WebGL (используй фолбэк)
 *   mi.wave(); mi.hop(); mi.cheer(); mi.talk(true/false); mi.think(); mi.look(x, y);
 *
 * Сцена своя, фон прозрачный: Минти стоит в маленьком холсте рядом с пузырём реплики.
 */
import * as THREE from "three";
import {RoomEnvironment} from "/wheel-assets/three/RoomEnvironment.js";

const D2R = Math.PI / 180;
const EZ = {io: k => k < .5 ? 2 * k * k : 1 - Math.pow(-2 * k + 2, 2) / 2, o: k => 1 - Math.pow(1 - k, 3),
            lin: k => k, back: k => 1 + 2.7 * Math.pow(k - 1, 3) + 1.7 * Math.pow(k - 1, 2)};

export async function mountMinti(host, opts = {}) {
  let R;
  try {
    const cv = document.createElement("canvas");
    cv.style.cssText = "width:100%;height:100%;display:block";
    host.appendChild(cv);
    R = new THREE.WebGLRenderer({canvas: cv, antialias: true, alpha: true, powerPreference: "low-power"});
  } catch (e) { return null; }
  R.setPixelRatio(Math.min(devicePixelRatio || 1, 2.5));
  R.outputColorSpace = THREE.SRGBColorSpace;
  R.toneMapping = THREE.LinearToneMapping; R.toneMappingExposure = 1.08;
  R.setClearColor(0x000000, 0);

  const S = new THREE.Scene();
  const pmrem = new THREE.PMREMGenerator(R);
  S.environment = pmrem.fromScene(new RoomEnvironment(R), .04).texture;
  const CAM = new THREE.PerspectiveCamera(30, 1, .1, 40);
  CAM.position.set(0, .82, 2.9); CAM.lookAt(0, .74, 0);

  // свет — как в студии колеса: тёплый ключ спереди-сверху, мятный и розовый контровые
  S.add(new THREE.HemisphereLight(0xD8FFF0, 0x1A0C33, .7));
  const key = new THREE.DirectionalLight(0xFFF4E0, 2.4); key.position.set(1.6, 3, 3.5); S.add(key);
  const rimL = new THREE.PointLight(0x3DF5A6, 6, 8, 1.6); rimL.position.set(-2, 1.8, -1.2); S.add(rimL);
  const rimR = new THREE.PointLight(0xFF3DB5, 5, 8, 1.6); rimR.position.set(2.2, 1.6, -1.2); S.add(rimR);

  const faceTex = await new Promise(res => new THREE.TextureLoader().load("/wheel-assets/mint_face.png", res, undefined, () => res(null)));
  if (faceTex) { faceTex.colorSpace = THREE.SRGBColorSpace; faceTex.anisotropy = 8; }

  /* ── модель (1:1 с wheel3d.py) ── */
  const mintMat = new THREE.MeshPhysicalMaterial({color: 0x5CF5B4, roughness: .28, metalness: 0, clearcoat: .8, emissive: 0x1F9C68, emissiveIntensity: .45, envMapIntensity: .5});
  const rimTex = (() => { const c = document.createElement("canvas"); c.width = 256; c.height = 16; const x = c.getContext("2d");
    x.fillStyle = "#84F5BF"; x.fillRect(0, 0, 256, 16); x.fillStyle = "#2E8A63"; for (let i = 0; i < 32; i++) x.fillRect(i * 8 + 5, 2, 3, 12);
    const t = new THREE.CanvasTexture(c); t.colorSpace = THREE.SRGBColorSpace; t.wrapS = THREE.RepeatWrapping; t.repeat.set(2, 1); return t; })();
  const whiteMat = new THREE.MeshStandardMaterial({color: 0xFFFFFF, roughness: .45, envMapIntensity: .4});
  const inkMat = new THREE.MeshStandardMaterial({color: 0x050807, roughness: .2});
  const MZ = new THREE.Group(); S.add(MZ);
  const body = new THREE.Group(); MZ.add(body);
  const BR = .38;
  const coinSide = new THREE.Mesh(new THREE.CylinderGeometry(BR, BR, .13, 64, 1, true), new THREE.MeshStandardMaterial({map: rimTex, emissiveMap: rimTex, emissive: 0xffffff, emissiveIntensity: .25, roughness: .3, metalness: .1, envMapIntensity: .35}));
  coinSide.rotation.x = Math.PI / 2; body.add(coinSide);
  const frontMat = faceTex
    ? new THREE.MeshStandardMaterial({map: faceTex, emissiveMap: faceTex, emissive: 0xffffff, emissiveIntensity: .5, roughness: .25, metalness: 0, envMapIntensity: .3})
    : mintMat;
  const coinFront = new THREE.Mesh(new THREE.CircleGeometry(BR, 64), frontMat); coinFront.position.z = .065; body.add(coinFront);
  const coinBack = new THREE.Mesh(new THREE.CircleGeometry(BR, 64), mintMat); coinBack.position.z = -.065; coinBack.rotation.y = Math.PI; body.add(coinBack);
  const eyes = [];
  for (const sx of [-1, 1]) { const g = new THREE.Group(); g.position.set(sx * .13, .31, .07);
    const ball = new THREE.Mesh(new THREE.SphereGeometry(.105, 32, 24), whiteMat); ball.scale.set(1, 1.15, .8); g.add(ball);
    const pup = new THREE.Mesh(new THREE.SphereGeometry(.052, 24, 16), inkMat); pup.position.z = .072; g.add(pup);
    const gl = new THREE.Mesh(new THREE.SphereGeometry(.016, 12, 8), new THREE.MeshBasicMaterial({color: 0xffffff})); gl.position.set(-.02, .025, .115); g.add(gl);
    const brow = new THREE.Mesh(new THREE.CapsuleGeometry(.018, .08, 4, 8), mintMat); brow.rotation.z = Math.PI / 2 + sx * .15; brow.position.set(0, .16, .05); g.add(brow);
    body.add(g); eyes.push({g, pup, gl, brow, sx}); }
  const mouthG = new THREE.Group(); mouthG.position.set(.05, -.29, .068); body.add(mouthG);
  const smile = new THREE.Mesh(new THREE.TorusGeometry(.055, .014, 10, 24, Math.PI), mintMat); smile.rotation.z = Math.PI; mouthG.add(smile);
  const openM = new THREE.Mesh(new THREE.CircleGeometry(.06, 32, Math.PI, Math.PI), new THREE.MeshStandardMaterial({color: 0x0E8F58, roughness: .5})); openM.position.z = .002; mouthG.add(openM);
  const ohM = new THREE.Mesh(new THREE.CircleGeometry(.036, 24), new THREE.MeshStandardMaterial({color: 0x0E8F58})); ohM.scale.y = 1.3; mouthG.add(ohM);
  function mkLimb() { const m = new THREE.Mesh(new THREE.BufferGeometry(), mintMat); MZ.add(m); return m; }
  const arms = [mkLimb(), mkLimb()], legs = [mkLimb(), mkLimb()];
  function mkGlove() { const g = new THREE.Group(); const p = new THREE.Mesh(new THREE.SphereGeometry(.075, 24, 16), whiteMat); p.scale.set(1, 1, .8);
    const cuff = new THREE.Mesh(new THREE.TorusGeometry(.045, .02, 10, 20), whiteMat); cuff.position.y = -.07; cuff.rotation.x = Math.PI / 2; g.add(p, cuff); MZ.add(g); return g; }
  const gloves = [mkGlove(), mkGlove()];
  function mkShoe() { const g = new THREE.Group(); const p = new THREE.Mesh(new THREE.SphereGeometry(.09, 24, 16), whiteMat); p.scale.set(1.25, .62, 1); p.position.set(0, .05, .03);
    const sole = new THREE.Mesh(new THREE.CylinderGeometry(.1, .1, .03, 24), mintMat); sole.scale.set(1.2, 1, 1); sole.position.set(0, .015, .03); g.add(p, sole); MZ.add(g); return g; }
  const shoes = [mkShoe(), mkShoe()];
  const anchors = {sh: [new THREE.Object3D(), new THREE.Object3D()], hip: [new THREE.Object3D(), new THREE.Object3D()]};
  anchors.sh[0].position.set(-.35, -.04, 0); anchors.sh[1].position.set(.35, -.04, 0); anchors.hip[0].position.set(-.13, -.33, 0); anchors.hip[1].position.set(.13, -.33, 0);
  [...anchors.sh, ...anchors.hip].forEach(a => body.add(a));
  const V = new THREE.Vector3();
  function tube(mesh, a, b, sag, r) { const mid = a.clone().add(b).multiplyScalar(.5), d = b.clone().sub(a), L = d.length() || 1;
    const ctrl = mid.add(new THREE.Vector3(-d.y / L * sag, d.x / L * sag, .02));
    mesh.geometry.dispose(); mesh.geometry = new THREE.TubeGeometry(new THREE.QuadraticBezierCurve3(a, ctrl, b), 12, r, 8, false); return ctrl; }

  const BODY_Y = .6;
  const REST = {lh: [-.5, .36, .06], rh: [.5, .36, .06], lf: [-.14, 0, .02], rf: [.14, 0, .02]};
  const M = {jy: 0, yaw: .18, by: 0, rot: 0, sx: 1, sy: 1, ...JSON.parse(JSON.stringify(REST)),
             lx: 0, ly: -.2, blink: 1, brow: 0, mouth: "smile", idle: 1, talk: false};
  let blinkAt = 0, mouthT = 0, mt = false;
  function renderM(t) {
    const br = M.idle ? Math.sin(t / 430) * .012 : 0;
    let lf = [...M.lf], rf = [...M.rf], lh = [...M.lh], rh = [...M.rh], by = M.by + br;
    if (M.run) { const p = t / 85;   // бег — 1:1 с «Колесом» (wheel3d.renderM)
      lf = [-.06 + Math.sin(p) * .13, Math.max(0, -Math.cos(p)) * .1, .02]; rf = [.06 - Math.sin(p) * .13, Math.max(0, Math.cos(p)) * .1, .02];
      by += Math.abs(Math.sin(p)) * .035; lh = [-.48, .4 - Math.sin(p) * .08, .1 + Math.sin(p) * .1]; rh = [.48, .4 + Math.sin(p) * .08, .1 - Math.sin(p) * .1]; }
    else if (M.idle) { lh[1] += Math.sin(t / 430 + 1) * .015; rh[1] += Math.sin(t / 430 + 1.3) * .015; }
    MZ.position.set(0, M.jy, 0); MZ.rotation.set(0, M.yaw + (M.run ? 0 : Math.sin(t / 1900) * .06), 0);
    body.position.set(0, BODY_Y + by, 0); body.rotation.set(0, 0, M.rot * D2R); body.scale.set(M.sx, M.sy, 1);
    MZ.updateMatrixWorld(true);
    const loc = o => { o.getWorldPosition(V); return MZ.worldToLocal(V).clone(); };
    const s0 = loc(anchors.sh[0]), s1 = loc(anchors.sh[1]), h0 = loc(anchors.hip[0]), h1 = loc(anchors.hip[1]);
    const H = [new THREE.Vector3(...lh), new THREE.Vector3(...rh)], F = [new THREE.Vector3(lf[0], lf[1] + .05, lf[2]), new THREE.Vector3(rf[0], rf[1] + .05, rf[2])];
    [[s0, H[0], -.06], [s1, H[1], .06]].forEach(([a, b, sg], i) => { const c = tube(arms[i], a, b, sg, .028); gloves[i].position.copy(b);
      gloves[i].rotation.set(0, 0, Math.atan2(c.y - b.y, c.x - b.x) + Math.PI / 2); });
    tube(legs[0], h0, F[0], -.03, .03); tube(legs[1], h1, F[1], .03, .03);
    shoes[0].position.set(lf[0], lf[1], lf[2]); shoes[1].position.set(rf[0], rf[1], rf[2]);
    if (t > blinkAt) { M.blink = .1; if (t > blinkAt + 120) { M.blink = 1; blinkAt = t + 2200 + Math.random() * 3200; } }
    eyes.forEach(e => { e.g.scale.set(1, M.blink, 1); e.pup.position.set(M.lx * .035, M.ly * .04, .072); e.gl.position.set(M.lx * .035 - .02, M.ly * .04 + .025, .115);
      e.brow.position.y = .16 + M.brow * .035; e.brow.rotation.z = Math.PI / 2 + e.sx * (.15 - M.brow * .25); });
    let mo = M.mouth; if (M.talk) { if (t - mouthT > 95) { mouthT = t; mt = !mt; } mo = mt ? "o" : "smile"; }
    smile.visible = mo === "smile"; openM.visible = mo === "grin"; ohM.visible = mo === "o";
  }

  /* ── твины / движения ── */
  let tws = [];
  function tw(props, ms, e) { return new Promise(res => { const from = {}; for (const k in props) from[k] = Array.isArray(M[k]) ? [...M[k]] : M[k];
    tws = tws.filter(t => { for (const k in props) delete t.props[k]; return Object.keys(t.props).length || (t.res(), false); });
    tws.push({from, props, ms, t0: performance.now(), e: EZ[e || "io"], res}); }); }
  function twStep(now) { tws = tws.filter(t => { const k = Math.min(1, (now - t.t0) / t.ms), v = t.e(k);
    for (const p in t.props) { const a = t.from[p], b = t.props[p]; M[p] = Array.isArray(b) ? b.map((bb, i) => a[i] + (bb - a[i]) * v) : a + (b - a) * v; }
    if (k >= 1) { t.res(); return false; } return true; }); }
  const rest = ms => tw({by: 0, rot: 0, sx: 1, sy: 1, brow: 0, lh: REST.lh, rh: REST.rh, lf: REST.lf, rf: REST.rf}, ms || 260);
  async function hop(h = .22, ms = 420) { await tw({sy: .86, sx: 1.1, by: -.04}, 110); const t0 = performance.now(); tw({sy: 1.08, sx: .94, by: 0}, 160);
    await new Promise(res => (function f(t) { const k = Math.min(1, (t - t0) / ms); M.jy = 4 * h * k * (1 - k); if (k < 1) requestAnimationFrame(f); else { M.jy = 0; res(); } })(performance.now()));
    await tw({sy: .88, sx: 1.1, by: -.035}, 90); await tw({sy: 1, sx: 1, by: 0}, 170, "back"); }
  async function wave(n = 3) { await tw({rh: [.42, 1.05, .12], brow: 1}, 220);
    for (let i = 0; i < n; i++) { await tw({rh: [.58, 1.0, .12]}, 150); await tw({rh: [.36, 1.05, .12]}, 150); }
    await tw({rh: REST.rh, brow: 0}, 260); }
  async function cheer() { M.mouth = "grin"; await tw({lh: [-.42, 1.1, .12], rh: [.42, 1.1, .12], brow: 1}, 180, "o");
    await hop(.3, 460); await hop(.2, 380); await rest(300); M.mouth = "smile"; }
  async function think() { await tw({rh: [.22, .5, .3], brow: .6, rot: 6}, 260); M.lx = .5; M.ly = .6;
    await new Promise(r => setTimeout(r, 900)); await rest(260); M.lx = 0; M.ly = -.2; }
  async function point() { await tw({rh: [.62, .1, .2], brow: .5}, 220); M.lx = .7; M.ly = -.7;   // показывает вниз-вправо (на поле/кнопку)
    await new Promise(r => setTimeout(r, 1100)); await tw({rh: REST.rh, brow: 0}, 260); M.lx = 0; M.ly = -.2; }
  function talk(on) { M.talk = !!on; }
  // выход на сцену: холст-хост сам едет из-за левого края (CSS transform), Минти бежит ногами,
  // в конце — пружинка-приземление и разворот к лиду
  async function enter(ms = 1100) {
    host.style.transition = "none"; host.style.transform = "translateX(-160px)";
    M.yaw = .9; M.run = 1; void host.offsetWidth;
    host.style.transition = `transform ${ms}ms cubic-bezier(.22,.8,.3,1)`; host.style.transform = "translateX(0)";
    await new Promise(r => setTimeout(r, ms - 120));
    M.run = 0;
    await Promise.all([tw({yaw: .18}, 240), tw({sy: .88, sx: 1.1, by: -.035}, 90).then(() => tw({sy: 1, sx: 1, by: 0}, 200, "back"))]);
    host.style.transition = ""; host.style.transform = "";
  }
  function look(sx, sy) { const r = host.getBoundingClientRect(); const dx = sx - (r.left + r.width / 2), dy = sy - (r.top + r.height * .35);
    const L = Math.hypot(dx, dy) || 1; M.lx = dx / L; M.ly = -dy / L; }

  /* ── размер/цикл ── */
  function fit() { const w = host.clientWidth || 120, h = host.clientHeight || 140; R.setSize(w, h, false); CAM.aspect = w / h; CAM.updateProjectionMatrix(); }
  fit(); addEventListener("resize", fit);
  let alive = true;
  (function loop(t) { if (!alive) return; twStep(t); renderM(t); R.render(S, CAM); requestAnimationFrame(loop); })(performance.now());
  document.addEventListener("visibilitychange", () => { if (!document.hidden) fit(); });

  return {wave, hop, cheer, think, point, talk, look, rest, enter, destroy() { alive = false; R.dispose(); }};
}
