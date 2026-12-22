// The home page's picture: a dish drawn in small white characters on slowly moving tomato
// light. A photo gives each character its brightness, and a rough height, so the dish can
// turn a little from side to side. Drawn with WebGL; `createDishCanvas` is null without it.

const TEXELS = 512;
const RAMP = " .:-=+ox*%₹#&@"; // darkest to brightest
/** A character's width in CSS pixels. Its height is 1.5 times that. */
const CELL = 4;

const VERTEX = `#version 300 es
void main() {
  vec2 corner = vec2(gl_VertexID & 1, gl_VertexID >> 1) * 4.0 - 1.0;
  gl_Position = vec4(corner, 0.0, 1.0);
}`;

const FRAGMENT = `#version 300 es
precision highp float;
uniform vec2 size;      // of the canvas, in its own pixels
uniform vec2 cell;
uniform vec2 centre;    // of the dish
uniform float across;   // the dish's width
uniform float seconds;
uniform float swap;
uniform float from;     // 0: nothing was there before
uniform sampler2D lastDish;
uniform sampler2D nextDish;
uniform sampler2D ramp;
out vec4 colour;

const vec3 DEEP = vec3(0.655, 0.145, 0.024);
const vec3 TOMATO = vec3(0.894, 0.239, 0.071);
const vec3 LIGHT = vec3(1.0, 0.45, 0.33);
const float STEPS = ${RAMP.length}.0;

float height(sampler2D dish, vec2 at) {
  return textureLod(dish, at, 5.5).g * 0.6 + textureLod(dish, at, 3.5).r * 0.4;
}

// How bright the dish is here, from 0 to 1, turned by this many radians.
float dishAt(sampler2D dish, vec2 q, float turn, float soft) {
  float s = sin(turn);
  q.x /= cos(turn);
  q.y *= 1.0 + q.x * s * 0.3;
  vec2 at = q + 0.5;
  for (int i = 0; i < 3; i++) at.x = q.x + 0.5 - s * 0.24 * (height(dish, at) - 0.45);
  float lod = log2(float(${TEXELS}) * cell.x / across) + soft * 3.5;
  vec2 here = textureLod(dish, at, lod).rg;
  float around = textureLod(dish, at, lod + 2.6).r;
  float slope = height(dish, at + vec2(0.03, 0.0)) - height(dish, at - vec2(0.03, 0.0));
  float bright = here.r + (here.r - around) * 1.4 - slope * s * 1.6 * here.g;
  return clamp(bright * 1.12 + here.g * 0.06, 0.0, 1.0);
}

vec3 light(vec2 u) {
  float a = sin(2.6 * u.y + 0.9 + seconds * 0.17 + 1.6 * sin(2.1 * u.x + seconds * 0.12));
  float b = sin(4.6 * (u.x + 0.34 * a) + 2.2 * u.y - seconds * 0.15);
  float fold = 0.5 + 0.5 * b;
  vec3 c = mix(DEEP, TOMATO, smoothstep(0.0, 0.55, fold));
  c = mix(c, LIGHT, smoothstep(0.6, 1.0, fold) * 0.55);
  return mix(DEEP, c, smoothstep(-0.02, 0.3, u.y)); // still, under the words
}

void main() {
  vec2 at = gl_FragCoord.xy;
  vec2 inside = mod(at - centre, cell);
  vec2 middle = at - inside + cell * 0.5;
  vec2 q = (middle - centre) / across;
  q.y = -q.y;

  float turn = 0.42 * sin(seconds * 0.55);
  float leaving = swap * swap;
  float coming = (1.0 - swap) * (1.0 - swap);
  float last = dishAt(lastDish, q / (1.0 - 0.06 * leaving), turn, leaving) * from;
  float next = dishAt(nextDish, q / (1.0 - 0.06 * coming), turn, coming);
  float bright = mix(last, next, swap);
  float soft = 4.0 * swap * (1.0 - swap); // most in the middle of a change

  float level = min(STEPS - 1.0, floor(bright * STEPS));
  vec2 glyph = vec2((level + inside.x / cell.x) / STEPS, 1.0 - inside.y / cell.y);
  float ink = textureLod(ramp, glyph, 0.0).a * (0.5 + 0.5 * bright);
  float mist = bright * 0.72;
  vec3 c = mix(light(at / size), vec3(1.0), mix(ink, mist, soft * 0.6));
  float grain = fract(sin(dot(at, vec2(12.9898, 78.233))) * 43758.5453) - 0.5;
  colour = vec4(c + grain / 128.0, 1.0); // hides banding in the light
}`;

