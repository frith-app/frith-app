/* The onboarding scenes: a quiet plaster room with one lit doorway, drawn with three.js.

   Art direction (Microsoft Fluent's light, depth, motion and material, in the gate's palette): the
   gate is a sculpture in a still room, not a level to walk through. The camera never travels; it
   holds a composed frame and only breathes (about 2 degrees around the room) and leans a little
   toward a fine pointer. What changes between steps is the objects, as one connected transform:

     0 Threshold  A soft cove room: the floor curves up into the back wall (no seam, no horizon). The
                  gate is a recessed arch in that wall, with a real reveal and soft occlusion inside.
                  Dawn light pours through it and lays an arch-shaped pool on the floor, its penumbra
                  widening with distance and carrying the aperture's own gradient. The pool drifts.
     1, 2 Shelter The arch lifts out of the wall as four frosted-glass panels that fan out in depth and
                  turn about the vertical axis. Each is tinted, has a bright fresnel rim and edge, and
                  filters the light: a soft coloured leak lands on the floor. Step 2 settles them closer,
                  overlapping, and the camera is about 6 degrees further around.
     3, 4 Open    The panels fold back into one wide aperture, which blooms into a soft aurora of dawn
                  light across the back of the room. A slow ripple crosses the matte floor. Step 4 is
                  the most open and calm.

   One full-screen shader renders all of it analytically: rays against the floor and the wall, the arch
   as a signed distance field (the greeting door's arch: rect plus half disc), the light pool projected
   back through the aperture (penumbra grows with distance), AO from distance to the cove and the
   reveal, glass panels as ray-plane hits with SDF masks and depth-of-field edge width, then an ACES
   tone map, a vignette toward the tile colour and film grain. Core three.js only, no post-processing.

   Motion: every parameter follows its pose with a critically damped spring that is given a front-loaded
   kick when retargeted, which reproduces Fluent's decelerate curve (cubic-bezier(.1,.9,.2,1)): it
   moves at once, then settles for a long time (about 1.3 s). The parts of a group start 75 ms apart.
   A go() in the middle of a move retargets with no jump in position.

   Reduced motion: no loop. A step is a still, composed frame, with a short (<= 200 ms) opacity fade.
   The scene is always the night look, whatever the page theme: it sits on the always-dark --stage surface.

   Costs: at most 30 frames a second, only while the host is on screen and the page is visible, pixel
   ratio at most 1.5 (1 on coarse pointers), everything disposed on destroy().

   window.OnboardingScene:
     supported()                 WebGL2 is available (cheap; three.js is not loaded)
     mount(host, { step })       -> Promise<Scene | null>; null when three.js or WebGL fails
     scene.go(step, { dir })     step 0..4; dir -1 (Back) folds the panels in the reverse order
     scene.pulse()               a soft swell of the light, about 600 ms, throttled
     scene.finish()              -> Promise; the light expands to fill the frame, about 800 ms
     scene.destroy()             stop, remove the canvas, free the GPU resources and listeners */
