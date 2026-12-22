// A plate's photo as a field of dots in its own colours, drawn on a canvas.

import { type Dot, dotPlace } from "./plate-show";

const ACROSS = 78; // dots along each side
const LEVELS = 11; // shades of each of red, green and blue: dots of one shade are drawn together

/** Dots by colour. */
export type DotField = ReadonlyMap<string, readonly Dot[]>;

/** The canvas reaches this many times past the plate on every side, for dots on their way. */
export const ROOM = 1.5;

/** Reads a loaded photo into dots; null where the browser can't. */
export function readDots(photo: HTMLImageElement): DotField | null {
  const canvas = document.createElement("canvas");
  canvas.width = canvas.height = ACROSS;
  const context = canvas.getContext("2d", { willReadFrequently: true });
  if (!context || photo.naturalWidth === 0) return null;
  // As `object-fit: contain` places it.
  const scale = ACROSS / Math.max(photo.naturalWidth, photo.naturalHeight);
  const [w, h] = [photo.naturalWidth * scale, photo.naturalHeight * scale];
  context.imageSmoothingQuality = "high";
  context.drawImage(photo, (ACROSS - w) / 2, (ACROSS - h) / 2, w, h);
  const { data } = context.getImageData(0, 0, ACROSS, ACROSS);
  const shade = (value: number) => Math.round((Math.round((value / 255) * (LEVELS - 1)) / (LEVELS - 1)) * 255);
  const field = new Map<string, Dot[]>();
  for (let i = 0; i < ACROSS * ACROSS; i++) {
    const [r = 0, g = 0, b = 0, alpha = 0] = data.subarray(i * 4, i * 4 + 4);
    if (alpha < 128) continue;
    const colour = `rgb(${shade(r)} ${shade(g)} ${shade(b)})`;
    const dot: Dot = {
      x: ((i % ACROSS) + 0.5) / ACROSS - 0.5,
      y: (Math.floor(i / ACROSS) + 0.5) / ACROSS - 0.5,
      wait: Math.random(),
      turn: 0.5 + Math.random() * 0.9,
      far: 1.1 + Math.random() * 0.75,
    };
    const same = field.get(colour);
    if (same) same.push(dot);
    else field.set(colour, [dot]);
  }
  return field;
}

/** Draws the plate `gather` of the way together; nothing when `alpha` is 0. */
export function drawDots(canvas: HTMLCanvasElement, field: DotField, gather: number, alpha: number): void {
  const context = canvas.getContext("2d");
  if (!context) return;
  const side = Math.round(canvas.clientWidth * Math.min(devicePixelRatio, 2));
  if (canvas.width !== side) canvas.width = canvas.height = side;
  else context.clearRect(0, 0, side, side);
  if (alpha <= 0 || gather <= 0) return;
  const plate = side / ROOM;
  const radius = (plate / ACROSS) * 0.56;
  context.globalAlpha = alpha;
  for (const [colour, dots] of field) {
    context.beginPath();
    for (const dot of dots) {
      const { x, y, size } = dotPlace(dot, gather);
      if (size <= 0) continue;
      const [cx, cy] = [side / 2 + x * plate, side / 2 + y * plate];
      context.moveTo(cx + radius * size, cy);
      context.arc(cx, cy, radius * size, 0, Math.PI * 2);
    }
    context.fillStyle = colour;
    context.fill();
  }
}
