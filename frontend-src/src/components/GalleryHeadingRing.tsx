/**
 * Gallery Heading — 3D tilted orbiting tile ring around a two-line editorial headline.
 *
 * Source: ThreeUI Community · https://threeui.com · MIT License (Meng To / Design+Code)
 * Component page: https://threeui.com/component/gallery-heading
 *
 * Twelve 4:3 plates — one flat colour each, shaded by a procedural fBM noise field
 * rather than a gradient — orbiting a centered two-line headline with depth interleaving.
 */

import React, { useEffect, useRef } from 'react';

export interface GalleryHeadingRingProps {
  line1: string;
  line2: string;
  /** Slow down motion gently when an overlay modal is open so the background stays calm. */
  dimmed?: boolean;
  className?: string;
}

interface RingConfig {
  ratio: number;
  axis: number;
  n: number;
  tileW: number;
  tileH: number;
  radius: number;
  dist: number;
  phase: number;
}

const RING: RingConfig = {
  ratio: 0.445,
  axis: 20.5,
  n: 12,
  tileW: 0.54,
  tileH: 0.405, // exact 4:3 plate ratio
  radius: 0.19,
  dist: 12.5,
  phase: 93,
};

const BASE_DUR = 18.0; // seconds per full revolution
const TS_W = 320;
const TS_H = 240; // 4:3 texture resolution
const HEAD_FONT_STACK =
  '"Inter", "Helvetica Neue", Helvetica, "PingFang SC", "Microsoft YaHei", system-ui, sans-serif';

type Vec3 = [number, number, number];

/**
 * Twelve rich macaron pastel matte colours tuned to match the tonal weight of the
 * corner botanical flowers and foliage, shaded by a procedural fBM noise field.
 */
interface PlateSpec {
  base: [number, number, number];
  noiseAmp: number;
  seed: number;
}

const PLATES: PlateSpec[] = [
  { base: [236, 146, 166], noiseAmp: 20, seed: 101 }, // 0: coral sakura pink
  { base: [104, 182, 156], noiseAmp: 20, seed: 211 }, // 1: botanical mint green
  { base: [238, 192, 82], noiseAmp: 20, seed: 307 },  // 2: warm mango-lemon yellow
  { base: [106, 170, 214], noiseAmp: 20, seed: 409 }, // 3: clear sky macaron blue
  { base: [156, 134, 212], noiseAmp: 20, seed: 521 }, // 4: rich lavender
  { base: [238, 154, 108], noiseAmp: 20, seed: 613 }, // 5: warm peach coral
  { base: [126, 182, 122], noiseAmp: 20, seed: 719 }, // 6: pistachio leaf green
  { base: [224, 122, 156], noiseAmp: 20, seed: 823 }, // 7: rose hibiscus pink
  { base: [82, 174, 184], noiseAmp: 20, seed: 929 },  // 8: sea-salt cyan teal
  { base: [184, 134, 202], noiseAmp: 20, seed: 1031 }, // 9: taro lilac
  { base: [222, 166, 114], noiseAmp: 20, seed: 1129 }, // 10: warm caramel apricot
  { base: [118, 148, 214], noiseAmp: 20, seed: 1237 }, // 11: periwinkle blue
];

function makeCanvas(w: number, h: number): HTMLCanvasElement {
  const c = document.createElement('canvas');
  c.width = w;
  c.height = h;
  return c;
}

function hash2D(ix: number, iy: number, seed: number): number {
  let n = Math.imul(ix, 374761393) + Math.imul(iy, 668265263) + Math.imul(seed, 1442695041);
  n = (n ^ (n >>> 13)) >>> 0;
  n = Math.imul(n, 1274126177) >>> 0;
  return ((n ^ (n >>> 16)) >>> 0) / 4294967296;
}

function smoothstep(t: number): number {
  return t * t * (3 - 2 * t);
}

function valueNoise2D(x: number, y: number, seed: number): number {
  const ix = Math.floor(x);
  const iy = Math.floor(y);
  const fx = smoothstep(x - ix);
  const fy = smoothstep(y - iy);

  const v00 = hash2D(ix, iy, seed);
  const v10 = hash2D(ix + 1, iy, seed);
  const v01 = hash2D(ix, iy + 1, seed);
  const v11 = hash2D(ix + 1, iy + 1, seed);

  const nx0 = v00 + (v10 - v00) * fx;
  const nx1 = v01 + (v11 - v01) * fx;
  return nx0 + (nx1 - nx0) * fy;
}

