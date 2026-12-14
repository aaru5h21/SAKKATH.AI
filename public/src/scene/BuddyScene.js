import * as THREE from 'three';
import { BUDDIES } from '../core/buddies.js';

const RM = typeof matchMedia !== 'undefined' && matchMedia('(prefers-reduced-motion: reduce)').matches;

const GRAD = new THREE.DataTexture(new Uint8Array([70, 150, 255]), 3, 1, THREE.RedFormat);
GRAD.minFilter = GRAD.magFilter = THREE.NearestFilter;
GRAD.needsUpdate = true;
const toonCache = new Map();
const toon = (c, flat) => {
  const k = c + (flat ? 'f' : '');
  if (!toonCache.has(k)) toonCache.set(k, new THREE.MeshToonMaterial({ color: c, gradientMap: GRAD, flatShading: !!flat }));
  return toonCache.get(k);
};
const INK = new THREE.MeshBasicMaterial({ color: 0x0b0b12, side: THREE.BackSide });
const basic = (c) => new THREE.MeshBasicMaterial({ color: c });

function part(geo, color, ol = 0.045, flat = false) {
  const m = new THREE.Mesh(geo, toon(color, flat));
  if (ol) {
    const o = new THREE.Mesh(geo, INK);
    o.scale.setScalar(1 + ol);
    m.add(o);
  }
  return m;
}
const ball = (r, color, ol = 0.05) => part(new THREE.SphereGeometry(r, 24, 16), color, ol);

function face(parent, o) {
  const {
    x = 0, y = 0, z = 0.5, gap = 0.25, r = 0.13, my = -0.2,
    mz = null, mw = 0.1, white = 0xffffff, pupil = 0x15121a,
  } = o;
  const eyes = [];
  const pupils = [];
  for (const s of [-1, 1]) {
    const g = new THREE.Group();
    g.position.set(x + s * gap, y, z);
    const w = new THREE.Mesh(new THREE.SphereGeometry(r, 20, 14), basic(white));
    const p = new THREE.Mesh(new THREE.SphereGeometry(r * 0.62, 16, 12), basic(pupil));
    p.position.z = r * 0.5;
    const h = new THREE.Mesh(new THREE.SphereGeometry(r * 0.2, 8, 8), basic(0xffffff));
    h.position.set(r * 0.2, r * 0.25, r * 1.05);
    g.add(w, p, h);
    parent.add(g);
    eyes.push(g);
    pupils.push(p);
  }
  const mouth = new THREE.Mesh(new THREE.SphereGeometry(1, 16, 12), basic(0x2a0f1a));
  mouth.position.set(x, my, mz === null ? z - 0.02 : mz);
  mouth.scale.set(mw, 0.02, 0.03);
  parent.add(mouth);
  return {
    set(open, blink, lx, ly) {
      for (let i = 0; i < 2; i += 1) {
        eyes[i].scale.y = 1 - blink * 0.92;
        pupils[i].position.x = lx * r * 0.32;
        pupils[i].position.y = ly * r * 0.32;
      }
      mouth.scale.y = 0.02 + open * mw * 0.9;
    },
  };
}

