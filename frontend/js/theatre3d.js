// 3D auditorium built from the REAL geometry stored for each screen (screen size, row spacing,
// seat spacing, floor rake, aisle). "View from seat" places the camera at that seat's eye
// position and looks at the screen, so the perspective is what you would genuinely see.
import * as THREE from '../vendor/three.module.min.js';

const CATEGORY_COLOR = { ECONOMY: 0x5b8bb8, STANDARD: 0x2a9d8f, PREMIUM: 0x9b6bdb, RECLINER: 0xe0a82e };
const EYE_HEIGHT = 1.12;      // metres above the floor of a seated adult
const SEAT_TOP = 0.46;

export const webglAvailable = () => {
  try { const c = document.createElement('canvas'); return !!(c.getContext('webgl2') || c.getContext('webgl')); } catch { return false; }
};

export class Auditorium {
  constructor(container, show) {
    this.container = container;
    this.show = show;
    this.mode = 'overview';
    this.seats = new Map();       // seat id -> { group, cushion, back, pos, data }
    this.status = new Map();
    this.selected = new Set();
    this.viewSeatId = null;
    this.yaw = 0; this.pitch = 0;
    this.orbit = { theta: 0.55, phi: 1.05, radius: 20 };
    this.tween = null;
    this.dirty = true;
    this.disposed = false;
    this.mats = {};

    const w = container.clientWidth || 600, h = container.clientHeight || 340;
    this.renderer = new THREE.WebGLRenderer({ antialias: true, powerPreference: 'low-power' });
    this.renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    this.renderer.setSize(w, h);
    this.renderer.toneMapping = THREE.ACESFilmicToneMapping;
    this.renderer.toneMappingExposure = 1.15;
    this.renderer.domElement.className = 'view3d-canvas';
    this.renderer.domElement.setAttribute('aria-label', '3D view of the auditorium');
    container.appendChild(this.renderer.domElement);

    this.scene = new THREE.Scene();
    this.scene.background = new THREE.Color(0x07080c);
    this.camera = new THREE.PerspectiveCamera(60, w / h, 0.08, 120);

    this.computeLayout();
    this.buildRoom();
    this.buildScreen();
    this.buildSeats();
    this.bindControls();
    this.resizeObserver = new ResizeObserver(() => this.resize());
    this.resizeObserver.observe(container);
    this.showOverview(false);
    this.loop = this.loop.bind(this);
    this.raf = requestAnimationFrame(this.loop);
  }

  // ------------------------------------------------------------------ geometry
  computeLayout() {
    const s = this.show.screen;
    const byRow = new Map();
    for (const seat of this.show.seats) {
      if (!byRow.has(seat.row_index)) byRow.set(seat.row_index, []);
      byRow.get(seat.row_index).push(seat);
    }
    this.rows = byRow.size;
    this.cols = Math.max(...this.show.seats.map((x) => x.number));
    let minX = Infinity, maxX = -Infinity;
    const raw = new Map();
    for (const seat of this.show.seats) {
      const aisle = s.aisle_after_col;
      let x = (seat.number - 0.5) * s.seat_spacing_m;
      if (aisle > 0 && seat.number > aisle) x += s.aisle_width_m;
      raw.set(seat.id, x);
      minX = Math.min(minX, x); maxX = Math.max(maxX, x);
    }
    const cx = (minX + maxX) / 2;
    this.halfWidth = (maxX - minX) / 2 + s.seat_spacing_m;
    this.pos = new Map();
    let maxZ = 0, maxY = 0;
    for (const seat of this.show.seats) {
      const x = raw.get(seat.id) - cx;
      const z = s.first_row_distance_m + seat.row_index * s.row_spacing_m;
      const y = seat.row_index * s.rake_rise_m;
      this.pos.set(seat.id, new THREE.Vector3(x, y, z));
      maxZ = Math.max(maxZ, z); maxY = Math.max(maxY, y);
    }
    this.maxZ = maxZ; this.maxY = maxY;
    this.screenCenter = new THREE.Vector3(0, s.screen_bottom_m + s.screen_height_m / 2, 0);
  }

  mat(key, make) { return (this.mats[key] ||= make()); }