/** 4-octave fractal Brownian motion for organic plaster / matte cloud texture. */
function fbm(x: number, y: number, seed: number): number {
  let sum = 0;
  let amp = 0.52;
  let freq = 1;
  let norm = 0;
  for (let o = 0; o < 4; o += 1) {
    sum += amp * valueNoise2D(x * freq, y * freq, seed + o * 97);
    norm += amp;
    amp *= 0.5;
    freq *= 2.05;
  }
  return sum / norm;
}

function clampByte(v: number): number {
  return v < 0 ? 0 : v > 255 ? 255 : Math.round(v);
}

function buildPlateCanvas(spec: PlateSpec, backSide: boolean): HTMLCanvasElement | null {
  const c = makeCanvas(TS_W, TS_H);
  const ctx = c.getContext('2d');
  if (!ctx) return null;

  const img = ctx.createImageData(TS_W, TS_H);
  const data = img.data;
  const [br, bg, bb] = spec.base;
  const darken = backSide ? 0.82 : 1.0;
  const amp = spec.noiseAmp * (backSide ? 0.84 : 1.0);

  for (let py = 0; py < TS_H; py += 1) {
    const ny = (py / TS_H) * 3.8;
    for (let px = 0; px < TS_W; px += 1) {
      const nx = (px / TS_W) * 5.0;
      // Domain-warped organic cloud field (no directional gradient)
      const warpX = fbm(nx + 3.1, ny + 1.7, spec.seed + 17) * 0.9;
      const warpY = fbm(nx + 7.4, ny + 5.2, spec.seed + 53) * 0.9;
      const field = fbm(nx + warpX, ny + warpY, spec.seed) - 0.5;
      const fineGrain = (hash2D(px, py, spec.seed + 313) - 0.5) * 9;
      const delta = field * amp * 2.1 + fineGrain;

      const idx = (py * TS_W + px) * 4;
      data[idx] = clampByte(br * darken + delta);
      data[idx + 1] = clampByte(bg * darken + delta);
      data[idx + 2] = clampByte(bb * darken + delta);
      data[idx + 3] = 255;
    }
  }

  ctx.putImageData(img, 0, 0);
  return c;
}

function roundRectPath(
  ctx: CanvasRenderingContext2D,
  w: number,
  h: number,
  r: number,
): void {
  ctx.beginPath();
  ctx.moveTo(-w / 2 + r, -h / 2);
  ctx.lineTo(w / 2 - r, -h / 2);
  ctx.quadraticCurveTo(w / 2, -h / 2, w / 2, -h / 2 + r);
  ctx.lineTo(w / 2, h / 2 - r);
  ctx.quadraticCurveTo(w / 2, h / 2, w / 2 - r, h / 2);
  ctx.lineTo(-w / 2 + r, h / 2);
  ctx.quadraticCurveTo(-w / 2, h / 2, -w / 2, h / 2 - r);
  ctx.lineTo(-w / 2, -h / 2 + r);
  ctx.quadraticCurveTo(-w / 2, -h / 2, -w / 2 + r, -h / 2);
  ctx.closePath();
}

interface TextureSet {
  front: HTMLCanvasElement[];
  back: HTMLCanvasElement[];
}

let cachedTextures: TextureSet | null = null;

function getTextures(): TextureSet | null {
  if (cachedTextures) return cachedTextures;
  const front: HTMLCanvasElement[] = [];
  const back: HTMLCanvasElement[] = [];

  for (const spec of PLATES) {
    const f = buildPlateCanvas(spec, false);
    const b = buildPlateCanvas(spec, true);
    if (!f || !b) return null;
    front.push(f);
    back.push(b);
  }

  cachedTextures = { front, back };
  return cachedTextures;
}

function buildRingBasis(axisDeg: number, ratio: number): { U: Vec3; V: Vec3; AXIS: Vec3 } {
  const ax = (axisDeg * Math.PI) / 180;
  const cf = ratio;
  const sf = Math.sqrt(Math.max(0, 1 - cf * cf));
  const U: Vec3 = [Math.cos(ax), Math.sin(ax), 0];
  const V: Vec3 = [-Math.sin(ax) * cf, Math.cos(ax) * cf, sf];
  const AXIS: Vec3 = [
    U[1] * V[2] - U[2] * V[1],
    U[2] * V[0] - U[0] * V[2],
    U[0] * V[1] - U[1] * V[0],
  ];
  return { U, V, AXIS };
}

