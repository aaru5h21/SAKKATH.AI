import * as THREE from 'three';
import { EffectComposer } from 'three/addons/postprocessing/EffectComposer.js';
import { RenderPass } from 'three/addons/postprocessing/RenderPass.js';
import { UnrealBloomPass } from 'three/addons/postprocessing/UnrealBloomPass.js';
import { OutputPass } from 'three/addons/postprocessing/OutputPass.js';

import { BuddyScene } from './BuddyScene.js';
import { DEFAULT_CHARACTER, buddyById } from '../core/buddies.js';

export class SceneManager {
  constructor(container, state) {
    this.container = container;
    this.state = state;
    this.clock = new THREE.Clock();
    this.elapsed = 0;
    this._camAngle = 0;
    this._camTarget = { azimuth: 0, polar: 0 };
    this._camCurrent = { azimuth: 0, polar: 0 };

    this.renderer = new THREE.WebGLRenderer({
      antialias: true,
      alpha: false,
      powerPreference: 'high-performance',
      stencil: false,
    });
    this.renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    this.renderer.setSize(window.innerWidth, window.innerHeight);
    this.renderer.setClearColor(0x000000, 1);
    this.renderer.outputColorSpace = THREE.SRGBColorSpace;
    this.renderer.toneMapping = THREE.ACESFilmicToneMapping;
    this.renderer.toneMappingExposure = 1;
    container.appendChild(this.renderer.domElement);

    this.scene = new THREE.Scene();
    this.scene.fog = new THREE.FogExp2(0x000000, 0.028);

    this.camera = new THREE.PerspectiveCamera(
      48, window.innerWidth / window.innerHeight, 0.1, 200,
    );
    this.camera.position.set(0, 0.6, 8.4);
    this.camera.lookAt(0, 0, 0);

    this.buddy = new BuddyScene();
    this.scene.add(this.buddy.group);
    this.character = DEFAULT_CHARACTER;
    this._buddyLevel = 0;
    this._lowPower = false;

    const hide = new URLSearchParams(location.search).get('hide') || '';
    this._hiddenBuddy = hide.split(',').includes('buddy');
    this.buddy.group.visible = !this._hiddenBuddy;

    this.composer = new EffectComposer(this.renderer);
    this.composer.addPass(new RenderPass(this.scene, this.camera));
    this.bloom = new UnrealBloomPass(
      new THREE.Vector2(window.innerWidth, window.innerHeight),
      0.34,
      0.30,
      0.62,
    );
    this.composer.addPass(this.bloom);
    this.composer.addPass(new OutputPass());

    this._onResize = () => this.resize();
    window.addEventListener('resize', this._onResize);
    this.running = false;
  }

  start() {
    if (this.running) return;
    this.running = true;
    this.clock.start();
    const tick = () => {
      if (!this.running) return;
      this._raf = requestAnimationFrame(tick);
      const dt = Math.min(0.05, this.clock.getDelta());
      this.elapsed += dt;
      this.update(dt, this.elapsed);
      this.composer.render();
    };
    tick();
  }

  stop() {
    this.running = false;
    if (this._raf) cancelAnimationFrame(this._raf);
  }

  update(dt, elapsed) {
    const targetAz = this._camTarget.azimuth + Math.sin(elapsed * 0.05) * 0.05;
    const targetPo = this._camTarget.polar + 0.04;
    this._camCurrent.azimuth += (targetAz - this._camCurrent.azimuth) * Math.min(1, dt * 1.4);
    this._camCurrent.polar += (targetPo - this._camCurrent.polar) * Math.min(1, dt * 1.4);

    const radius = 8.4;
    const az = this._camCurrent.azimuth;
    const po = this._camCurrent.polar;
    this.camera.position.set(
      Math.sin(az) * Math.cos(po) * radius,
      0.6 + Math.sin(po) * radius * 0.5,
      Math.cos(az) * Math.cos(po) * radius,
    );
    this.camera.lookAt(0, 0, 0);

    this.buddy.update(elapsed, this.state.assistantState, this._buddyLevel);
    if (this.onFrame) this.onFrame(dt, elapsed);
  }

  setBuddyLevel(level) {
    this._buddyLevel = Math.max(0, Math.min(1, Number(level) || 0));
  }

  setCharacter(id) {
    const next = buddyById(id) ? id : DEFAULT_CHARACTER;
    if (next === this.character && this.buddy.currentId === next) return;
    this.buddy.setCharacter(next);
    this.buddy.group.visible = !this._hiddenBuddy;
    this.character = next;
  }

  setCursorParallax(x, y) {
    this._camTarget.azimuth = -x * 0.28;
    this._camTarget.polar = y * 0.14;
  }

  setGaze(x, y) {
    this.buddy.setGaze(x, y);
  }

  setLowPower(on) {
    this._lowPower = !!on;
    this.bloom.enabled = !this._lowPower;
    this.renderer.setPixelRatio(this._lowPower
      ? 1 : Math.min(window.devicePixelRatio || 1, 2));
    this.resize();
  }

  resize() {
    const w = window.innerWidth;
    const h = window.innerHeight;
    this.camera.aspect = w / h;
    this.camera.updateProjectionMatrix();
    this.renderer.setSize(w, h);
    this.composer.setSize(w, h);
    this.bloom.setSize(w, h);
  }

  setBloom(strength) {
    this.bloom.strength = THREE.MathUtils.clamp(strength * 0.42, 0.05, 1.15);
  }

  dispose() {
    this.stop();
    window.removeEventListener('resize', this._onResize);
    this.buddy.dispose();
    this.renderer.dispose();
  }
}