  buildRoom() {
    const s = this.show.screen;
    const W = Math.max(this.halfWidth * 2 + 5, s.screen_width_m + 3);
    const H = Math.max(s.screen_bottom_m + s.screen_height_m + 2.5, this.maxY + 5.5);
    const zFront = -1.2, zBack = this.maxZ + 3;
    this.room = { W, H, zFront, zBack };

    const wall = new THREE.MeshStandardMaterial({ color: 0x1b1420, roughness: 0.95, side: THREE.BackSide });
    const shell = new THREE.Mesh(new THREE.BoxGeometry(W, H, zBack - zFront), wall);
    shell.position.set(0, H / 2 - 0.2, (zBack + zFront) / 2);
    this.scene.add(shell);

    // stepped, raked floor: one platform per row
    const carpet = new THREE.MeshStandardMaterial({ color: 0x2b1520, roughness: 1 });
    const stripMat = new THREE.MeshBasicMaterial({ color: 0xffb457 });
    const stepD = s.row_spacing_m;
    for (let r = 0; r < this.rows; r++) {
      const y = r * s.rake_rise_m;
      const z = s.first_row_distance_m + r * stepD;
      const h = y + 0.12;
      const step = new THREE.Mesh(new THREE.BoxGeometry(W - 0.2, h, stepD), carpet);
      step.position.set(0, h / 2 - 0.12, z);
      this.scene.add(step);
      const strip = new THREE.Mesh(new THREE.BoxGeometry(W - 0.4, 0.025, 0.04), stripMat);
      strip.position.set(0, y + 0.01, z - stepD / 2 + 0.03);   // glowing step-edge light
      this.scene.add(strip);
    }
    const stage = new THREE.Mesh(new THREE.BoxGeometry(W - 0.2, 0.12, s.first_row_distance_m - stepD / 2 - zFront), carpet);
    stage.position.set(0, -0.18, (zFront + s.first_row_distance_m - stepD / 2) / 2);
    this.scene.add(stage);

    // aisle runner lights
    if (s.aisle_after_col > 0) {
      const aisleX = this.aisleX();
      const runner = new THREE.Mesh(new THREE.BoxGeometry(0.05, 0.02, this.maxZ - s.first_row_distance_m + stepD), new THREE.MeshBasicMaterial({ color: 0xff6b6b }));
      runner.position.set(aisleX, this.maxY / 2 + 0.2, (this.maxZ + s.first_row_distance_m) / 2);
      runner.rotation.x = -Math.atan2(this.maxY, this.maxZ - s.first_row_distance_m);
      this.scene.add(runner);
    }

    // exit signs
    const exit = new THREE.MeshBasicMaterial({ color: 0x34d399 });
    for (const sx of [-1, 1]) {
      const sign = new THREE.Mesh(new THREE.BoxGeometry(0.6, 0.22, 0.05), exit);
      sign.position.set(sx * (W / 2 - 0.4), this.maxY + 3.2, zBack - 0.1);
      this.scene.add(sign);
    }
    // acoustic wall panels
    const panel = new THREE.MeshStandardMaterial({ color: 0x2a1b30, roughness: 0.9 });
    for (const sx of [-1, 1]) {
      for (let i = 0; i < 7; i++) {
        const p = new THREE.Mesh(new THREE.BoxGeometry(0.12, H * 0.55, 1.1), panel);
        p.position.set(sx * (W / 2 - 0.08), H * 0.45, zFront + 3 + i * ((zBack - zFront - 4) / 6));
        this.scene.add(p);
      }
    }

    // lighting
    this.scene.add(new THREE.AmbientLight(0x6a6a96, 1.1));
    this.scene.add(new THREE.HemisphereLight(0x8fa4ff, 0x2a1020, 0.9));
    const hue = this.show.movie.hue;
    this.glow = new THREE.PointLight(new THREE.Color(`hsl(${hue}, 70%, 65%)`), 900, 60, 2);
    this.glow.position.set(0, this.screenCenter.y, 2.5);
    this.scene.add(this.glow);
    for (let i = 0; i < 3; i++) {
      const dl = new THREE.PointLight(0xffe2b8, 60, 22, 2);
      dl.position.set(0, H - 0.8, this.show.screen.first_row_distance_m + (i * (this.maxZ - 2)) / 2);
      this.scene.add(dl);
    }
  }

  aisleX() {
    const s = this.show.screen;
    const seatsInRow = this.show.seats.filter((x) => x.row_index === 0);
    const left = seatsInRow.find((x) => x.number === s.aisle_after_col);
    const right = seatsInRow.find((x) => x.number === s.aisle_after_col + 1);
    if (!left || !right) return 0;
    return (this.pos.get(left.id).x + this.pos.get(right.id).x) / 2;
  }