function makeOrb() {
  const root = new THREE.Group();
  const shell = new THREE.Mesh(
    new THREE.SphereGeometry(1.2, 48, 32),
    new THREE.MeshPhysicalMaterial({
      color: 0x9fe6f7, transparent: true, opacity: 0.28, roughness: 0.08,
      clearcoat: 1, side: THREE.DoubleSide, depthWrite: false,
    }),
  );
  const wire = new THREE.Mesh(
    new THREE.IcosahedronGeometry(1.24, 2),
    new THREE.MeshBasicMaterial({
      color: 0x5ED3F3, wireframe: true, transparent: true, opacity: 0.22,
    }),
  );
  const core = new THREE.Mesh(
    new THREE.SphereGeometry(0.62, 32, 24),
    new THREE.MeshStandardMaterial({
      color: 0xe9fdff, emissive: 0x5ED3F3, emissiveIntensity: 0.7, roughness: 0.4,
    }),
  );
  const f = face(core, {
    z: 0.54, gap: 0.2, y: 0.08, r: 0.1, my: -0.14, mw: 0.12,
    white: 0x0b2a35, pupil: 0x5ED3F3,
  });
  const n = 110;
  const pos = new Float32Array(n * 3);
  for (let i = 0; i < n; i += 1) {
    const a = Math.sin(i * 12.9898) * 43758.5453;
    const u = (a - Math.floor(a)) * 2 - 1;
    const th = i * 2.399963;
    const rr = 1.45 + ((i * 37) % 10) * 0.05;
    const s = Math.sqrt(1 - u * u);
    pos.set([rr * s * Math.cos(th), rr * u, rr * s * Math.sin(th)], i * 3);
  }
  const pg = new THREE.BufferGeometry();
  pg.setAttribute('position', new THREE.BufferAttribute(pos, 3));
  const pts = new THREE.Points(pg, new THREE.PointsMaterial({ color: 0xFFD60A, size: 0.045 }));
  root.add(core, shell, wire, pts);
  return {
    root, face: f, baseY: 0.15,
    update(t, st, lvl) {
      pts.rotation.y = t * 0.35;
      pts.rotation.x = Math.sin(t * 0.3) * 0.2;
      wire.rotation.y = -t * 0.2;
      wire.rotation.z = t * 0.1;
      const k = st === 'speaking' ? 1 + lvl * 0.14
        : st === 'thinking' ? 1 + Math.sin(t * 6) * 0.04
          : 1 + Math.sin(t * 1.6) * 0.02;
      core.scale.setScalar(k);
      core.material.emissiveIntensity = st === 'listening' ? 1.3
        : st === 'thinking' ? 0.9 + Math.sin(t * 7) * 0.4
          : 0.6 + lvl * 0.7;
      shell.material.opacity = 0.24 + (st === 'listening' ? 0.12 : 0);
    },
  };
}

function makeAnabe() {
  const root = new THREE.Group();
  const body = part(new THREE.CapsuleGeometry(0.55, 0.5, 8, 20), 0xf6e7c8);
  body.position.y = -0.1;
  const capG = new THREE.Group();
  capG.position.y = 0.95;
  const cap = part(new THREE.SphereGeometry(1, 32, 24), 0xff5d3b, 0.04);
  cap.scale.set(1.25, 0.8, 1.25);
  capG.add(cap);
  for (const [th, ph] of [[0.45, 0.3], [0.6, 2.1], [0.95, 3.9], [0.9, 1.1], [1.0, 5.1], [0.4, 4.8], [0.95, 2.9]]) {
    const s = ball(0.17, 0xffffff, 0);
    s.position.set(
      1.25 * Math.sin(th) * Math.cos(ph) * 0.98,
      0.8 * Math.cos(th) * 0.98,
      1.25 * Math.sin(th) * Math.sin(ph) * 0.98,
    );
    s.scale.y = 0.7;
    capG.add(s);
  }
  const f = face(body, { z: 0.5, gap: 0.2, y: 0.05, r: 0.11, my: -0.2, mw: 0.1 });
  const footL = ball(0.2, 0xe9d3a6);
  const footR = ball(0.2, 0xe9d3a6);
  footL.position.set(-0.28, -0.98, 0.12);
  footR.position.set(0.28, -0.98, 0.12);
  footL.scale.set(1.1, 0.7, 1.3);
  footR.scale.set(1.1, 0.7, 1.3);
  const armL = ball(0.14, 0xf6e7c8);
  const armR = ball(0.14, 0xf6e7c8);
  armL.position.set(-0.62, -0.2, 0.05);
  armR.position.set(0.62, -0.2, 0.05);
  root.add(body, capG, footL, footR, armL, armR);
  return {
    root, face: f, baseY: 0,
    update(t, st, lvl) {
      capG.rotation.z = Math.sin(t * 2) * 0.04 + (st === 'speaking' ? Math.sin(t * 12) * 0.06 * lvl : 0);
      capG.rotation.x = st === 'listening' ? -0.14 : st === 'thinking' ? Math.sin(t * 3) * 0.06 : 0;
      capG.position.y = 0.95 + (st === 'speaking' ? lvl * 0.07 : 0);
      footL.position.y = -0.98 + Math.max(0, Math.sin(t * 3)) * 0.08;
      footR.position.y = -0.98 + Math.max(0, -Math.sin(t * 3)) * 0.08;
      const w = st === 'speaking' ? 0.9 : st === 'thinking' ? 0.3 : 0.15;
      armL.position.y = -0.2 + Math.sin(t * 5) * 0.12 * w * 2;
      armR.position.y = -0.2 + Math.sin(t * 5 + 2) * 0.12 * w * 2;
      root.scale.y = 1 + (st === 'speaking' ? Math.sin(t * 10) * 0.025 * lvl : 0);
    },
  };
}

