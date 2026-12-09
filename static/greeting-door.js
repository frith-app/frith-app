/* The lit doorway over the Chat and Code greetings, drawn with three.js.
   Ported from the landing page hero (shiel-app/landing-page, js/gate.js): one arch of dawn light
   with no frame, its gradient slowly flowing, film grain and a soft shimmer over it, and the light
   it throws on the floor: sharp at the threshold, spreading and blurring as it travels out. The
   throw leans toward the pointer and the camera shifts with it, so the floor reads in perspective.

   The greeting's doorway stands at the left of its column, so the throw leans to the right at rest
   (LEAN) and sways around that, and the light fades out at the greeting's padding lines (uClip):
   it never spills into the padding or reaches the tile's edge.

   Differences from the landing page, because this sits on a tile and not on the black ground:
   - the canvas is transparent, so it works on the light and dark tile alike; the light is
     composited over the tile instead of added to black
   - the canvas spans the thread's width over the greeting (.empty), behind its text
   - the camera keeps the landing page's proportions (focal length / door height) whatever the
     canvas size, so a small door throws the same floor
   - it renders at most 30 frames a second, only while the greeting is on screen, and the light
     comes up again each time the greeting reappears; a resize (the sidebar sliding) redraws at
     once, because resizing clears the canvas, so the door tracks its anchor with no gap

   Day mode: the dark theme is night, a lit doorway. On the light theme the doorway stands on a
   glossy floor, like a product shot on a white sweep, and throws no light: its mirror image fades
   out beneath it with a slight ripple, softer and fainter with depth, and now and then a glass
   sheen crosses the opening. The reflection is a second mesh, the arch mirrored through the floor
   plane (scale.y = -1 below y = 0): with the camera above the floor a mirrored mesh renders exactly
   as a planar reflection, with no render target. The arch itself is deepened a little so it holds
   on white, and the floor keeps only the seam and a faint contact shade under the threshold. The
   shaders read uDay (0 night, 1 day) and uTile (the tile colour); the day look is mixed over the
   unchanged night look, and uDay eases between the two over about 600 ms when the theme changes.

   Markup: the greeting holds a `.empty-door` (the layout anchor: the 3D door is drawn exactly
   over it). Its `.empty-door-light` is the CSS fallback, shown only when WebGL is not available
   (`.empty.door-fallback`). `.empty.door-gl` hides it once the canvas draws.

   window.GreetingDoor.attach(emptyEl) wires one greeting; #empty (Chat) is wired on load and
   code.js wires its own. three.js is loaded on first use. */