  buildScreen() {
    const s = this.show.screen;
    const cw = 1024, ch = Math.round(1024 * (s.screen_height_m / s.screen_width_m));
    const canvas = document.createElement('canvas');
    canvas.width = cw; canvas.height = ch;
    const g = canvas.getContext('2d');
    const hue = this.show.movie.hue;
    const grad = g.createLinearGradient(0, 0, cw, ch);
    grad.addColorStop(0, `hsl(${hue} 75% 42%)`);
    grad.addColorStop(0.55, `hsl(${(hue + 45) % 360} 70% 22%)`);
    grad.addColorStop(1, `hsl(${(hue + 90) % 360} 65% 12%)`);
    g.fillStyle = grad; g.fillRect(0, 0, cw, ch);
    g.fillStyle = 'rgba(255,255,255,0.07)';
    for (let i = 0; i < 9; i++) { g.beginPath(); g.arc(cw * (0.1 + i * 0.11), ch * (0.3 + 0.35 * Math.sin(i)), ch * 0.5, 0, 7); g.fill(); }
    g.fillStyle = '#fff'; g.textAlign = 'center'; g.textBaseline = 'middle';
    g.font = `700 ${Math.round(ch * 0.15)}px system-ui, sans-serif`;
    g.shadowColor = 'rgba(0,0,0,.5)'; g.shadowBlur = 18;
    this.wrapText(g, this.show.movie.title.toUpperCase(), cw / 2, ch * 0.45, cw * 0.82, ch * 0.17);
    g.font = `500 ${Math.round(ch * 0.065)}px system-ui, sans-serif`;
    g.fillStyle = 'rgba(255,255,255,.8)';
    g.fillText(`NOW SHOWING  ·  ${this.show.screen.name}`, cw / 2, ch * 0.86);
    const tex = new THREE.CanvasTexture(canvas);
    tex.colorSpace = THREE.SRGBColorSpace;
    tex.anisotropy = 4;

    const scr = new THREE.Mesh(new THREE.PlaneGeometry(s.screen_width_m, s.screen_height_m), new THREE.MeshBasicMaterial({ map: tex, toneMapped: false }));
    scr.position.copy(this.screenCenter);
    this.scene.add(scr);
    const frame = new THREE.Mesh(new THREE.BoxGeometry(s.screen_width_m + 0.5, s.screen_height_m + 0.5, 0.15), new THREE.MeshStandardMaterial({ color: 0x0a0a0d }));
    frame.position.set(0, this.screenCenter.y, -0.1);
    this.scene.add(frame);
    this.screenMesh = scr;
  }

  wrapText(g, text, x, y, maxW, lineH) {
    const words = text.split(' '); let line = ''; const lines = [];
    for (const w of words) {
      const test = line ? `${line} ${w}` : w;
      if (g.measureText(test).width > maxW && line) { lines.push(line); line = w; } else line = test;
    }
    lines.push(line);
    const top = y - ((lines.length - 1) * lineH) / 2;
    lines.forEach((l, i) => g.fillText(l, x, top + i * lineH));
  }

  buildSeats() {
    const s = this.show.screen;
    const sw = s.seat_spacing_m * 0.84;
    const cushionGeo = new THREE.BoxGeometry(sw, 0.14, 0.5);
    const backGeo = new THREE.BoxGeometry(sw, 0.5, 0.1);
    const armGeo = new THREE.BoxGeometry(0.05, 0.22, 0.46);
    this.armMat = new THREE.MeshStandardMaterial({ color: 0x15151c, roughness: 0.6 });
    for (const data of this.show.seats) {
      const p = this.pos.get(data.id);
      const group = new THREE.Group();
      const cushion = new THREE.Mesh(cushionGeo, this.seatMaterial(data.category, 'AVAILABLE'));
      cushion.position.set(0, SEAT_TOP - 0.07, 0);
      const back = new THREE.Mesh(backGeo, this.seatMaterial(data.category, 'AVAILABLE'));
      back.position.set(0, SEAT_TOP + 0.25, 0.27);
      back.rotation.x = 0.12;
      const arm = new THREE.Mesh(armGeo, this.armMat);
      arm.position.set(sw / 2 + 0.01, SEAT_TOP + 0.05, 0.02);
      group.add(cushion, back, arm);
      group.position.copy(p);
      this.scene.add(group);
      this.seats.set(data.id, { group, cushion, back, pos: p, data });
      this.status.set(data.id, data.status);
      this.paint(data.id);
    }
  }