function makeAshta() {
  const root = new THREE.Group();
  const head = part(new THREE.SphereGeometry(0.95, 32, 24), 0xb77bff);
  head.position.y = 0.5;
  head.scale.y = 1.08;
  const f = face(head, { z: 0.82, gap: 0.34, y: -0.02, r: 0.22, my: -0.42, mz: 0.88, mw: 0.14 });
  for (const s of [-1, 1]) {
    const ch = ball(0.15, 0xff8fb8, 0);
    ch.position.set(s * 0.62, -0.28, 0.68);
    ch.scale.set(1.2, 0.7, 0.6);
    head.add(ch);
  }
  const tents = [];
  for (let i = 0; i < 8; i += 1) {
    const a = (i / 8) * Math.PI * 2;
    const chain = [];
    for (let j = 0; j < 7; j += 1) {
      const m = ball(0.25 - j * 0.026, j % 2 ? 0xa166f0 : 0xb77bff, 0.07);
      root.add(m);
      chain.push(m);
    }
    tents.push({ a, chain });
  }
  root.add(head);
  return {
    root, face: f, baseY: 0,
    update(t, st, lvl) {
      const amp = st === 'speaking' ? 1.7 : st === 'thinking' ? 1.3 : 1;
      const sp = st === 'thinking' ? 3.5 : 2;
      tents.forEach((T, i) => {
        const dx = Math.cos(T.a);
        const dz = Math.sin(T.a);
        const px = -dz;
        const pz = dx;
        T.chain.forEach((m, j) => {
          const out = 0.62 + 0.2 * j * (1 + j * 0.12);
          const sw = Math.sin(t * sp + j * 0.6 + i * 1.1) * 0.07 * j * amp;
          let y = -0.35 - 0.17 * j;
          const r = 0.25 - j * 0.026;
          if (y < -1.3 + r) y = -1.3 + r + Math.max(0, Math.sin(t * 2 + i + j)) * 0.03 * amp;
          m.position.set(dx * out + px * sw, y, dz * out + pz * sw);
        });
      });
      head.rotation.z = Math.sin(t * 1.3) * 0.05 + (st === 'thinking' ? Math.sin(t * 0.9) * 0.1 : 0);
      head.scale.set(1 + (st === 'speaking' ? lvl * 0.03 : 0), 1.08 + Math.sin(t * 1.8) * 0.015, 1);
    },
  };
}

function makeHaavu() {
  const root = new THREE.Group();
  const N = 16;
  const segs = [];
  for (let i = 1; i <= N; i += 1) {
    const s = i / N;
    const r = 0.4 * (1 - s * 0.78) + 0.05;
    const m = ball(r, i % 3 === 0 ? 0x8af0b8 : i % 2 ? 0x2fbf72 : 0x3ddc84, 0.06);
    m.userData.r = r;
    root.add(m);
    segs.push(m);
  }
  const head = part(new THREE.SphereGeometry(0.52, 28, 20), 0x4ee08f);
  head.scale.set(1.1, 0.85, 1.2);
  const f = face(head, { z: 0.44, gap: 0.27, y: 0.14, r: 0.15, my: -0.16, mz: 0.5, mw: 0.12 });
  const tongue = new THREE.Group();
  tongue.position.set(0, -0.2, 0.5);
  const tm = basic(0xff3b5c);
  const t1 = new THREE.Mesh(new THREE.BoxGeometry(0.06, 0.02, 0.4), tm);
  t1.position.z = 0.2;
  const t2 = new THREE.Mesh(new THREE.BoxGeometry(0.03, 0.02, 0.16), tm);
  t2.position.set(-0.05, 0, 0.46);
  t2.rotation.y = 0.5;
  const t3 = new THREE.Mesh(new THREE.BoxGeometry(0.03, 0.02, 0.16), tm);
  t3.position.set(0.05, 0, 0.46);
  t3.rotation.y = -0.5;
  tongue.add(t1, t2, t3);
  head.add(tongue);
  root.add(head);
  const P = (i, t) => {
    const s = i / N;
    const w = i * 0.6 + t * 1.3;
    return [
      0.55 * Math.sin(w) * Math.pow(s, 0.8),
      0.95 - i * 0.135,
      0.3 * Math.cos(w) * Math.pow(s, 0.8) - 0.1,
    ];
  };
  return {
    root, face: f, baseY: 0,
    update(t, st, lvl) {
      const tt = st === 'thinking' ? t * 1.8 : t;
      segs.forEach((m, k) => {
        const p = P(k + 1, tt);
        m.position.set(p[0], Math.max(p[1], -1.25 + m.userData.r), p[2]);
      });
      const h = P(0, tt);
      head.position.set(h[0] * 0.6, h[1] + (st === 'listening' ? 0.12 : 0), h[2] + 0.1);
      head.rotation.z = Math.sin(tt * 1.3) * 0.12;
      head.rotation.x = st === 'listening' ? -0.12 : 0;
      tongue.scale.z = 0.25 + 0.75 * Math.abs(Math.sin(t * (st === 'speaking' ? 9 : 2.2)));
    },
  };
}