export interface DishView {
  last: HTMLImageElement | null;
  next: HTMLImageElement;
  swap: number;
  seconds: number;
}

/** A photo as brightness and coverage. Food is colourful and plates are not, so the food is
 * bright, from its darkest part to its lightest, and the plate under it is faint. */
function brightness(photo: HTMLImageElement): Uint8Array {
  const canvas = document.createElement("canvas");
  canvas.width = canvas.height = TEXELS;
  const context = canvas.getContext("2d", { willReadFrequently: true });
  const out = new Uint8Array(TEXELS * TEXELS * 2);
  if (!context) return out;
  const scale = (TEXELS * 0.96) / Math.max(photo.naturalWidth, photo.naturalHeight, 1);
  const [w, h] = [photo.naturalWidth * scale, photo.naturalHeight * scale];
  context.drawImage(photo, (TEXELS - w) / 2, (TEXELS - h) / 2, w, h);
  const { data } = context.getImageData(0, 0, TEXELS, TEXELS);
  const grey = (i: number) => 0.3 * (data[i] ?? 0) + 0.59 * (data[i + 1] ?? 0) + 0.11 * (data[i + 2] ?? 0);
  /** How colourful it is: 0 for a white plate, 1 for food. */
  const food = (i: number) => {
    const [r, g, b] = [data[i] ?? 0, data[i + 1] ?? 0, data[i + 2] ?? 0];
    const most = Math.max(r, g, b, 1);
    const t = Math.min(1, Math.max(0, ((most - Math.min(r, g, b)) / most - 0.16) / 0.3));
    return t * t * (3 - 2 * t);
  };
  const counts = new Array<number>(256).fill(0);
  let solid = 0;
  for (let i = 0; i < data.length; i += 4) {
    if ((data[i + 3] ?? 0) < 200 || food(i) < 0.5) continue;
    const shade = Math.round(grey(i));
    counts[shade] = (counts[shade] ?? 0) + 1;
    solid++;
  }
  const shadeAt = (share: number) => {
    let seen = 0;
    return counts.findIndex((n) => (seen += n) >= solid * share);
  };
  const [low, high] = [shadeAt(0.03), shadeAt(0.97)];
  for (let i = 0, o = 0; i < data.length; i += 4, o += 2) {
    const alpha = data[i + 3] ?? 0;
    const level = Math.min(1, Math.max(0, (grey(i) - low) / Math.max(1, high - low)));
    out[o] = Math.round((level * (0.15 + 0.85 * food(i)) + 0.12 * food(i)) * 0.89 * alpha);
    out[o + 1] = alpha;
  }
  return out;
}

export interface DishCanvas {
  draw(view: DishView): void;
  dispose(): void;
}