  seatMaterial(category, state) {
    const key = `${category}:${state}`;
    return this.mat(key, () => {
      const base = CATEGORY_COLOR[category] ?? 0x888888;
      if (state === 'BOOKED') return new THREE.MeshStandardMaterial({ color: 0x3b3e4a, roughness: 0.9 });
      if (state === 'LOCKED') return new THREE.MeshStandardMaterial({ color: 0xe9a23b, emissive: 0x6b3d00, roughness: 0.7 });
      if (state === 'SELECTED') return new THREE.MeshStandardMaterial({ color: 0x34d399, emissive: 0x0f7a55, emissiveIntensity: 1.2, roughness: 0.5 });
      return new THREE.MeshStandardMaterial({ color: base, roughness: 0.65, emissive: base, emissiveIntensity: 0.12 });
    });
  }

  paint(id) {
    const seat = this.seats.get(id);
    if (!seat) return;
    let state = this.status.get(id);
    if (this.selected.has(id)) state = 'SELECTED';
    const mat = this.seatMaterial(seat.data.category, state);
    seat.cushion.material = mat; seat.back.material = mat;
    this.dirty = true;
  }

  setStatus(id, status) { this.status.set(id, status); this.paint(id); }
  setSelected(ids) {
    const before = new Set(this.selected);
    this.selected = new Set(ids);
    for (const id of new Set([...before, ...this.selected])) this.paint(id);
  }

  // ------------------------------------------------------------------ cameras
  seatEye(id) {
    const p = this.pos.get(id);
    return new THREE.Vector3(p.x, p.y + SEAT_TOP + (EYE_HEIGHT - SEAT_TOP) + 0.0, p.z + 0.12);
  }

  baseQuaternion(eye, target) {
    const m = new THREE.Matrix4().lookAt(eye, target, new THREE.Vector3(0, 1, 0));
    return new THREE.Quaternion().setFromRotationMatrix(m);
  }

  seatQuaternion() {
    const eye = this.seatEye(this.viewSeatId);
    const base = this.baseQuaternion(eye, this.screenCenter);
    const qYaw = new THREE.Quaternion().setFromAxisAngle(new THREE.Vector3(0, 1, 0), this.yaw);
    const qPitch = new THREE.Quaternion().setFromAxisAngle(new THREE.Vector3(1, 0, 0), this.pitch);
    return qYaw.multiply(base).multiply(qPitch);
  }

  overviewPose() {
    const { theta, phi, radius } = this.orbit;
    const target = new THREE.Vector3(0, 1.6 + this.maxY / 2, (this.maxZ + this.show.screen.first_row_distance_m) / 2 - 1.5);
    const pos = new THREE.Vector3(
      target.x + radius * Math.sin(phi) * Math.sin(theta),
      target.y + radius * Math.cos(phi),
      target.z + radius * Math.sin(phi) * Math.cos(theta),
    );
    return { pos, quat: this.baseQuaternion(pos, target), target };
  }

  startTween(toPos, toQuat, fov, ms = 650) {
    this.tween = { t0: performance.now(), ms, fromPos: this.camera.position.clone(), toPos, fromQuat: this.camera.quaternion.clone(), toQuat, fromFov: this.camera.fov, toFov: fov };
    this.dirty = true;
  }

  showOverview(animate = true) {
    this.mode = 'overview';
    this.orbit.radius = Math.max(this.room.zBack - this.room.zFront, this.room.W) * 0.95;
    const pose = this.overviewPose();
    if (animate) this.startTween(pose.pos, pose.quat, 55);
    else { this.camera.position.copy(pose.pos); this.camera.quaternion.copy(pose.quat); this.camera.fov = 55; this.camera.updateProjectionMatrix(); }
    this.dirty = true;
    this.onModeChange?.('overview');
  }

  viewFromSeat(id, animate = true) {
    if (!this.seats.has(id)) return null;
    this.mode = 'seat';
    this.viewSeatId = id;
    this.yaw = 0; this.pitch = 0;
    const eye = this.seatEye(id);
    const quat = this.seatQuaternion();
    if (animate) this.startTween(eye, quat, 62, 450);
    else { this.camera.position.copy(eye); this.camera.quaternion.copy(quat); this.camera.fov = 62; this.camera.updateProjectionMatrix(); }
    this.dirty = true;
    this.onModeChange?.('seat');
    return this.info(id);
  }