(() => {
  "use strict";
  const THREE_URL = "./vendor/three-0.187.0/three.min.js";
  const FOCAL = 4.04;              // focal length in door heights: the landing hero at 1440 × 900
  const FRAME_MS = 1000 / 30;
  const LEAN = 0.42;               // the throw's resting lean to the right, in door widths per door width out
  let threeP = null;
  const loadThree = () => (threeP ||= import(THREE_URL));

  function attach(empty) {
    if (!empty || empty.dataset.door) return;
    const anchor = empty.querySelector(".empty-door");
    if (!anchor) return;
    empty.dataset.door = "1";
    loadThree().then((T) => start(T, empty, anchor)).catch(() => empty.classList.add("door-fallback"));
  }

  function start(T, empty, anchor) {
    const { WebGLRenderer, Scene, PerspectiveCamera, PlaneGeometry, ShaderMaterial, Mesh, Vector3, NormalBlending, LinearSRGBColorSpace } = T;
    const thread = empty.closest(".thread") || empty.parentElement;
    const reduced = matchMedia("(prefers-reduced-motion: reduce)");
    const canvas = document.createElement("canvas");
    canvas.className = "door-canvas";
    canvas.setAttribute("aria-hidden", "true");

    let renderer;
    try {
      renderer = new WebGLRenderer({ canvas, antialias: true, alpha: true, powerPreference: "low-power" });
    } catch (e) {
      empty.classList.add("door-fallback");   // no WebGL: the CSS doorway shows
      return;
    }
    empty.prepend(canvas);
    // The shaders write sRGB values directly (the same hex stops as --dawn), so no conversion on output.
    renderer.outputColorSpace = LinearSRGBColorSpace;
    renderer.setPixelRatio(Math.min(devicePixelRatio || 1, 2));
    renderer.setClearColor(0x000000, 0);

    /* ------------------------------------------------------------- geometry, in door widths */
    const W = 1;                 // the arch is 108 wide and 138 tall in the mark
    const H = 138 / 108;
    const PAD = 0.55;            // room around the arch for its glow

    const scene = new Scene();
    const camera = new PerspectiveCamera(26, 1, 0.1, 100);

    const uniforms = {
      uTime: { value: 0 },
      uIntro: { value: 0 },
      uShear: { value: LEAN },
      uClip: { value: new Vector3(0, 1e6, 1) },   // x: left padding line, y: right, z: fade; device px
      uReach: { value: 2.3 },
      uW: { value: W },
      uH: { value: H },
      uPad: { value: PAD },
      uDay: { value: 0 },
      uTile: { value: new Vector3(0.953, 0.953, 0.949) },
      uInk: { value: new Vector3(0.95, 0.95, 0.945) },
    };

    /* ----------------------------------------------------------------- shared GLSL */
    const common = /* glsl */`
      uniform float uTime, uIntro, uShear, uReach, uW, uH, uPad;
      uniform vec3 uInk, uClip, uTile;
      uniform float uDay;

      // 1 inside the greeting's padding lines, fading to 0 at them: the light stays out of the padding
      float clipMask() {
        float x = gl_FragCoord.x;
        return smoothstep(uClip.x, uClip.x + uClip.z, x) * (1.0 - smoothstep(uClip.y - uClip.z, uClip.y, x));
      }

      // --dawn, top to bottom, as sRGB
      vec3 dawn(float t) {
        t = clamp(t, 0.0, 1.0);
        vec3 c0 = vec3(0.337, 0.639, 0.984);   // #56A3FB
        vec3 c1 = vec3(0.624, 0.722, 0.980);   // #9FB8FA  26%
        vec3 c2 = vec3(0.839, 0.792, 0.922);   // #D6CAEB  47%
        vec3 c3 = vec3(0.937, 0.824, 0.851);   // #EFD2D9  62%
        vec3 c4 = vec3(0.976, 0.804, 0.745);   // #F9CDBE  80%
        vec3 c5 = vec3(0.922, 0.706, 0.584);   // #EBB495 100%
        if (t < 0.26) return mix(c0, c1, t / 0.26);
        if (t < 0.47) return mix(c1, c2, (t - 0.26) / 0.21);
        if (t < 0.62) return mix(c2, c3, (t - 0.47) / 0.15);
        if (t < 0.80) return mix(c3, c4, (t - 0.62) / 0.18);
        return mix(c4, c5, (t - 0.80) / 0.20);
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
      float fbm(vec3 p) {
        float f = 0.0, a = 0.5;
        for (int i = 0; i < 4; i++) { f += a * snoise(p); p *= 2.02; a *= 0.5; }
        return f;
      }
      // the arch: signed distance, negative inside; p.y = 0 at the threshold
      float sdArch(vec2 p) {
        float r = uW * 0.5, c = uH - r;
        return p.y < c ? abs(p.x) - r : length(vec2(p.x, p.y - c)) - r;
      }
      // how far the gradient has drifted at p: bands bend with slow noise, never a wipe
      float archFlow(vec2 p) {
        return 0.06 * sin(uTime * 0.21 + p.y * 2.4)
             + 0.11 * fbm(vec3(p * 1.4, uTime * 0.06))
             + 0.05 * sin(uTime * 0.13);
      }
      // animated film grain: a fresh pattern 24 times a second
      float grain(vec2 frag) {
        vec2 q = frag + floor(uTime * 24.0) * vec2(17.13, 31.71);
        return fract(sin(dot(q, vec2(12.9898, 78.233))) * 43758.5453) - 0.5;
      }
    `;

    /* ----------------------------------------------------------------- the door */
    // shared by the door and its reflection: vP = position on the plane, in door widths
    const archVert = /* glsl */`
        uniform float uH, uPad;
        varying vec2 vP;
        void main() {
          vP = vec2(position.x, position.y + (uH + uPad) * 0.5);   // y = 0 at the threshold
          gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0);
        }`;
    const doorMat = new ShaderMaterial({
      uniforms,
      transparent: true,
      depthTest: false,
      depthWrite: false,
      blending: NormalBlending,
      vertexShader: archVert,
      fragmentShader: common + /* glsl */`
        varying vec2 vP;
        void main() {
          vec2 p = vP;
          float d = sdArch(p);
          float aa = fwidth(d) * 0.75;
          float inside = 1.0 - smoothstep(-aa, aa, d);

          // the gradient flows: bands drift and bend with slow noise, never a wipe
          float t = 1.0 - p.y / uH;
          float flow = archFlow(p);
          vec3 col = dawn(t + flow);

          // moving light within the doorway
          col *= 1.0 + 0.06 * snoise(vec3(p * vec2(2.4, 1.6), uTime * 0.14));
          // the mark's soft shading at the jambs
          col *= 1.0 - mix(0.08, 0.03, uDay) * smoothstep(0.24, 0.5, abs(p.x / uW));

          // day: brighter, as if lit from behind: lift the value and keep the hue saturated, so the
          // opening glows on a white tile instead of washing into it
          float lum = dot(col, vec3(0.2126, 0.7152, 0.0722));
          vec3 lit = clamp(mix(vec3(lum), col, 1.3) * 1.1 + 0.03, 0.0, 1.0);
          col = mix(col, lit, uDay);

          // day: a glass sheen, a soft diagonal band leaning about 25 degrees that crosses the
          // opening left to right once every 9 s, in 2.2 s, eased; idle the rest of the time
          float prog = clamp(mod(uTime, 9.0) / 2.2, 0.0, 1.0);
          float env = smoothstep(0.0, 0.3, prog) * (1.0 - smoothstep(0.7, 1.0, prog));
          float sc = mix(-1.3, 0.7, smoothstep(0.0, 1.0, prog));       // band centre, in door widths
          float s = p.x / uW - 0.466 * p.y / uW;                       // constant along the lean
          float band = (1.0 - smoothstep(0.0, 0.175, abs(s - sc))) * env;
          col = mix(col, vec3(1.0), 0.12 * band * uDay);

          // day: a thin rim light just inside the edge, strongest at the crown
          float rim = (1.0 - smoothstep(0.0, 0.04, -d)) * (0.15 + 0.85 * smoothstep(0.55, 0.95, p.y / uH));
          col = mix(col, vec3(1.0), 0.06 * rim * uDay);

          // grain
          col += grain(gl_FragCoord.xy) * mix(0.05, 0.025, uDay);

          // a faint halo around the opening, tinted by the light at that height; none in day
          float halo = exp(-max(d, 0.0) * 7.0) * (1.0 - inside) * 0.16 * (1.0 - uDay) * clipMask();
          halo *= smoothstep(0.0, 0.08, p.y);
          float ht = 1.0 - p.y / uH + flow * 0.5;
          vec3 haloCol = dawn(ht);

          // the light coming up as the greeting opens
          float a = max(inside, halo) * uIntro;
          vec3 outc = inside > 0.0 ? mix(haloCol, col, inside) : haloCol;
          gl_FragColor = vec4(clamp(outc, 0.0, 1.0), clamp(a, 0.0, 1.0));
        }`,
    });
    const door = new Mesh(new PlaneGeometry(W + PAD * 2, H + PAD), doorMat);
    door.position.set(0, (H + PAD) / 2, 0);
    door.renderOrder = 1;

    /* ------------------------------------------------- the reflection (day): the arch, mirrored */
    // the same plane as the door, flipped through the floor (y = 0), drawn before the floor. vP.y is
    // 0 at the threshold and grows down into the reflection, so the colours match the door's.
    const reflMat = new ShaderMaterial({
      uniforms,
      transparent: true,
      depthTest: false,
      depthWrite: false,
      blending: NormalBlending,
      side: T.DoubleSide,
      vertexShader: archVert,
      fragmentShader: common + /* glsl */`
        varying vec2 vP;
        void main() {
          // night has no reflection; nothing to draw past where it has faded out
          if (uDay < 0.001 || vP.y > 0.62 * uH) { gl_FragColor = vec4(0.0); return; }
          vec2 p = vP;
          // a polished floor that is not quite flat: the image ripples, more with depth
          p.x += 0.012 * sin(p.y * 38.0 - uTime * 1.3) * smoothstep(0.0, 0.5, p.y)
               + 0.006 * sin(p.y * 13.0 + uTime * 0.7);
          float d = sdArch(p);
          // blurs with depth
          float aa = fwidth(d) * 0.75 + 0.08 * vP.y;
          float inside = 1.0 - smoothstep(-aa, aa, d);

          // the same flowing gradient as the door, read at the same height
          float t = 1.0 - p.y / uH;
          vec3 col = dawn(t + archFlow(p));
          col *= 1.0 - 0.03 * smoothstep(0.24, 0.5, abs(p.x / uW));
          // lit like the door (reflections only ever show in day), then a little toward the tile
          float lum = dot(col, vec3(0.2126, 0.7152, 0.0722));
          col = clamp(mix(vec3(lum), col, 1.3) * 1.1 + 0.03, 0.0, 1.0);
          col = mix(col, uTile, 0.12);

          // gone by 62% of the door's height
          float fade = pow(1.0 - smoothstep(0.0, 0.62 * uH, vP.y), 1.25);
          float a = inside * fade * 0.6 * uIntro * uDay * clipMask();
          gl_FragColor = vec4(clamp(col, 0.0, 1.0), clamp(a, 0.0, 1.0));
        }`,
    });
    const reflection = new Mesh(new PlaneGeometry(W + PAD * 2, H + PAD), reflMat);
    reflection.position.set(0, -(H + PAD) / 2, 0);
    reflection.scale.y = -1;
    reflection.renderOrder = -1;

    /* ----------------------------------------------------------------- the floor */
    const FLOOR_DEPTH = 8;
    const floorMat = new ShaderMaterial({
      uniforms,
      transparent: true,
      depthTest: false,
      depthWrite: false,
      blending: NormalBlending,
      vertexShader: /* glsl */`
        varying vec3 vW;
        void main() {
          vec4 w = modelMatrix * vec4(position, 1.0);
          vW = w.xyz;
          gl_Position = projectionMatrix * viewMatrix * w;
        }`,
      fragmentShader: common + /* glsl */`
        varying vec3 vW;
        void main() {
          float z = vW.z;                       // distance out from the threshold
          float reach = uReach * (0.35 + 0.65 * uIntro);
          float x = vW.x - uShear * z;          // the throw leans with the light's angle

          // the opening widens as it travels; its edge is crisp at the door and blurs with distance
          float halfW = uW * 0.5 + 0.24 * z;
          float blur = 0.003 + 0.34 * z * z / (0.6 + z);
          // light disperses: a noise-warped edge that grows with distance
          float warp = snoise(vec3(x * 1.2, z * 0.8 - uTime * 0.11, uTime * 0.05)) * 0.16 * z;
          float side = 1.0 - smoothstep(halfW - blur, halfW + blur, abs(x) + warp);

          float fall = pow(clamp(1.0 - z / reach, 0.0, 1.0), 2.1);
          float shimmer = 0.8 + 0.4 * fbm(vec3(x * 1.6, z * 1.1 - uTime * 0.16, uTime * 0.05));
          float light = clamp(side * fall * mix(1.0, shimmer, smoothstep(0.0, 1.2, z)) * 0.58 * uIntro, 0.0, 1.0);

          // far floor is lit by the top of the doorway, near floor by the bottom
          float t = 1.0 - z / reach * 0.9 + 0.04 * sin(uTime * 0.21);
          vec3 col = dawn(t) + grain(gl_FragCoord.xy) * 0.1;
          float m = clipMask();

          // the seam where floor meets wall, fading out to the sides, in the ink colour
          float seam = (1.0 - smoothstep(0.0, 0.012, z)) * (1.0 - smoothstep(0.7, 5.5, abs(vW.x))) * 0.09;

          // light over seam
          float lightN = light * m;
          seam *= m;
          float a = lightN + seam * (1.0 - lightN);
          vec3 c = a > 0.0 ? (col * lightN + uInk * seam * (1.0 - lightN)) / a : col;

          // day: a glossy floor, no throw. only the seam and a very soft contact shade under the threshold
          if (uDay > 0.001) {
            // the seam in the ink colour (seam already carries the clip mask), a touch fainter than night
            float aK = seam * (0.07 / 0.09) * (1.0 - smoothstep(0.7, 2.6, abs(vW.x)));
            // contact shade directly under the door
            float contact = (1.0 - smoothstep(0.0, 0.06, z)) * (1.0 - smoothstep(0.35, 0.6, abs(vW.x))) * 0.05 * m;
            vec3 shadeCol = uTile * 0.85;

            // over: contact shade, then the seam
            float aD = contact;
            vec3 cD = shadeCol * contact;
            cD = uInk * aK + cD * (1.0 - aK);
            aD = aK + aD * (1.0 - aK);
            vec3 dayC = aD > 0.0 ? cD / aD : shadeCol;
            c = mix(c, dayC, uDay);
            a = mix(a, aD, uDay);
          }
          gl_FragColor = vec4(clamp(c, 0.0, 1.0), clamp(a, 0.0, 1.0));
        }`,
    });
    const floor = new Mesh(new PlaneGeometry(16, FLOOR_DEPTH), floorMat);
    floor.rotation.x = -Math.PI / 2;
    floor.position.set(0, 0, FLOOR_DEPTH / 2);
    floor.renderOrder = 0;

    scene.add(reflection, floor, door);

    /* ------------------------------------------- ink and tile colours, and the day/night target */
    const probe = document.createElement("span");
    let dayTarget = 0;
    function readColor(name, fallback) {
      probe.style.color = `var(${name})`;
      empty.append(probe);
      const m = getComputedStyle(probe).color.match(/[\d.]+/g) || fallback;
      probe.remove();
      return [m[0] / 255, m[1] / 255, m[2] / 255];
    }
    function readInk() {
      const ink = readColor("--ink", ["243", "243", "241"]);
      uniforms.uInk.value.set(ink[0], ink[1], ink[2]);
      const tile = readColor("--tile", ["243", "243", "242"]);
      uniforms.uTile.value.set(tile[0], tile[1], tile[2]);
      const lin = (c) => (c <= 0.04045 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4));
      dayTarget = 0.2126 * lin(tile[0]) + 0.7152 * lin(tile[1]) + 0.0722 * lin(tile[2]) > 0.5 ? 1 : 0;
    }
    readInk();
    uniforms.uDay.value = dayTarget;     // no fade on load
    // a theme change: ease to the new look while the loop runs, else switch at once
    const repaint = () => { readInk(); if (!running) { uniforms.uDay.value = dayTarget; render(); } };
    new MutationObserver(repaint).observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
    matchMedia("(prefers-color-scheme: dark)").addEventListener("change", repaint);

    /* ----------------------------------------------------------------- camera fit */
    // The canvas spans the thread's width over the greeting; the 3D door is placed exactly over
    // .empty-door: same centre, same height. The focal length is a fixed number of door heights,
    // so the camera sits at the same distance from the door as on the landing page.
    const CAM_LIFT = 0.78 * H;          // eye height
    const LOOK_Y = 0.5 * H;
    const baseD = H * FOCAL;
    let doorScreenX = 0;                // in viewport px, for the pointer lean
    const v = new Vector3();
    function layout() {
      const tr = thread.getBoundingClientRect();
      const er = empty.getBoundingClientRect();
      const ar = anchor.getBoundingClientRect();
      const w = Math.round(thread.clientWidth), h = Math.round(empty.clientHeight);
      if (!w || !h || !ar.height) return false;
      canvas.style.left = `${tr.left + thread.clientLeft - er.left}px`;
      canvas.style.width = `${w}px`;
      canvas.style.height = `${h}px`;
      renderer.setSize(w, h, false);
      const cs = getComputedStyle(empty), pr = renderer.getPixelRatio();
      const canvasLeft = tr.left + thread.clientLeft;
      const padL = parseFloat(cs.paddingLeft) || 0, padR = parseFloat(cs.paddingRight) || 0;
      const fade = Math.max(8, Math.min(padL, padR) * 0.6);
      uniforms.uClip.value.set((er.left + padL - canvasLeft) * pr, (er.right - padR - canvasLeft) * pr, fade * pr);
      const tx = ar.left - (tr.left + thread.clientLeft) + ar.width / 2;
      const ty = ar.top - er.top + ar.height / 2;
      camera.fov = (2 * Math.atan(h / (2 * FOCAL * ar.height)) * 180) / Math.PI;
      camera.aspect = w / h;
      camera.clearViewOffset();
      placeCamera(0);
      v.set(0, LOOK_Y, 0).project(camera);
      const px = ((v.x + 1) / 2) * w, py = ((1 - v.y) / 2) * h;
      camera.setViewOffset(w, h, px - tx, py - ty, w, h);
      doorScreenX = ar.left + ar.width / 2;
      render();   // setSize cleared the buffer: draw now, so no resized frame is ever shown empty
      return true;
    }
    function placeCamera(shiftX) {
      camera.position.set(shiftX, CAM_LIFT, baseD);
      camera.lookAt(0, LOOK_Y, 0);
      camera.updateProjectionMatrix();
      camera.updateMatrixWorld();
    }
    const ro = new ResizeObserver(() => layout());
    ro.observe(thread); ro.observe(empty); ro.observe(anchor);
    // on phones the greeting sits low (chat.css), so the door moves whenever what is under it changes
    // (starters, the recent list, a line that wraps) without changing size: measure again then too
    let relayoutAt = 0;
    new MutationObserver(() => {
      if (!relayoutAt) relayoutAt = setTimeout(() => { relayoutAt = 0; layout(); });
    }).observe(empty, { childList: true, subtree: true, characterData: true, attributes: true, attributeFilter: ["hidden"] });
    document.fonts && document.fonts.ready.then(layout);

    /* ----------------------------------------------------------------- pointer */
    let pointerX = null;      // viewport px, null when no fine pointer has moved
    addEventListener("pointermove", (e) => { if (e.pointerType === "mouse" || e.pointerType === "pen") pointerX = e.clientX; }, { passive: true });
    document.addEventListener("pointerleave", () => { pointerX = null; });

    /* ----------------------------------------------------------------- loop */
    let running = false, visible = false, raf = 0, last = 0, drawn = 0, clock = 0, introAt = null;
    let shear = LEAN, shift = 0;
    const easeOut = (x) => 1 - Math.pow(1 - x, 3);

    function render() {
      placeCamera(shift);
      renderer.render(scene, camera);
    }

    function frame(now) {
      raf = requestAnimationFrame(frame);
      if (drawn && now - drawn < FRAME_MS - 2) return;
      drawn = now;
      const dt = last ? Math.min((now - last) / 1000, 0.1) : 0;
      last = now;
      clock += dt;
      if (introAt === null) introAt = now;
      uniforms.uTime.value = 20 + clock;   // start mid-flow, never at a blank frame
      uniforms.uIntro.value = easeOut(Math.min((now - introAt) / 2400, 1));

      // lean toward the pointer, or sway slowly when there is none
      let targetShear, targetShift;
      if (pointerX !== null) {
        const rel = Math.max(-1, Math.min(1, (pointerX - doorScreenX) / (innerWidth * 0.5)));
        targetShear = LEAN + rel * 0.22;
        targetShift = rel * 0.55;
      } else {
        targetShear = LEAN + Math.sin(clock * 0.25) * 0.08;
        targetShift = Math.sin(clock * 0.25) * 0.15;
      }
      const k = 1 - Math.exp(-dt * 2.4);
      shear += (targetShear - shear) * k;
      shift += (targetShift - shift) * k;
      uniforms.uShear.value = shear;
      // day and night cross-fade over about 600 ms
      const dd = dayTarget - uniforms.uDay.value;
      uniforms.uDay.value = Math.abs(dd) < 0.003 ? dayTarget : uniforms.uDay.value + dd * (1 - Math.exp(-dt * 7.5));
      render();
    }

    function play() {
      if (running || reduced.matches) return;
      running = true; last = 0; drawn = 0;
      raf = requestAnimationFrame(frame);
    }
    function pause() {
      running = false;
      cancelAnimationFrame(raf);
      uniforms.uDay.value = dayTarget;
    }
    function still() {
      // reduced motion: a single lit frame, no flow, no lean
      pause();
      uniforms.uTime.value = 26;
      uniforms.uIntro.value = 1;
      uniforms.uShear.value = shear = LEAN;
      shift = 0;
      render();
    }

    new IntersectionObserver(([e]) => {
      const was = visible;
      visible = e.isIntersecting;
      if (visible && !was) { layout(); introAt = null; }   // the light comes up again each time the greeting shows
      if (reduced.matches) return visible && still();
      visible && !document.hidden ? play() : pause();
    }).observe(empty);
    document.addEventListener("visibilitychange", () => {
      if (reduced.matches) return;
      visible && !document.hidden ? play() : pause();
    });
    reduced.addEventListener("change", () => (reduced.matches ? still() : visible && play()));

    layout();
    if (reduced.matches) still();
    empty.classList.add("door-gl");
  }

  window.GreetingDoor = { attach };
  attach(document.getElementById("empty"));
})();