export function createDishCanvas(canvas: HTMLCanvasElement): DishCanvas | null {
  const gl = canvas.getContext("webgl2", { alpha: false, antialias: false });
  const program = gl?.createProgram();
  if (!gl || !program) return null;
  for (const [type, source] of [
    [gl.VERTEX_SHADER, VERTEX],
    [gl.FRAGMENT_SHADER, FRAGMENT],
  ] as const) {
    const shader = gl.createShader(type);
    if (!shader) return null;
    gl.shaderSource(shader, source);
    gl.compileShader(shader);
    gl.attachShader(program, shader);
  }
  gl.linkProgram(program);
  if (!gl.getProgramParameter(program, gl.LINK_STATUS)) return null;
  gl.useProgram(program);
  gl.pixelStorei(gl.UNPACK_ALIGNMENT, 1);
  const at = (name: string) => gl.getUniformLocation(program, name);
  const places = {
    size: at("size"),
    cell: at("cell"),
    centre: at("centre"),
    across: at("across"),
    seconds: at("seconds"),
    swap: at("swap"),
    from: at("from"),
  };
  gl.uniform1i(at("lastDish"), 0);
  gl.uniform1i(at("nextDish"), 1);
  gl.uniform1i(at("ramp"), 2);

  const dishes = new Map<HTMLImageElement, WebGLTexture>();
  function dishTexture(photo: HTMLImageElement): WebGLTexture {
    let texture = dishes.get(photo);
    if (texture || !gl) return texture as WebGLTexture;
    texture = gl.createTexture();
    dishes.set(photo, texture);
    gl.bindTexture(gl.TEXTURE_2D, texture);
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RG8, TEXELS, TEXELS, 0, gl.RG, gl.UNSIGNED_BYTE, brightness(photo));
    gl.generateMipmap(gl.TEXTURE_2D);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR_MIPMAP_LINEAR);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
    return texture;
  }

  // The characters, drawn at the size they are shown.
  const letters = gl.createTexture();
  let lettersFor = 0;
  function drawLetters(w: number, h: number) {
    if (!gl || lettersFor === w) return;
    lettersFor = w;
    const strip = document.createElement("canvas");
    strip.width = w * RAMP.length;
    strip.height = h;
    const context = strip.getContext("2d");
    if (!context) return;
    context.font = `700 ${h * 0.92}px ui-monospace, Menlo, Consolas, monospace`;
    context.textAlign = "center";
    context.textBaseline = "middle";
    context.fillStyle = "#fff";
    [...RAMP].forEach((letter, i) => context.fillText(letter, (i + 0.5) * w, h * 0.54, w));
    gl.activeTexture(gl.TEXTURE2);
    gl.bindTexture(gl.TEXTURE_2D, letters);
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, strip);
    for (const side of [gl.TEXTURE_MIN_FILTER, gl.TEXTURE_MAG_FILTER]) gl.texParameteri(gl.TEXTURE_2D, side, gl.NEAREST);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
  }

  return {
    draw({ last, next, swap, seconds }) {
      const ratio = Math.min(devicePixelRatio, 2);
      const [w, h] = [Math.round(canvas.clientWidth * ratio), Math.round(canvas.clientHeight * ratio)];
      if (w === 0 || h === 0) return;
      if (canvas.width !== w || canvas.height !== h) [canvas.width, canvas.height] = [w, h];
      gl.viewport(0, 0, w, h);
      const [cellW, cellH] = [Math.round(CELL * ratio), Math.round(CELL * 1.5 * ratio)];
      drawLetters(cellW, cellH);
      for (const [unit, photo] of [last ?? next, next].entries()) {
        gl.activeTexture(gl.TEXTURE0 + unit); // before the texture is made: making it binds it
        gl.bindTexture(gl.TEXTURE_2D, dishTexture(photo));
      }
      gl.uniform2f(places.size, w, h);
      gl.uniform2f(places.cell, cellW, cellH);
      gl.uniform2f(places.centre, Math.round(w / 2), Math.round(h * 0.55));
      gl.uniform1f(places.across, Math.min(w * 0.74, h * 0.76));
      gl.uniform1f(places.seconds, seconds);
      gl.uniform1f(places.swap, swap);
      gl.uniform1f(places.from, last ? 1 : 0);
      gl.drawArrays(gl.TRIANGLES, 0, 3);
    },
    dispose() {
      for (const texture of dishes.values()) gl.deleteTexture(texture);
      gl.deleteTexture(letters);
      gl.deleteProgram(program);
    },
  };
}