(() => {
  "use strict";
  const THREE_URL = "./vendor/three-0.187.0/three.min.js";
  const FRAME_MS = 1000 / 30;
  /* The haze: the canvas is blurred by the compositor (CSS filter), which is what makes it dreamy and
     removes every hard edge and any aliasing. HAZE is the one knob: the blur radius as a fraction of the
     host's shorter side, so a phone band and a desktop tile are equally soft. A little glow is painted into
     the shader itself (wide, faint halos round the aperture and the pool), standing in for bloom. The grain
     is a static noise tile in an overlay above the blur, so it stays crisp film grain and never moves. */
  const HAZE = 0.01;
  const RENDER_SCALE = 0.65;        // canvas pixels per CSS pixel: it is blurred anyway, so keep it cheap
  const GRAIN_OPACITY = 0.14;
  let grainUrl = null;
  function grainTile() {
    if (grainUrl) return grainUrl;
    const c = document.createElement("canvas");
    c.width = c.height = 160;
    const g = c.getContext("2d"), img = g.createImageData(160, 160);
    for (let i = 0; i < img.data.length; i += 4) {
      const v = 96 + Math.random() * 64;
      img.data[i] = img.data[i + 1] = img.data[i + 2] = v;
      img.data[i + 3] = 255;
    }
    g.putImageData(img, 0, 0);
    return (grainUrl = c.toDataURL("image/png"));
  }
  let threeP = null;
  const loadThree = () => (threeP ||= import(THREE_URL));

  let supportedCache = null;
  function supported() {
    if (supportedCache !== null) return supportedCache;
    try {
      const gl = document.createElement("canvas").getContext("webgl2");
      supportedCache = !!gl;
      gl && gl.getExtension("WEBGL_lose_context")?.loseContext();
    } catch (e) {
      supportedCache = false;
    }
    return supportedCache;
  }

  /* ------------------------------------------------------------------ poses */
  const NP = 4;                               // glass panels
  const H = 138 / 108;                        // the arch's height in door widths (width 1)
  const rad = (d) => (d * Math.PI) / 180;

  /* One pose: the camera, the aperture in the wall, the light, and the panels.
       az, cy, dist, fov, ty   camera azimuth (deg) around the room, height, distance, field of view, look height
       sx                      where the room sits in the frame (NDC shift; the gate stands left of centre)
       hw, h                   the aperture's half width and height; str its light; aur the aurora
       pen                     how fast the pool's penumbra widens; rip the floor ripple; gain the pool's light
       pz, px, yaw, on, sc     per panel: depth, offset, turn (deg), opacity, scale */
  function pose(o) {
    const p = { az: 0, cy: 0.8, dist: 5.4, fov: 30, ty: 0.55, sx: 0, hw: 0.5, h: H, str: 1, aur: 0, pen: 1, rip: 0, gain: 1 };
    for (const k in o) if (!Array.isArray(o[k])) p[k] = o[k];
    for (let i = 0; i < NP; i++) {
      p["pz" + i] = o.pz ? o.pz[i] : 0.05 + 0.01 * i;
      p["px" + i] = o.px ? o.px[i] : 0;
      p["yaw" + i] = o.yaw ? o.yaw[i] : 0;
      p["on" + i] = o.on ? o.on[i] : 0;
      p["sc" + i] = o.sc ? o.sc[i] : 1;
    }
    return p;
  }
  const POSES = [
    // 0 Threshold
    pose({ az: -2, cy: 0.74, dist: 5.5, fov: 30, ty: 0.5, sx: 0.26, str: 1, pen: 1, gain: 1 }),
    // 1 Shelter: the arch lifts out of the wall as four panels, fanned in depth
    pose({ az: 13, cy: 0.82, dist: 5.6, fov: 31, ty: 0.58, sx: -0.1, str: 0.8, pen: 1.2, gain: 0.85,
      pz: [0.5, 1.0, 1.5, 2.0], px: [-0.28, -0.1, 0.1, 0.3], yaw: [-14, -6, 5, 13], on: [1, 1, 1, 1], sc: [1, 0.98, 0.96, 0.94] }),
    // 2 Shelter, settled closer and overlapping, the camera a little further around
    pose({ az: 19, cy: 0.86, dist: 5.2, fov: 31, ty: 0.6, sx: -0.16, str: 0.75, pen: 1.4, gain: 0.8, aur: 0.12,
      pz: [0.4, 0.85, 1.3, 1.75], px: [-0.14, -0.05, 0.05, 0.15], yaw: [-10, -4, 3, 9], on: [1, 1, 1, 1], sc: [1, 0.99, 0.98, 0.97] }),
    // 3 Open: the panels fold back into one wide aperture, which blooms
    pose({ az: 8, cy: 0.95, dist: 5.8, fov: 33, ty: 0.7, sx: 0.03, hw: 0.5 * 1.4, h: H * 1.4, str: 1.05, aur: 0.8, pen: 2.2, rip: 0.7, gain: 0.65,
      pz: [0.1, 0.1, 0.1, 0.1], yaw: [0, 0, 0, 0], on: [0, 0, 0, 0], sc: [1.4, 1.4, 1.4, 1.4] }),
    // 4 Open, the widest and calmest frame
    pose({ az: 0, cy: 1.05, dist: 6.2, fov: 35, ty: 0.85, sx: 0, hw: 0.5 * 1.8, h: H * 1.8, str: 1.15, aur: 1, pen: 3, rip: 1, gain: 0.55,
      pz: [0.1, 0.1, 0.1, 0.1], yaw: [0, 0, 0, 0], on: [0, 0, 0, 0], sc: [1.8, 1.8, 1.8, 1.8] }),
  ];
  const MAX_STEP = POSES.length - 1;
  const KEYS = Object.keys(POSES[0]);
  /* spring rates (1/s): critically damped; the kick below makes the response decelerate */
  const OMEGA = (k) => (k.startsWith("on") ? 3.4 : k === "aur" || k === "rip" ? 2.2 : 3);
  const KICK = 0.85;                          // 1 = pure exponential decay (Fluent "decelerate max")
  const STAGGER = 75;                         // ms between the parts of a group

  /* Retarget a spring: keep the position, give it a front-loaded velocity toward the new target. */
  function retarget(s, k, target) {
    const d = s.x[k] - target;
    s.v[k] = 0.5 * s.v[k] - KICK * OMEGA(k) * d;
    s.t[k] = target;
  }
  function springStep(s, k, dt) {
    const w = OMEGA(k), d = s.x[k] - s.t[k], t = s.v[k] + w * d, e = Math.exp(-w * dt);
    s.x[k] = s.t[k] + (d + t * dt) * e;
    s.v[k] = (s.v[k] - w * t * dt) * e;
  }

  async function mount(host, opts = {}) {
    if (!host || !supported()) return null;
    let T;
    try {
      T = await loadThree();
    } catch (e) {
      return null;
    }
    if (!document.contains(host)) return null;
    try {
      return create(T, host, Math.max(0, Math.min(MAX_STEP, opts.step | 0)));
    } catch (e) {
      if (window.__scDebug) console.error(e);
      return null;
    }
  }

  function create(T, host, startStep) {
    const { WebGLRenderer, Scene, PerspectiveCamera, PlaneGeometry, ShaderMaterial, Mesh, Vector3, NormalBlending, LinearSRGBColorSpace } = T;
    const reduced = matchMedia("(prefers-reduced-motion: reduce)");
    const isReduced = () => reduced.matches || !!(window.Anim && typeof window.Anim.reduced === "function" && window.Anim.reduced());
    const coarse = matchMedia("(pointer: coarse)").matches;

    const canvas = document.createElement("canvas");
    canvas.setAttribute("aria-hidden", "true");
    canvas.style.cssText = "position:absolute;display:block;pointer-events:none";   // sized in resize(): overscanned, blurred
    let renderer;
    try {
      renderer = new WebGLRenderer({ canvas, antialias: false, alpha: true, powerPreference: "low-power" });
    } catch (e) {
      return null;
    }
    renderer.outputColorSpace = LinearSRGBColorSpace;   // the shader writes sRGB itself, after its own tone map
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, coarse ? 1 : 1.5));
    renderer.setClearColor(0x000000, 0);
    host.appendChild(canvas);
    // film grain above the blur: a static noise tile, so it is never softened and never moves
    const grain = document.createElement("div");
    grain.setAttribute("aria-hidden", "true");
    grain.style.cssText = `position:absolute;inset:0;pointer-events:none;opacity:${GRAIN_OPACITY};mix-blend-mode:overlay;background:url(${grainTile()}) 0 0/160px 160px repeat`;
    host.appendChild(grain);

    const scene = new Scene();
    const camera = new PerspectiveCamera();

    const uniforms = {
      uTime: { value: 26 }, uIntro: { value: 0 }, uAspect: { value: 1 }, uTan: { value: 0.27 },
      uSx: { value: 0 }, uPulse: { value: 0 }, uFinish: { value: 0 },
      uCamPos: { value: new Vector3(0, 1, 5) }, uFwd: { value: new Vector3(0, 0, -1) },
      uRight: { value: new Vector3(1, 0, 0) }, uUp: { value: new Vector3(0, 1, 0) },
      uStage: { value: new Vector3(0.07, 0.07, 0.075) },
      uHW: { value: 0.5 }, uH: { value: H }, uApStr: { value: 1 }, uAur: { value: 0 }, uPen: { value: 1 },
      uRip: { value: 0 }, uGain: { value: 1 }, uLx: { value: 0.12 }, uLy: { value: 0.55 }, uFocus: { value: 5.5 },
      uPx: { value: new Array(NP).fill(0) }, uPz: { value: new Array(NP).fill(0) }, uYaw: { value: new Array(NP).fill(0) },
      uPon: { value: new Array(NP).fill(0) }, uPs: { value: new Array(NP).fill(1) },
    };

    const frag = /* glsl */`
      uniform float uTime, uIntro, uAspect, uTan, uSx, uPulse, uFinish;
      uniform vec3 uCamPos, uFwd, uRight, uUp, uStage;
      uniform float uHW, uH, uApStr, uAur, uPen, uRip, uGain, uLx, uLy, uFocus;
      uniform float uPx[${NP}], uPz[${NP}], uYaw[${NP}], uPon[${NP}], uPs[${NP}];
      varying vec2 vUv;

      const float PH = ${H.toFixed(5)};          // a glass panel is the arch itself: 1 wide, PH tall
      const float COVE = 1.5;                     // how far the cove curves out of the corner

      // --dawn, top to bottom (sRGB), returned linear
      vec3 dawn(float t) {
        t = clamp(t, 0.0, 1.0);
        vec3 c0 = vec3(0.337, 0.639, 0.984), c1 = vec3(0.624, 0.722, 0.980), c2 = vec3(0.839, 0.792, 0.922);
        vec3 c3 = vec3(0.937, 0.824, 0.851), c4 = vec3(0.976, 0.804, 0.745), c5 = vec3(0.922, 0.706, 0.584);
        vec3 c;
        if (t < 0.26) c = mix(c0, c1, t / 0.26);
        else if (t < 0.47) c = mix(c1, c2, (t - 0.26) / 0.21);
        else if (t < 0.62) c = mix(c2, c3, (t - 0.47) / 0.15);
        else if (t < 0.80) c = mix(c3, c4, (t - 0.62) / 0.18);
        else c = mix(c4, c5, (t - 0.80) / 0.20);
        return pow(c, vec3(2.2));
      }
            // 3D simplex noise (Ashima Arts / Stefan Gustavson, MIT)
      vec3 mod289(vec3 x) { return x - floor(x * (1.0 / 289.0)) * 289.0; }
      vec4 mod289(vec4 x) { return x - floor(x * (1.0 / 289.0)) * 289.0; }
      vec4 permute(vec4 x) { return mod289(((x * 34.0) + 10.0) * x); }
      vec4 taylorInvSqrt(vec4 r) { return 1.79284291400159 - 0.85373472095314 * r; }
      float snoise(vec3 v) {
        const vec2 C = vec2(1.0 / 6.0, 1.0 / 3.0);
        const vec4 D = vec4(0.0, 0.5, 1.0, 2.0);
        vec3 i = floor(v + dot(v, C.yyy));
        vec3 x0 = v - i + dot(i, C.xxx);
        vec3 g = step(x0.yzx, x0.xyz);
        vec3 l = 1.0 - g;
        vec3 i1 = min(g.xyz, l.zxy);
        vec3 i2 = max(g.xyz, l.zxy);
        vec3 x1 = x0 - i1 + C.xxx;
        vec3 x2 = x0 - i2 + C.yyy;
        vec3 x3 = x0 - D.yyy;
        i = mod289(i);
        vec4 p = permute(permute(permute(i.z + vec4(0.0, i1.z, i2.z, 1.0)) + i.y + vec4(0.0, i1.y, i2.y, 1.0)) + i.x + vec4(0.0, i1.x, i2.x, 1.0));
        float n_ = 0.142857142857;
        vec3 ns = n_ * D.wyz - D.xzx;
        vec4 j = p - 49.0 * floor(p * ns.z * ns.z);
        vec4 x_ = floor(j * ns.z);
        vec4 y_ = floor(j - 7.0 * x_);
        vec4 x = x_ * ns.x + ns.yyyy;
        vec4 y = y_ * ns.x + ns.yyyy;
        vec4 h = 1.0 - abs(x) - abs(y);
        vec4 b0 = vec4(x.xy, y.xy);
        vec4 b1 = vec4(x.zw, y.zw);
        vec4 s0 = floor(b0) * 2.0 + 1.0;
        vec4 s1 = floor(b1) * 2.0 + 1.0;
        vec4 sh = -step(h, vec4(0.0));
        vec4 a0 = b0.xzyw + s0.xzyw * sh.xxyy;
        vec4 a1 = b1.xzyw + s1.xzyw * sh.zzww;
        vec3 p0 = vec3(a0.xy, h.x);
        vec3 p1 = vec3(a0.zw, h.y);
        vec3 p2 = vec3(a1.xy, h.z);
        vec3 p3 = vec3(a1.zw, h.w);
        vec4 norm = taylorInvSqrt(vec4(dot(p0, p0), dot(p1, p1), dot(p2, p2), dot(p3, p3)));
        p0 *= norm.x; p1 *= norm.y; p2 *= norm.z; p3 *= norm.w;
        vec4 m = max(0.5 - vec4(dot(x0, x0), dot(x1, x1), dot(x2, x2), dot(x3, x3)), 0.0);
        m = m * m;
        return 105.0 * dot(m * m, vec4(dot(p0, x0), dot(p1, x1), dot(p2, x2), dot(p3, x3)));
      }

      // the arch: signed distance, negative inside; y = 0 at the threshold (closed at the base)
      float sdArch(vec2 p, float hw, float h) {
        float c = h - hw;
        float d = p.y < c ? abs(p.x) - hw : length(vec2(p.x, p.y - c)) - hw;
        return max(d, -p.y);
      }
      vec3 sat(vec3 c, float k) { float l = dot(c, vec3(0.2126, 0.7152, 0.0722)); return max(mix(vec3(l), c, k), 0.0); }
      float hash(vec2 p) { return fract(sin(dot(p, vec2(12.9898, 78.233))) * 43758.5453); }
      vec3 aces(vec3 x) { return clamp((x * (2.51 * x + 0.03)) / (x * (2.43 * x + 0.59) + 0.14), 0.0, 1.0); }
      float flowOf(vec2 q, float k) { return 0.06 * sin(uTime * 0.21 + q.y * 2.4 + k) + 0.05 * sin(uTime * 0.13 + k * 1.7 + q.x); }

      // The light pool on the floor: the aperture projected along the light, so the pool is the arch
      // stretched across the floor. Its penumbra widens with distance and it carries the aperture's own
      // gradient. Each glass panel on the way filters it, which leaves a soft coloured leak.
      vec3 pool(vec3 P) {
        float z = max(P.z, 0.0);
        vec2 q = vec2(P.x - uLx * z, uLy * z);
        q.x += uRip * 0.03 * sin(z * 4.0 - uTime * 0.4);
        float soft = 0.03 + 0.13 * uPen * z;
        float d = sdArch(q, uHW, uH);
        float m = 1.0 - smoothstep(-soft, soft, d);
        float mw = 1.0 - smoothstep(-soft * 4.0 - 0.25, soft * 4.0 + 0.25, d);
        float t = 1.0 - q.y / uH + flowOf(q, 0.0);
        vec3 c = sat(dawn(t * 0.95 + 0.03), 1.25);
        float fall = (0.78 + 0.5 * exp(-z * 1.1)) / (1.0 + 0.16 * z);
        vec3 light = c * (m + 0.3 * mw) * fall * (0.55 + 0.45 * smoothstep(0.0, 0.3, z));   // eases in from the threshold: no crisp line
        vec3 L = normalize(vec3(uLx, -uLy, 1.0));
        for (int i = 0; i < ${NP}; i++) {
          if (uPon[i] < 0.005) continue;
          float yw = uYaw[i];
          vec3 ni = vec3(sin(yw), 0.0, cos(yw)), ri = vec3(cos(yw), 0.0, -sin(yw));
          vec3 Ci = vec3(uPx[i], 0.0, uPz[i]);
          float tau = dot(P - Ci, ni) / dot(L, ni);
          if (tau <= 0.0) continue;
          vec3 pp = P - L * tau;
          vec2 pl = vec2(dot(pp - Ci, ri), pp.y) / uPs[i];
          float s = 0.03 + 0.09 * tau * uPen;
          float mi = (1.0 - smoothstep(-s, s, sdArch(pl, 0.5, PH) * uPs[i])) * uPon[i];
          vec3 tint = dawn(1.0 - pl.y / PH + 0.08 * float(i));
          tint /= max(max(tint.r, tint.g), tint.b);
          light *= mix(vec3(1.0), tint * 0.95, mi * 0.8) * (1.0 - 0.18 * mi);
          light += tint * mi * 0.14 * fall * (m + 0.4 * mw);
        }
        return light;
      }

      void main() {
        vec2 n = vUv * 2.0 - 1.0;
        n.x += uSx;
        vec3 ro = uCamPos;
        vec3 rd = normalize(uFwd + n.x * uAspect * uTan * uRight + n.y * uTan * uUp);

        // the room: a floor (y = 0) and a back wall (z = 0), joined by a soft cove
        float tf = rd.y < -1e-4 ? -ro.y / rd.y : 1e9;
        float tw = rd.z < -1e-4 ? -ro.z / rd.z : 1e9;
        bool onFloor = tf < tw;
        float ts = min(tf, tw);
        vec3 P = ro + rd * ts;
        float c = onFloor ? P.z : P.y;                              // distance from the corner along the surface
        float tcv = onFloor ? 0.5 * (1.0 - smoothstep(0.0, COVE, c)) : 0.5 + 0.5 * smoothstep(0.0, COVE, c);
        vec3 nrm = normalize(mix(vec3(0.0, 1.0, 0.0), vec3(0.0, 0.0, 1.0), tcv));

        vec3 alb = vec3(0.78, 0.76, 0.74);
        vec3 ambC = pow(uStage, vec3(2.2)) * 1.1 + vec3(0.014, 0.017, 0.036);   // the room's tone follows the stage surface
        float diff = 0.62 + 0.38 * dot(nrm, normalize(vec3(0.0, 0.8, 0.6)));
        float ao = 1.0 - 0.55 * exp(-c / 0.9);      // soft occlusion where the surfaces meet
        float far = onFloor ? 1.0 - 0.35 * smoothstep(1.0, 8.0, P.z) : 1.0 - 0.6 * smoothstep(0.8, 4.2, P.y);
        vec3 amb = ambC * diff * ao * far;
        float apS = uApStr * uIntro * (1.0 + 0.45 * uPulse);
        float gainL = 1.9;                          // pool light
        // bleed: light leaking into the plaster around the opening, tinted by the height. The wall and the
        // floor share one unfolded surface (floor z becomes -y), so the bleed runs round the cove without a seam.
        vec2 w = onFloor ? vec2(P.x, -P.z) : P.xy;
        float sd = sdArch(w, uHW, uH);
        float bt = clamp(1.0 - max(w.y, 0.0) / (uH * 1.1), 0.0, 1.0) * 0.9 + 0.05;
        vec3 bleed = dawn(bt + flowOf(w, 3.0)) * exp(-max(sd, 0.0) * 4.2) * 0.9 * apS;
        // aurora: a soft wash of dawn light across the back of the room, running round the cove onto the floor
        vec3 aur = vec3(0.0);
        if (uAur > 0.001) {
          float env = exp(-(pow(w.x / 2.9, 2.0) + pow((w.y - 0.9) / 1.5, 2.0)));
          float tt = 0.88 - 0.78 * smoothstep(-1.0, 2.8, w.y) + 0.1 * sin(w.x * 0.8 + uTime * 0.12) + 0.14 * snoise(vec3(w * 0.45, uTime * 0.05));
          aur = sat(dawn(tt), 1.35) * env * uAur * apS * 0.36;
        }
        // bloom stand-in: a wide, faint halo of the aperture's light over everything near it
        bleed += dawn(0.45 + flowOf(w, 5.0)) * exp(-max(sd, 0.0) * 1.1) * 0.16 * apS;
        vec3 col;

        if (onFloor) {
          vec3 pl = pool(P) * uGain * gainL * apS;
          float r = length(P.xz - vec2(-0.6, 2.6));
          float ph = r * 3.0 - uTime * 0.42;
          float rip = 1.0 + uRip * 0.1 * cos(ph) * exp(-r * 0.22);
          col = alb * (amb + pl + bleed * 0.8 + aur * 0.6) * rip;
        } else {
          // the wall, with the recessed aperture
          float e = 0.03 + 0.16 * min(uAur, 1.0);
          float inside = 1.0 - smoothstep(-e, e, sd);
          vec3 wallC = alb * (amb + bleed * 0.8 * (1.0 - inside) + aur);
          // the recess: look through the opening to the back plane, past a reveal with soft occlusion
          float DEPTH = 0.3 * (1.0 - 0.6 * min(uAur, 1.0));
          vec3 P2 = P + rd * (DEPTH / max(-rd.z, 0.05));
          float sd2 = sdArch(P2.xy, uHW, uH);
          float vis = (1.0 - smoothstep(-0.02, 0.02, sd2)) * (0.6 + 0.4 * smoothstep(0.0, 0.2, P2.y));              // the back plane is visible
          float gt = 1.0 - P2.y / uH + flowOf(P2.xy, 1.3);
          vec3 back = sat(dawn(gt), 1.3) * 0.95 * apS;
          back *= 1.0 + 0.06 * sin(P2.x * 2.4 + uTime * 0.14);
          back *= 1.0 - 0.22 * smoothstep(0.2, 0.5, abs(P2.x) / uHW * 0.5);
          // the reveal: the side faces of the recess, lit by the opening and dark toward the front
          float depthT = smoothstep(0.0, 0.1, sd2);
          vec3 side = alb * (amb * 0.5 + aur * 0.9 + dawn(0.5 + 0.3 * smoothstep(0.0, 1.6, P.y)) * 0.32 * apS) * (0.35 + 0.65 * (1.0 - depthT));
          side *= 1.0 - 0.4 * exp(-max(-sd, 0.0) * 14.0);              // occlusion tucked under the rim
          vec3 inner = mix(side, back, vis);
          col = mix(wallC, inner, inside);
        }

        // frosted glass panels, far to near: tinted, translucent, with a bright rim and edge
        for (int i = 0; i < ${NP}; i++) {
          if (uPon[i] < 0.005) continue;
          float yw = uYaw[i];
          vec3 ni = vec3(sin(yw), 0.0, cos(yw)), ri = vec3(cos(yw), 0.0, -sin(yw));
          vec3 Ci = vec3(uPx[i], 0.0, uPz[i]);
          float t = dot(Ci - ro, ni) / dot(rd, ni);
          if (t <= 0.0 || t > ts + 0.002) continue;
          vec3 pp = ro + rd * t;
          vec2 pl = vec2(dot(pp - Ci, ri), pp.y) / uPs[i];
          float dd = sdArch(pl, 0.5, PH) * uPs[i];
          float aa = fwidth(dd) * 0.8 + 0.008 + 0.05 * abs(t - uFocus) / uFocus;     // depth of field
          float m = 1.0 - smoothstep(-aa, aa, dd);
          float v = clamp(pl.y / PH, 0.0, 1.0);
          vec3 tint = dawn(1.0 - v + flowOf(pl, float(i)) + 0.05 * float(i));
          float fr = pow(1.0 - abs(dot(ni, rd)), 3.0);
          float edge = exp(-max(-dd, 0.0) * 34.0) * m * (0.5 + 0.5 * smoothstep(0.3, 0.95, v));
          float outer = exp(-max(dd, 0.0) * 14.0) * (1.0 - m) * 0.18;
          float al = m * (0.3 + 0.12 * (1.0 - v)) * 1.0 * smoothstep(0.0, 0.28, v + 0.04) * uPon[i] * uIntro;
          // frosted: the glass takes the colour of what is behind it, softly
          vec3 bgm = vec3(dot(col, vec3(0.2126, 0.7152, 0.0722)));
          col = mix(col, mix(col, bgm, 0.35), al);
          col = col * (1.0 - al) + tint * 0.34 * al;
          vec3 rim = mix(tint, vec3(1.0), 0.2) * (edge * 0.6 * smoothstep(0.0, 0.3, v + 0.05) + fr * 0.3 * m) * uPon[i] * uIntro;
          col += rim * 1.0;
          col += tint * outer * uPon[i] * 0.8 * uIntro;
        }

        // tone map, to sRGB
        col = aces(col);
        col = pow(col, vec3(1.0 / 2.2));

        // the room fades into the tile at its edges: transparent, so no fringe and no cut at the tile edge
        vec2 qa = pow(abs(n), vec2(3.0));
        float alpha = 1.0 - smoothstep(0.55, 1.0, pow(qa.x + qa.y, 1.0 / 3.0));

        // finish: the light expands from the doorway to fill the frame (decelerating)
        float fr2 = 1.0 - pow(1.0 - uFinish, 3.0);
        vec2 fq = (vUv - vec2(0.5 - uSx * 0.5, 0.42)) * vec2(uAspect, 1.0);
        float fa = 1.0 - smoothstep(fr2 * 0.4, fr2 * (1.6 + uAspect), length(fq));
        fa = clamp(fa * 1.4, 0.0, 1.0) * smoothstep(0.0, 0.2, uFinish);
        vec3 veil = pow(dawn(1.0 - vUv.y * 0.95 + 0.05 * sin(uTime * 0.2)), vec3(1.0 / 2.2));
        veil = mix(veil, vec3(1.0), 0.3 + 0.15 * uFinish);
        col = mix(col, veil, fa);
        alpha = max(alpha, fa);

        col = clamp(col, 0.0, 1.0);
        gl_FragColor = vec4(col, alpha);
      }`;

    const mat = new ShaderMaterial({
      uniforms, transparent: true, depthTest: false, depthWrite: false, blending: NormalBlending,
      vertexShader: /* glsl */`varying vec2 vUv; void main() { vUv = uv; gl_Position = vec4(position.xy, 0.0, 1.0); }`,
      fragmentShader: frag,
    });
    const geo = new PlaneGeometry(2, 2);
    const quad = new Mesh(geo, mat);
    quad.frustumCulled = false;
    scene.add(quad);

    /* ------------------------------------------- the stage colour the canvas sits on */
    // The scene is always the night look, on the always-dark --stage surface. It composites over that
    // surface with alpha (nothing is painted in the stage colour), so the haze fades into it with no
    // fringe; the stage tone only sets the plaster's ambient.
    const probe = document.createElement("span");
    probe.style.cssText = "position:absolute;visibility:hidden;pointer-events:none";
    function readStage() {
      probe.style.color = "var(--stage, var(--tile, #121214))";
      host.appendChild(probe);
      const m = getComputedStyle(probe).color.match(/[\d.]+/g) || ["18", "18", "20"];
      probe.remove();
      uniforms.uStage.value.set(m[0] / 255, m[1] / 255, m[2] / 255);
    }
    readStage();
    const timers = new Set();
    function later(fn, ms) {
      const id = setTimeout(() => { timers.delete(id); fn(); }, ms);
      timers.add(id);
    }

    /* ------------------------------------------------------------------- poses */
    const sp = { x: {}, v: {}, t: {} };
    let step = startStep;
    KEYS.forEach((k) => { sp.x[k] = POSES[step][k]; sp.v[k] = 0; sp.t[k] = POSES[step][k]; });
    let pending = [];               // staggered retargets: { at, k, val }
    function delayFor(k, dir) {
      const m = /^(pz|px|yaw|on|sc)(\d)$/.exec(k);
      if (m) return (dir >= 0 ? +m[2] : NP - 1 - m[2]) * STAGGER;
      if (k === "str" || k === "hw" || k === "h" || k === "pen" || k === "gain") return 90;
      if (k === "aur" || k === "rip") return 180;
      return 0;
    }

    /* ---------------------------------------------------------------- sizing */
    let width = 0, height = 0, aspect = 1;
    function resize() {
      const w = Math.round(host.clientWidth), h = Math.round(host.clientHeight);
      if (!w || !h) return false;
      width = w; height = h; aspect = w / h;
      readStage();
      // the canvas overscans the host (which clips it), so the blur never samples past the canvas edge
      // inside the tile; the scene fades to transparent at the canvas edge, so it ends in the stage colour
      const blur = Math.max(2, Math.min(w, h) * HAZE);
      const over = Math.ceil(blur * 3);
      const cw = w + 2 * over, ch = h + 2 * over;
      canvas.style.left = canvas.style.top = `${-over}px`;
      canvas.style.width = `${cw}px`; canvas.style.height = `${ch}px`;
      canvas.style.filter = `blur(${blur.toFixed(1)}px) saturate(1.1)`;
      renderer.setPixelRatio(RENDER_SCALE * (coarse ? 1 : Math.min(window.devicePixelRatio || 1, 1.5)));
      renderer.setSize(cw, ch, false);
      aspect = cw / ch;
      uniforms.uAspect.value = aspect;
      draw();                       // setSize cleared the buffer: draw now, so no empty frame shows
      if (!running && visible && !destroyed && !document.hidden && !isReduced()) play();
      return true;
    }
    const ro = new ResizeObserver(resize);
    ro.observe(host);

    /* ---------------------------------------------------------------- pointer */
    let pointer = null;
    const onMove = (e) => { if (e.pointerType === "mouse" || e.pointerType === "pen") pointer = { x: e.clientX }; };
    const onLeave = () => { pointer = null; };
    window.addEventListener("pointermove", onMove, { passive: true });
    document.addEventListener("pointerleave", onLeave);

    /* ------------------------------------------------------------------ draw */
    let clock = 0, leanAz = 0, pulseAt = -1e9, pulseT = 1, lastPulse = -1e9, finishT = -1, finishAt = 0, finishDone = null;
    const fwd = new Vector3(), right = new Vector3(), up = new Vector3(), pos = new Vector3(), tgt = new Vector3();

    function applyPose(breathe) {
      const x = sp.x;
      // narrow hosts keep the composition by turning and spreading less and re-centring (the arch itself is never distorted)
      const k = Math.max(0.45, Math.min(1, aspect / 1.5));
      const az = rad((x.az + breathe) * (0.4 + 0.6 * k) + leanAz);
      pos.set(Math.sin(az) * x.dist, x.cy, Math.cos(az) * x.dist);
      tgt.set(0, x.ty, 0);
      fwd.copy(tgt).sub(pos).normalize();
      right.crossVectors(fwd, up.set(0, 1, 0)).normalize();
      up.crossVectors(right, fwd).normalize();
      uniforms.uCamPos.value.copy(pos);
      uniforms.uFwd.value.copy(fwd); uniforms.uRight.value.copy(right); uniforms.uUp.value.copy(up);
      uniforms.uTan.value = Math.tan(rad(x.fov) / 2) * Math.max(1, 1.3 / aspect);
      uniforms.uFocus.value = pos.distanceTo(tgt);
      uniforms.uSx.value = x.sx * Math.min(1, aspect / 1.2);
      uniforms.uHW.value = x.hw; uniforms.uH.value = x.h; uniforms.uApStr.value = x.str;
      uniforms.uAur.value = x.aur; uniforms.uPen.value = x.pen; uniforms.uRip.value = x.rip; uniforms.uGain.value = x.gain;
      for (let i = 0; i < NP; i++) {
        uniforms.uPz.value[i] = x["pz" + i] * (0.5 + 0.5 * k); uniforms.uPx.value[i] = x["px" + i] * k;
        uniforms.uYaw.value[i] = rad(x["yaw" + i]);
        uniforms.uPon.value[i] = Math.max(0, Math.min(1, x["on" + i])); uniforms.uPs.value[i] = x["sc" + i];
      }
      uniforms.uPulse.value = pulseT < 1 ? Math.pow(Math.sin(Math.PI * pulseT), 2) : 0;
    }
    function draw(breathe = 0) {
      if (!width) return;
      applyPose(breathe);
      renderer.render(scene, camera);
    }

    /* ------------------------------------------------------------------ loop */
    let running = false, visible = true, raf = 0, last = 0, drawn = 0, introAt = null, destroyed = false;
    const easeOut = (x) => 1 - Math.pow(1 - x, 3);

    function frame(now) {
      raf = requestAnimationFrame(frame);
      if (drawn && now - drawn < FRAME_MS - 2) return;
      drawn = now;
      const dt = last ? Math.min((now - last) / 1000, 0.1) : 0;
      last = now;
      clock += dt;
      if (introAt === null) introAt = now;
      uniforms.uTime.value = 20 + clock;                     // start mid-flow
      uniforms.uIntro.value = easeOut(Math.min((now - introAt) / 2000, 1));

      if (pending.length) {
        pending = pending.filter((p) => (now >= p.at ? (retarget(sp, p.k, p.val), false) : true));
      }
      for (const k of KEYS) springStep(sp, k, dt);

      // the camera breathes slowly around the room, and leans a little toward a fine pointer
      let lean = 0;
      if (pointer) lean = Math.max(-1, Math.min(1, (pointer.x - window.innerWidth / 2) / (window.innerWidth / 2))) * 1.4;
      leanAz += (lean - leanAz) * (1 - Math.exp(-dt * 2));
      if (pulseT < 1) pulseT = Math.min(1, (now - pulseAt) / 600);
      uniforms.uLx.value = 0.12 + 0.07 * Math.sin(clock * 0.06);   // the light drifts, very slowly

      if (finishT >= 0) {
        finishT = (now - finishAt) / 1000;                       // real time: a slow frame rate cannot stretch it
        const p = Math.min(1, finishT / 0.8);
        uniforms.uFinish.value = p;
        if (p >= 1 && finishDone) { const f = finishDone; finishDone = null; f(); }
      }
      draw(2.2 * Math.sin(clock * 0.11));
    }
    function play() {
      if (running || destroyed || isReduced() || !width) return;
      running = true; last = 0; drawn = 0;
      raf = requestAnimationFrame(frame);
    }
    function pause() {
      running = false;
      cancelAnimationFrame(raf);
    }
    /* a still, composed frame: static flow and grain, no breathing */
    function snap() {
      pending = [];
      KEYS.forEach((k) => { sp.x[k] = sp.t[k]; sp.v[k] = 0; });
      leanAz = 0;
      uniforms.uTime.value = 26; uniforms.uIntro.value = 1; uniforms.uLx.value = 0.12;
      pulseT = 1;
      if (finishT >= 0) uniforms.uFinish.value = 1;
      draw(0);
    }
    function still() { pause(); snap(); }

    const io = new IntersectionObserver(([e]) => {
      const was = visible;
      visible = e.isIntersecting;
      if (isReduced()) { visible && !was && still(); return; }
      visible && !document.hidden ? play() : pause();
    });
    io.observe(host);
    const onVis = () => { if (!isReduced()) visible && !document.hidden ? play() : pause(); };
    document.addEventListener("visibilitychange", onVis);
    const onReduced = () => (isReduced() ? still() : visible && !document.hidden ? (introAt = null, play()) : draw());
    reduced.addEventListener("change", onReduced);
    const onLost = (e) => { e.preventDefault(); pause(); };
    const onRestored = () => { isReduced() ? still() : visible && !document.hidden ? play() : draw(); };
    canvas.addEventListener("webglcontextlost", onLost);
    canvas.addEventListener("webglcontextrestored", onRestored);

    /* ------------------------------------------------------------------- API */
    function go(s, o = {}) {
      if (destroyed) return;
      s = Math.max(0, Math.min(MAX_STEP, Number(s) | 0));
      if (s === step) return;
      const dir = o.dir === -1 ? -1 : 1;
      step = s;
      const P = POSES[s];
      if (isReduced() || !running) {
        KEYS.forEach((k) => { sp.t[k] = P[k]; });
        snap();
        if (isReduced() && canvas.animate) canvas.animate([{ opacity: 0.15 }, { opacity: 1 }], { duration: 180, easing: "ease-out" });
        else uniforms.uIntro.value = 1;
        return;
      }
      const now = performance.now();
      pending = pending.filter((p) => !KEYS.includes(p.k));      // a new go() replaces what was waiting
      for (const k of KEYS) {
        const dl = delayFor(k, dir);
        if (dl === 0) retarget(sp, k, P[k]);
        else pending.push({ at: now + dl, k, val: P[k] });
        sp.t[k] = dl === 0 ? P[k] : sp.t[k];
      }
    }
    function pulse() {
      if (destroyed || isReduced() || !running) return;
      const now = performance.now();
      if (now - lastPulse < 700) return;
      lastPulse = pulseAt = now;
      pulseT = 0;
    }
    function finish() {
      if (destroyed) return Promise.resolve();
      if (finishT >= 0 && !finishDone && uniforms.uFinish.value >= 1) return Promise.resolve();
      if (isReduced() || !running) {
        finishT = 0; uniforms.uFinish.value = 1; draw();
        return Promise.resolve();
      }
      finishT = 0; finishAt = performance.now();
      return new Promise((resolve) => {
        const prev = finishDone;
        let done = false;
        const end = () => { if (!done) { done = true; prev && prev(); resolve(); } };
        finishDone = end;
        later(end, 1000);                                        // a stalled loop must not hold the flow
      });
    }
    function destroy() {
      if (destroyed) return;
      destroyed = true;
      pause();
      if (finishDone) { const f = finishDone; finishDone = null; f(); }
      timers.forEach(clearTimeout); timers.clear();
      ro.disconnect(); io.disconnect();
      reduced.removeEventListener("change", onReduced);
      document.removeEventListener("visibilitychange", onVis);
      document.removeEventListener("pointerleave", onLeave);
      window.removeEventListener("pointermove", onMove);
      canvas.removeEventListener("webglcontextlost", onLost);
      canvas.removeEventListener("webglcontextrestored", onRestored);
      geo.dispose(); mat.dispose();
      renderer.dispose();
      renderer.forceContextLoss();
      canvas.remove();
      grain.remove();
      probe.remove();
    }

    resize();
    if (isReduced()) still();
    else if (!document.hidden) play();
    return { go, pulse, finish, destroy, canvas, get step() { return step; } };
  }

  window.OnboardingScene = { supported, mount };
})();
