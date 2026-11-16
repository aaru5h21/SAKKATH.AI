/**
 * CursorController — hand NDC → smoothed hand position.
 *
 * Coordinate pipeline (camera → interaction):
 *   backend:  image px (0..1, y down), mirrored if configured
 *             → NDC  (−1..1, y up)  [sent as hand.cursor]
 *   frontend: NDC → raycast and camera parallax, used directly with camera
 *
 * The backend already applies an EMA; this adds a light client-side EMA so the
 * position stays smooth even if WS frames arrive unevenly.
 */
export class CursorController {
  constructor(opts = {}) {
    this.alpha = opts.alpha ?? 0.42;      // higher = more responsive
    this.visible = false;
    this.pinching = false;
    this.target = { x: 0, y: 0 };
    this.current = { x: 0, y: 0 };
    this.confidence = 0;
    this._hadFirstSample = false;
  }

  /** @param {{x:number,y:number,confidence:number,pinching:boolean}} sample */
  push(sample) {
    if (!sample) return;
    const conf = typeof sample.confidence === 'number' ? sample.confidence : 1;
    this.confidence = conf;
    if (conf <= 0.01) { this.hide(); return; }

    this.target.x = sample.x;
    this.target.y = sample.y;
    this.pinching = !!sample.pinching;
    if (!this._hadFirstSample) {
      this.current = { x: sample.x, y: sample.y };
      this._hadFirstSample = true;
    }
    this.show();
  }

  hide() {
    this.visible = false;
    this._hadFirstSample = false;
  }

  show() {
    this.visible = true;
  }

  /** Advance smoothing and return the current position. */
  update(dt) {
    const a = 1 - Math.exp(-this.alpha * 12 * Math.min(dt, 0.1) * 6);
    this.current.x += (this.target.x - this.current.x) * a;
    this.current.y += (this.target.y - this.current.y) * a;
    return this.current;
  }

  /** Smoothed NDC, ready for raycasting / parallax. */
  ndc() {
    return { x: this.current.x, y: this.current.y };
  }
}