function makeKallu() {
  const root = new THREE.Group();
  const body = part(new THREE.IcosahedronGeometry(1.1, 1), 0x7d8aa6, 0.04, true);
  body.scale.set(1.05, 0.95, 0.95);
  const mossG = new THREE.Group();
  for (const [x, y, z, s] of [[-0.4, 0.95, 0.1, 0.3], [0, 1.05, -0.1, 0.34], [0.38, 0.92, 0.12, 0.26]]) {
    const m = part(new THREE.IcosahedronGeometry(s, 1), 0x6fcf6b, 0.06, true);
    m.position.set(x, y, z);
    mossG.add(m);
  }
  const sprout = part(new THREE.ConeGeometry(0.07, 0.3, 6), 0x4bb558, 0.08);
  sprout.position.set(0, 1.4, -0.1);
  const cm = new THREE.MeshStandardMaterial({
    color: 0x7ff2ff, emissive: 0x2ad8ff, emissiveIntensity: 1,
    flatShading: true, roughness: 0.2,
  });
  const c1 = new THREE.Mesh(new THREE.ConeGeometry(0.2, 0.7, 5), cm);
  c1.position.set(0.8, 0.65, -0.25);
  c1.rotation.z = -0.5;
  const c2 = new THREE.Mesh(new THREE.ConeGeometry(0.12, 0.42, 5), cm);
  c2.position.set(0.98, 0.35, 0);
  c2.rotation.z = -0.9;
  const f = face(body, { z: 0.93, gap: 0.32, y: 0.22, r: 0.11, my: -0.08, mz: 0.97, mw: 0.12 });
  const bm = basic(0x1c2233);
  for (const s of [-1, 1]) {
    const b = new THREE.Mesh(new THREE.BoxGeometry(0.36, 0.08, 0.1), bm);
    b.position.set(s * 0.32, 0.4, 0.97);
    b.rotation.z = s * -0.18;
    body.add(b);
  }
  const armL = part(new THREE.IcosahedronGeometry(0.34, 1), 0x6c7894, 0.05, true);
  const armR = part(new THREE.IcosahedronGeometry(0.34, 1), 0x6c7894, 0.05, true);
  armL.position.set(-1.1, -0.25, 0.1);
  armR.position.set(1.1, -0.25, 0.1);
  const legL = part(new THREE.IcosahedronGeometry(0.4, 1), 0x5f6b86, 0.05, true);
  const legR = part(new THREE.IcosahedronGeometry(0.4, 1), 0x5f6b86, 0.05, true);
  legL.position.set(-0.5, -0.98, 0.2);
  legR.position.set(0.5, -0.98, 0.2);
  root.add(body, mossG, sprout, c1, c2, armL, armR, legL, legR);
  return {
    root, face: f, baseY: 0.1,
    update(t, st, lvl) {
      const br = 1 + Math.sin(t * 1.1) * 0.012;
      body.scale.set(1.05 * br, 0.95 * br, 0.95);
      const hop = st === 'speaking' ? Math.max(0, Math.sin(t * 7)) * 0.08 * (0.4 + lvl) : 0;
      body.position.y = hop;
      mossG.position.y = hop;
      sprout.position.y = 1.4 + hop;
      sprout.rotation.z = Math.sin(t * 2) * 0.12;
      cm.emissiveIntensity = st === 'thinking' ? 1 + Math.sin(t * 9) * 0.8
        : st === 'speaking' ? 1.2 + lvl
          : 0.9 + Math.sin(t * 1.5) * 0.2;
      armL.position.y = -0.25 + hop + (st === 'speaking' ? Math.sin(t * 7) * 0.08 : 0);
      armR.position.y = -0.25 + hop + (st === 'speaking' ? Math.sin(t * 7 + 1.5) * 0.08 : 0);
      if (st === 'thinking') {
        armL.position.set(-0.45, -0.1, 0.85);
        armR.position.set(0.45, -0.1, 0.85);
      } else {
        armL.position.x = -1.1;
        armR.position.x = 1.1;
        armL.position.z = armR.position.z = 0.1;
      }
    },
  };
}