  info(id) {
    const seat = this.seats.get(id);
    if (!seat) return null;
    const s = this.show.screen;
    const eye = this.seatEye(id);
    const distance = eye.distanceTo(this.screenCenter);
    const planeDist = Math.max(0.5, eye.z);
    const angle = (2 * Math.atan((s.screen_width_m / 2) / planeDist) * 180) / Math.PI;
    const offCentre = Math.abs(eye.x) / (s.screen_width_m / 2);
    let verdict;
    if (angle >= 62) verdict = 'Very close: you will be looking around the screen';
    else if (angle >= 46) verdict = 'Immersive, front-section view';
    else if (angle >= 34) verdict = 'Excellent: the sweet spot for most viewers';
    else if (angle >= 26) verdict = 'Comfortable, a relaxed view from the back';
    else verdict = 'Distant: the screen will look smaller';
    if (offCentre > 0.7) verdict += ' (strong side angle)';
    else if (offCentre > 0.4) verdict += ' (slightly off-centre)';
    const rowLabel = seat.data.row, label = `${rowLabel}${seat.data.number}`;
    return { label, distance: Math.round(distance * 10) / 10, angle: Math.round(angle), verdict, category: seat.data.category };
  }

  // ------------------------------------------------------------------ interaction
  bindControls() {
    const el = this.renderer.domElement;
    el.style.touchAction = 'none';
    let drag = null;
    this.onDown = (e) => { drag = { x: e.clientX, y: e.clientY }; el.setPointerCapture?.(e.pointerId); el.classList.add('grabbing'); };
    this.onMove = (e) => {
      if (!drag) return;
      const dx = e.clientX - drag.x, dy = e.clientY - drag.y;
      drag = { x: e.clientX, y: e.clientY };
      this.tween = null;
      if (this.mode === 'seat') {
        this.yaw = THREE.MathUtils.clamp(this.yaw + dx * 0.004, -1.1, 1.1);
        this.pitch = THREE.MathUtils.clamp(this.pitch - dy * 0.003, -0.45, 0.6);
        this.camera.quaternion.copy(this.seatQuaternion());
      } else {
        this.orbit.theta -= dx * 0.006;
        this.orbit.phi = THREE.MathUtils.clamp(this.orbit.phi - dy * 0.005, 0.25, 1.45);
        const pose = this.overviewPose();
        this.camera.position.copy(pose.pos); this.camera.quaternion.copy(pose.quat);
      }
      this.dirty = true;
    };
    this.onUp = () => { drag = null; el.classList.remove('grabbing'); };
    this.onWheel = (e) => {
      e.preventDefault();
      if (this.mode === 'seat') {
        this.camera.fov = THREE.MathUtils.clamp(this.camera.fov + e.deltaY * 0.03, 35, 85);
        this.camera.updateProjectionMatrix();
      } else {
        this.orbit.radius = THREE.MathUtils.clamp(this.orbit.radius * (1 + e.deltaY * 0.001), 6, 60);
        const pose = this.overviewPose();
        this.camera.position.copy(pose.pos); this.camera.quaternion.copy(pose.quat);
      }
      this.dirty = true;
    };
    el.addEventListener('pointerdown', this.onDown);
    el.addEventListener('pointermove', this.onMove);
    window.addEventListener('pointerup', this.onUp);
    el.addEventListener('wheel', this.onWheel, { passive: false });
  }

  resize() {
    if (this.disposed) return;
    const w = this.container.clientWidth, h = this.container.clientHeight;
    if (!w || !h) return;
    this.renderer.setSize(w, h);
    this.camera.aspect = w / h;
    this.camera.updateProjectionMatrix();
    this.dirty = true;
  }

  loop(now) {
    if (this.disposed) return;
    this.raf = requestAnimationFrame(this.loop);
    if (this.tween) {
      const t = Math.min(1, (performance.now() - this.tween.t0) / this.tween.ms);
      const e = t < 0.5 ? 2 * t * t : 1 - Math.pow(-2 * t + 2, 2) / 2;
      this.camera.position.lerpVectors(this.tween.fromPos, this.tween.toPos, e);
      this.camera.quaternion.slerpQuaternions(this.tween.fromQuat, this.tween.toQuat, e);
      this.camera.fov = this.tween.fromFov + (this.tween.toFov - this.tween.fromFov) * e;
      this.camera.updateProjectionMatrix();
      if (t >= 1) this.tween = null;
      this.dirty = true;
    }
    if (this.dirty) { this.renderer.render(this.scene, this.camera); this.dirty = false; this.frames = (this.frames || 0) + 1; }
  }

  dispose() {
    this.disposed = true;
    cancelAnimationFrame(this.raf);
    this.resizeObserver.disconnect();
    window.removeEventListener('pointerup', this.onUp);
    this.scene.traverse((o) => { o.geometry?.dispose?.(); });
    Object.values(this.mats).forEach((m) => m.dispose());
    this.renderer.dispose();
    this.renderer.domElement.remove();
  }
}