export const GalleryHeadingRing: React.FC<GalleryHeadingRingProps> = ({
  line1,
  line2,
  dimmed = false,
  className,
}) => {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const dimmedRef = useRef(dimmed);
  dimmedRef.current = dimmed;

  useEffect(() => {
    const container = containerRef.current;
    const canvas = canvasRef.current;
    if (!container || !canvas) return;

    const ctx = canvas.getContext('2d');
    if (!ctx) return;

    const textures = getTextures();
    if (!textures) return;

    const reducedMotion =
      typeof window.matchMedia === 'function' &&
      window.matchMedia('(prefers-reduced-motion: reduce)').matches;

    let width = 0;
    let height = 0;
    let ringRadiusX = 320;
    let ringRadiusY = 280;
    let cx = 0;
    let cy = 0;
    let headLayer: HTMLCanvasElement | null = null;

    // Gentle pointer-reactive tilt & speed modulation
    let pointerActive = false;
    let targetAxisOffset = 0;
    let currentAxisOffset = 0;
    let targetRatioOffset = 0;
    let currentRatioOffset = 0;

    const buildHeadLayer = () => {
      if (width < 1 || height < 1) return;
      const layer = makeCanvas(width, height);
      const lx = layer.getContext('2d');
      if (!lx) return;

      const maxTextWidth = Math.min(width * 0.88, ringRadiusX * 2.75);
      let fontSize = Math.max(28, Math.min(ringRadiusY * 0.3, width * 0.072));

      lx.font = `700 ${fontSize}px ${HEAD_FONT_STACK}`;
      const w1 = lx.measureText(line1).width;
      const w2 = lx.measureText(line2).width;
      const widest = Math.max(w1, w2, 1);
      if (widest > maxTextWidth) {
        fontSize = fontSize * (maxTextWidth / widest);
      }

      const lineHeight = fontSize * 1.18;
      lx.textAlign = 'center';
      lx.textBaseline = 'middle';
      lx.font = `700 ${fontSize}px ${HEAD_FONT_STACK}`;

      // Soft warm halo behind text so overlapping plates stay crisp
      lx.shadowColor = 'rgba(247, 244, 236, 0.85)';
      lx.shadowBlur = fontSize * 0.22;

      // Line 1: refined muted slate-navy
      lx.fillStyle = '#4B617A';
      lx.fillText(line1, cx, cy - lineHeight * 0.5);

      // Line 2: deep navy anchor
      lx.fillStyle = '#182C4A';
      lx.fillText(line2, cx, cy + lineHeight * 0.5);

      headLayer = layer;
    };

    const resize = () => {
      const rect = container.getBoundingClientRect();
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      width = Math.max(1, Math.round(rect.width * dpr));
      height = Math.max(1, Math.round(rect.height * dpr));
      canvas.width = width;
      canvas.height = height;

      cx = width * 0.5;
      cy = height * 0.485;

      // Larger, wider ring proportions filling the lower 2/3 showcase generously
      const baseRadius = Math.max(105, Math.min(width / 2.28, height / 1.68));
      ringRadiusX = Math.min(baseRadius * 1.18, width * 0.42);
      ringRadiusY = baseRadius;
      buildHeadLayer();
    };

    const project = (p: Vec3): [number, number] => {
      const persp = RING.dist / (RING.dist - p[2]);
      return [cx + ringRadiusX * persp * p[0], cy + ringRadiusY * persp * p[1]];
    };

    const drawTile = (
      index: number,
      psi: number,
      basis: { U: Vec3; V: Vec3; AXIS: Vec3 },
    ) => {
      const { U, V, AXIS } = basis;
      const c = Math.cos(psi);
      const s = Math.sin(psi);
      const center: Vec3 = [
        c * U[0] + s * V[0],
        c * U[1] + s * V[1],
        c * U[2] + s * V[2],
      ];
      const tangent: Vec3 = [
        -s * U[0] + c * V[0],
        -s * U[1] + c * V[1],
        -s * U[2] + c * V[2],
      ];

      const hw = RING.tileW * 0.5;
      const hh = RING.tileH * 0.5;
      const p0 = project(center);
      const pT = project([
        center[0] + tangent[0] * hw,
        center[1] + tangent[1] * hw,
        center[2] + tangent[2] * hw,
      ]);
      const pA = project([
        center[0] + AXIS[0] * hh,
        center[1] + AXIS[1] * hh,
        center[2] + AXIS[2] * hh,
      ]);

      const ex = pT[0] - p0[0];
      const ey = pT[1] - p0[1];
      const fx = pA[0] - p0[0];
      const fy = pA[1] - p0[1];
      if (Math.abs(ex * fy - ey * fx) < 0.4) return;

      const facing = center[2] > 0;
      const img = (facing ? textures.front : textures.back)[index % textures.front.length];
      const corner = Math.min(TS_W, TS_H) * RING.radius;

      ctx.save();
      ctx.setTransform(
        (ex * 2) / TS_W,
        (ey * 2) / TS_W,
        (fx * 2) / TS_H,
        (fy * 2) / TS_H,
        p0[0],
        p0[1],
      );
      roundRectPath(ctx, TS_W, TS_H, corner);
      ctx.clip();
      ctx.drawImage(img, -TS_W / 2, -TS_H / 2, TS_W, TS_H);

      // Subtle hairline rim so light stone plates read cleanly on off-white
      ctx.strokeStyle = facing ? 'rgba(24, 44, 74, 0.12)' : 'rgba(24, 44, 74, 0.18)';
      ctx.lineWidth = 2.4;
      roundRectPath(ctx, TS_W, TS_H, corner);
      ctx.stroke();

      ctx.restore();
      ctx.setTransform(1, 0, 0, 1, 0, 0);
    };

    const render = (phaseSeconds: number) => {
      ctx.setTransform(1, 0, 0, 1, 0, 0);
      ctx.clearRect(0, 0, width, height);
      ctx.imageSmoothingQuality = 'high';

      const basis = buildRingBasis(
        RING.axis + currentAxisOffset,
        Math.max(0.36, Math.min(0.56, RING.ratio + currentRatioOffset)),
      );

      const spin = (phaseSeconds / BASE_DUR) * Math.PI * 2;
      const tiles: Array<{ i: number; psi: number; z: number }> = [];
      for (let i = 0; i < RING.n; i += 1) {
        const psi = (RING.phase * Math.PI) / 180 - (i * 2 * Math.PI) / RING.n + spin;
        const c = Math.cos(psi);
        const s = Math.sin(psi);
        tiles.push({ i, psi, z: c * basis.U[2] + s * basis.V[2] });
      }
      tiles.sort((a, b) => a.z - b.z);

      let drawnText = false;
      for (const tile of tiles) {
        if (!drawnText && tile.z > 0) {
          if (headLayer) ctx.drawImage(headLayer, 0, 0);
          drawnText = true;
        }
        drawTile(tile.i, tile.psi, basis);
      }
      if (!drawnText && headLayer) {
        ctx.drawImage(headLayer, 0, 0);
      }
    };

    resize();

    let rafId = 0;
    let lastTime = performance.now();
    let elapsed = 0;

    const handlePointerMove = (event: PointerEvent) => {
      const rect = container.getBoundingClientRect();
      if (rect.width <= 0 || rect.height <= 0) return;
      const nx = ((event.clientX - rect.left) / rect.width - 0.5) * 2;
      const ny = ((event.clientY - rect.top) / rect.height - 0.5) * 2;
      pointerActive = true;
      targetAxisOffset = nx * 4.0;
      targetRatioOffset = ny * 0.04;
    };

    const handlePointerLeave = () => {
      pointerActive = false;
      targetAxisOffset = 0;
      targetRatioOffset = 0;
    };

    container.addEventListener('pointermove', handlePointerMove, { passive: true });
    container.addEventListener('pointerleave', handlePointerLeave);

    const observer = new ResizeObserver(() => {
      resize();
      render(elapsed);
    });
    observer.observe(container);

    if (reducedMotion) {
      render(0);
    } else {
      const tick = (now: number) => {
        const dt = Math.min(0.05, Math.max(0, (now - lastTime) / 1000));
        lastTime = now;

        const speedMultiplier = dimmedRef.current ? 0.28 : pointerActive ? 1.3 : 1.0;
        elapsed = (elapsed + dt * speedMultiplier) % BASE_DUR;

        currentAxisOffset += (targetAxisOffset - currentAxisOffset) * Math.min(1, dt * 4.5);
        currentRatioOffset += (targetRatioOffset - currentRatioOffset) * Math.min(1, dt * 4.5);

        if (!document.hidden) {
          render(elapsed);
        }
        rafId = window.requestAnimationFrame(tick);
      };
      rafId = window.requestAnimationFrame(tick);
    }

    return () => {
      if (rafId) window.cancelAnimationFrame(rafId);
      observer.disconnect();
      container.removeEventListener('pointermove', handlePointerMove);
      container.removeEventListener('pointerleave', handlePointerLeave);
    };
  }, [line1, line2]);

  return (
    <div ref={containerRef} className={className} aria-label={`${line1} ${line2}`}>
      <canvas ref={canvasRef} className="login-ring-canvas" />
      <p className="sr-only">
        {line1} {line2}
      </p>
    </div>
  );
};