const BUILD = [makeOrb, makeAnabe, makeAshta, makeHaavu, makeKallu];
const BUILD_IDS = BUDDIES.map((buddy) => buddy.id);
const FLOOR = -1.32;
const BUDDY_SCALE = 1.35;
const ease = (x) => {
  const c1 = 1.70158;
  const c3 = c1 + 1;
  return 1 + c3 * Math.pow(x - 1, 3) + c1 * Math.pow(x - 1, 2);
};

export class BuddyScene {
  constructor() {
    this.group = new THREE.Group();
    this.stage = new THREE.Group();
    this.stage.scale.setScalar(BUDDY_SCALE);
    this.stage.position.y = (1 - BUDDY_SCALE) * FLOOR;
    this.group.add(this.stage);

    this.group.add(new THREE.AmbientLight(0xffffff, 1.1));
    this.sun = new THREE.DirectionalLight(0xffffff, 2.6);
    this.sun.position.set(3, 5, 4);
    this.group.add(this.sun);
    this.rim = new THREE.PointLight(0x5ED3F3, 40, 12);
    this.rim.position.set(-3, 2, -2);
    this.group.add(this.rim);

    this.shadow = new THREE.Mesh(
      new THREE.CircleGeometry(1.5, 48),
      new THREE.MeshBasicMaterial({ color: 0x000000, transparent: true, opacity: 0.4 }),
    );
    this.shadow.rotation.x = -Math.PI / 2;
    this.shadow.position.y = FLOOR;
    this.shadow.scale.setScalar(BUDDY_SCALE);
    this.group.add(this.shadow);

    this.ringMat = new THREE.MeshBasicMaterial({
      color: 0x5ED3F3, transparent: true, opacity: 0.7, side: THREE.DoubleSide,
    });
    this.ring = new THREE.Mesh(new THREE.RingGeometry(1.72, 1.78, 72), this.ringMat);
    this.ring.rotation.x = -Math.PI / 2;
    this.ring.position.y = FLOOR + 0.01;
    this.ring.scale.setScalar(BUDDY_SCALE);
    this.group.add(this.ring);

    this.pulseMat = new THREE.MeshBasicMaterial({
      color: 0x5ED3F3, transparent: true, opacity: 0, side: THREE.DoubleSide,
    });
    this.pulse = new THREE.Mesh(new THREE.RingGeometry(1.72, 1.77, 72), this.pulseMat);
    this.pulse.rotation.x = -Math.PI / 2;
    this.pulse.position.y = FLOOR + 0.01;
    this.pulse.scale.setScalar(BUDDY_SCALE);
    this.group.add(this.pulse);

    const n = 220;
    const p = new Float32Array(n * 3);
    for (let i = 0; i < n; i += 1) {
      const a = Math.sin(i * 78.233) * 43758.5453;
      const b = Math.sin(i * 12.9898) * 24634.6345;
      const c = Math.sin(i * 39.346) * 9871.123;
      p[i * 3] = ((a - Math.floor(a)) - 0.5) * 18;
      p[i * 3 + 1] = ((b - Math.floor(b)) - 0.5) * 11;
      p[i * 3 + 2] = -3 - (c - Math.floor(c)) * 6;
    }
    const g = new THREE.BufferGeometry();
    g.setAttribute('position', new THREE.BufferAttribute(p, 3));
    this.stars = new THREE.Points(g, new THREE.PointsMaterial({
      color: 0xFFE98A, size: 0.05, transparent: true, opacity: 0.8,
    }));
    this.group.add(this.stars);

    this.current = null;
    this.currentId = null;
    this._lvl = 0;
    this._lastNow = performance.now();
    this._switchAt = 0;
    this._blinkAt = 2;
    this._blinkV = 0;
    this._gaze = { x: 0, y: 0 };
    this._gazeEnabled = false;

    this.setCharacter(BUILD_IDS[0]);
  }

  setGaze(x, y) {
    this._gaze.x = Math.max(-1, Math.min(1, Number(x) || 0));
    this._gaze.y = Math.max(-1, Math.min(1, Number(y) || 0));
    this._gazeEnabled = true;
  }

  setAccent(hex) {
    const col = new THREE.Color(hex || BUDDIES[0].accent);
    this.ringMat.color.copy(col);
    this.pulseMat.color.copy(col);
    this.rim.color.copy(col);
  }

  setCharacter(id) {
    const index = Math.max(0, BUILD_IDS.indexOf(id));
    const nextId = BUILD_IDS[index];
    if (nextId === this.currentId) return;
    if (this.current) {
      this.stage.remove(this.current.root);
      this.current.root.traverse((obj) => {
        if (obj.geometry) obj.geometry.dispose();
      });
    }
    this.current = BUILD[index]();
    this.currentId = nextId;
    this.stage.add(this.current.root);
    this.setAccent(BUDDIES[index]?.accent);
    this._switchAt = performance.now();
  }

  update(elapsed, stateName = 'IDLE', level = 0) {
    const state = String(stateName || 'IDLE').toLowerCase();
    const now = performance.now();
    const t = elapsed;
    const dt = Math.min(0.05, (now - this._lastNow) / 1000);
    this._lastNow = now;

    const talk = state === 'speaking';
    const target = talk
      ? 0.45 + 0.55 * Math.abs(Math.sin(t * 13) * Math.sin(t * 4.7 + 1))
      : Math.max(0, Math.min(1, Number(level) || 0));
    this._lvl += (target - this._lvl) * Math.min(1, dt * 14);

    if (t > this._blinkAt) {
      this._blinkV = 1;
      this._blinkAt = t + 2.5 + Math.random() * 2.5;
    }
    this._blinkV = Math.max(0, this._blinkV - dt * 7);
    const blink = Math.sin(this._blinkV * Math.PI);
    let lx = Math.sin(t * 0.5) * 0.3;
    let ly = 0;
    if (state === 'thinking') {
      lx = Math.sin(t * 1.1) * 0.7;
      ly = 0.6;
    }
    if (state === 'listening') {
      lx = 0;
      ly = -0.1;
    }
    if (this._gazeEnabled && state !== 'speaking') {
      lx = lx * 0.25 + this._gaze.x * 0.75;
      ly = ly * 0.25 + this._gaze.y * 0.75;
    }

    const r = this.current.root;
    const pop = Math.min(1, (now - this._switchAt) / 650);
    const sc = Math.max(0.001, ease(pop));
    r.scale.setScalar(sc);
    const bob = RM ? 0 : Math.sin(t * 1.6) * 0.06 + (talk ? Math.abs(Math.sin(t * 7)) * this._lvl * 0.06 : 0);
    r.position.y = this.current.baseY + bob;
    r.rotation.x += ((state === 'listening' ? 0.1 : 0) - r.rotation.x) * Math.min(1, dt * 6);
    r.rotation.z += ((state === 'thinking' ? Math.sin(t * 1.1) * 0.07 : 0) - r.rotation.z) * Math.min(1, dt * 6);
    r.rotation.y = Math.sin(t * 0.4) * 0.12;

    this.current.update(t, state, this._lvl);
    if (this.current.face) this.current.face.set(this._lvl, blink, lx, ly);

    this.shadow.scale.setScalar(BUDDY_SCALE * (1 - bob * 1.5));
    this.ring.rotation.z = t * 0.2;
    const pa = state === 'listening' ? (t * 0.9) % 1 : talk ? (t * 1.6) % 1 : 0;
    this.pulse.scale.setScalar(BUDDY_SCALE * (1 + pa * 0.55));
    this.pulseMat.opacity = (state === 'listening' || talk) ? (1 - pa) * 0.6 : 0;
    this.ringMat.opacity = state === 'thinking' ? 0.35 + Math.abs(Math.sin(t * 5)) * 0.5 : 0.7;
    this.stars.rotation.y = t * 0.01;
  }

  dispose() {
    this.group.traverse((obj) => {
      if (obj.geometry) obj.geometry.dispose();
    });
  }
}
