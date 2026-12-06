/* Frith first-run setup wizard.
   Connects to setup_server.py (/api/setup/*) automatically when served live, and falls back to
   mocked prototype preview mode when opened statically or with ?prototype=1. */
(() => {
  "use strict";
  const $ = (s, r = document) => r.querySelector(s);
  const ico = (id) => `<svg aria-hidden="true"><use href="#i-${id}"/></svg>`;
  const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  const fmt = (gb) => (gb >= 100 ? gb.toFixed(0) : gb.toFixed(1)) + " GB";
  const fmtSize = (gb) => (gb < 1 ? Math.round(gb * 1024) + " MB" : fmt(gb));
  const fmtDisk = (gb) => (gb >= 1000 ? (gb / 1000).toFixed(1) + " TB" : Math.round(gb) + " GB");
  const fmtRange = (a, b) => (Math.round(a) === Math.round(b) ? `about ${Math.round(a)} GB` : `about ${Math.round(a)}–${Math.round(b)} GB`);
  const ext = (href, label) => `<a href="${href}" target="_blank" rel="noopener">${label}${ico("ext")}</a>`;

  // ------------------------------------------------------------------ fallback prototype data
  const LINUX_PATHS = [["Settings", "~/.config/frith"], ["App and data", "~/.local/share/frith-app"],
    ["Models", "~/.local/share/frith-app/models"], ["Logs", "journalctl --user -u frith-app"]];
  const LLAMA_NOTE = { ok: false, t: "No llama.cpp yet", d: "Setup downloads it for you" };
  const NO_NODE = { k: "node", t: "No Node.js", d: "Code mode needs Node.js 20 or newer", fixT: "Node.js 22.12", fixD: "Ready for Code mode" };
  const NO_DOCKER = { k: "docker", t: "No Docker", d: "Only needed to run SearXNG web search here", fixT: "Docker 27.3", fixD: "Setup can run SearXNG search in it" };
  const MACHINES = {
    mac: {
      name: "MacBook Pro, M1 Max, 64 GB", os: "macOS 26.1", osKind: "mac", host: "macbook",
      facts: [["System", "macOS 26.1 (Apple Silicon)"], ["Processor", "Apple M1 Max, 10 cores"], ["Memory", "64 GB, shared by CPU and GPU"],
        ["Graphics", "32-core GPU (Metal)"], ["Free disk", "412 GB on Macintosh HD"]],
      pools: [{ id: "main", label: "Unified memory", gb: 64, sys: 8 }], disk: 412,
      found: [{ ok: true, t: "Ollama is running", d: "Port 11434, with 2 models" }, { ok: true, t: "Node.js 22.12", d: "Ready for Code mode" },
        { ok: true, t: "Tailscale", d: "Signed in to your tailnet" }, LLAMA_NOTE, { ok: false, t: "No Draw Things CLI", d: "Setup can install it for images" }, NO_DOCKER],
      has: { ollama: true, node: true, tailscale: true, xcode: true }, accel: "mac",
      llama: { build: "macOS arm64, Metal", mb: 34 }, torch: "PyTorch for Apple Silicon (MPS)",
      svc: "launchd agent", svcPath: "~/Library/LaunchAgents/local.frith.app.plist",
      paths: [["Settings", "~/.config/frith"], ["App and data", "~/.local/share/frith-app"],
        ["Models", "~/.local/share/frith-app/models"], ["Logs", "~/Library/Logs/frith"]],
      ip: "192.168.1.23", tailscaleDns: "macbook.your-tailnet.ts.net",
      ollamaTags: [{ tag: "qwen3:30b-a3b", gb: 18.6 }, { tag: "gemma3:27b", gb: 17.4 }],
      defaults: { model: "qwen4-35b-a3b", ctx: 128, parallel: 2, images: ["wai", "flux2"], comfy: "install" },
    },
    rtx: {
      name: "Desktop, RTX 4090, 64 GB RAM", os: "Ubuntu 24.04", osKind: "linux", host: "desktop",
      facts: [["System", "Ubuntu 24.04 LTS (x64)"], ["Processor", "AMD Ryzen 9 7950X, 16 cores"], ["Memory", "64 GB RAM"],
        ["Graphics", "NVIDIA GeForce RTX 4090, 24 GB (CUDA 12.8, driver 570)"], ["Free disk", "1.8 TB on /home"]],
      pools: [{ id: "vram", label: "GPU memory", gb: 24, sys: 0.8 }, { id: "ram", label: "System RAM", gb: 64, sys: 6 }], disk: 1830,
      found: [{ ok: true, t: "ComfyUI is running", d: "Port 8188, installed in ~/ComfyUI" }, { ok: true, t: "Docker 27.3", d: "Setup can run SearXNG search in it" },
        NO_NODE, LLAMA_NOTE],
      has: { comfy: true, docker: true }, accel: "cuda", flaky: true,
      llama: { build: "Linux x64, CUDA 12", mb: 612 }, torch: "PyTorch for CUDA 12.8",
      svc: "systemd user unit", svcPath: "~/.config/systemd/user/frith-app.service", paths: LINUX_PATHS,
      ip: "192.168.1.40", ollamaTags: [],
      defaults: { model: "qwen4-35b-a3b", ctx: 64, parallel: 2, images: ["wai", "flux2"], comfy: "existing" },
    },
    amd: {
      name: "Workstation, Radeon AI PRO R9700, 32 GB RAM", os: "Ubuntu 24.04", osKind: "linux", host: "workstation",
      facts: [["System", "Ubuntu 24.04 LTS (x64)"], ["Processor", "Intel Core i7-12700K, 12 cores"], ["Memory", "32 GB RAM"],
        ["Graphics", "AMD Radeon AI PRO R9700, 32 GB (Vulkan)"], ["Free disk", "740 GB on /home"]],
      pools: [{ id: "vram", label: "GPU memory", gb: 32, sys: 0.8 }, { id: "ram", label: "System RAM", gb: 32, sys: 5 }], disk: 740,
      found: [{ ok: true, t: "Node.js 20.18", d: "Ready for Code mode" },
        { k: "rocm", t: "No ROCm", d: "Image generation on this GPU needs it", fixT: "ROCm 6.4", fixD: "Image generation can use the GPU" }, NO_DOCKER, LLAMA_NOTE],
      has: { node: true }, accel: "rocm",
      llama: { build: "Linux x64, Vulkan", mb: 41 }, torch: "PyTorch for ROCm 6.4",
      svc: "systemd user unit", svcPath: "~/.config/systemd/user/frith-app.service", paths: LINUX_PATHS,
      ip: "192.168.1.41", ollamaTags: [],
      defaults: { model: "qwen4-35b-a3b", ctx: 64, parallel: 2, images: ["wai"], comfy: "install" },
    },
    cpu: {
      name: "Mini PC, no GPU, 16 GB RAM", os: "Debian 12", osKind: "linux", host: "minipc",
      facts: [["System", "Debian 12 (x64)"], ["Processor", "Intel N100, 4 cores"], ["Memory", "16 GB RAM"],
        ["Graphics", "Integrated or none (models run on the processor)"], ["Free disk", "96 GB on /"]],
      pools: [{ id: "ram", label: "System RAM", gb: 16, sys: 4 }], disk: 96,
      found: [{ ok: false, t: "No GPU for models", d: "Models run on the processor" }, NO_NODE, NO_DOCKER, LLAMA_NOTE],
      has: {}, accel: "cpu",
      llama: { build: "Linux x64, CPU", mb: 28 }, torch: "PyTorch for CPU",
      svc: "systemd user unit", svcPath: "~/.config/systemd/user/frith-app.service", paths: LINUX_PATHS,
      ip: "192.168.1.52", ollamaTags: [],
      defaults: { model: "qwen3-8b", ctx: 16, parallel: 1, images: [], comfy: "install" },
    },
  };

  // Install help for anything the user installs themselves: steps per OS, then official docs.
  const HOWTO = {
    rocm: { title: "How to install ROCm", steps: { linux: [
      ["Follow AMD's guide for Radeon cards on Ubuntu 24.04. It installs the amdgpu driver and ROCm."],
      ["Let your account use the GPU:", "sudo usermod -aG render,video $USER"],
      ["Log out and back in, then check that ROCm sees the card:", "rocminfo | grep -i gfx"]] },
      links: [["https://rocm.docs.amd.com/projects/radeon-ryzen/en/latest/", "AMD: ROCm for Radeon and Ryzen"]] },
    node: { title: "How to install Node.js", steps: {
      mac: [["With Homebrew:", "brew install node"], ["No Homebrew? Download the installer directly from nodejs.org."]],
      windows: [["Download and run the LTS installer from nodejs.org."]],
      linux: [["Your distribution's Node.js is often too old. Install nvm for your account only:",
        "curl -o- https://raw.githubusercontent.com/nvm-sh/nvm/v0.40.3/install.sh | bash"], ["Open a new terminal, then:", "nvm install 22"]] },
      links: [["https://nodejs.org/en/download", "nodejs.org downloads"], ["https://github.com/nvm-sh/nvm", "nvm"]] },
    docker: { title: "How to install Docker", steps: {
      mac: [["Install Docker Desktop, open it once, and leave it running."]],
      windows: [["Install Docker Desktop for Windows, open it once, and leave it running."]],
      linux: [["Docker's install script sets up Docker Engine:", "curl -fsSL https://get.docker.com | sh"],
        ["Let your account run containers, then log out and back in:", "sudo usermod -aG docker $USER"]] },
      links: [["https://docs.docker.com/engine/install/", "Docker Engine install guide"], ["https://www.docker.com/products/docker-desktop/", "Docker Desktop"]] },
    tailscale: { title: "How to install Tailscale", steps: {
      mac: [["Install the Tailscale app and sign in."]],
      windows: [["Install Tailscale for Windows and sign in."]],
      linux: [["Install it:", "curl -fsSL https://tailscale.com/install.sh | sh"], ["Sign in to your tailnet:", "sudo tailscale up"]] },
      links: [["https://tailscale.com/download", "Tailscale downloads"]] },
    cloudflare: { title: "How to set up Cloudflare Tunnel and Access", steps: { any: [
      ["Create a tunnel and route a hostname, such as chat.example.com, to http://127.0.0.1:8090."],
      ["Add a self-hosted Access application for that hostname, with a policy listing who may sign in."],
      ["Copy your team domain and the application's AUD tag into the fields above."]] },
      links: [["https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/get-started/create-remote-tunnel/", "Create a tunnel"],
        ["https://developers.cloudflare.com/cloudflare-one/access-controls/applications/http-apps/self-hosted-public-app/", "Add an Access application"]] },
    drawthings: { title: "Installing draw-things-cli by hand", steps: { mac: [
      ["Download the release build (v26.1128 or newer) into ~/.local/bin:",
        "mkdir -p ~/.local/bin && curl -fL -o ~/.local/bin/draw-things-cli https://github.com/drawthingsai/draw-things-community/releases/download/v26.1128.0/draw-things-cli"],
      ["Make it runnable, then check it starts:", "chmod +x ~/.local/bin/draw-things-cli && ~/.local/bin/draw-things-cli --version"]] },
      links: [["https://github.com/drawthingsai/draw-things-community/releases", "draw-things-cli releases"], ["https://drawthings.ai", "Draw Things"]] },
    hf: { title: "How to get a Hugging Face token", steps: { any: [
      ["Sign in to Hugging Face, open each model's page (the license links above) and accept its license."],
      ["Create an access token of type Read, and paste it here."]] },
      links: [["https://huggingface.co/settings/tokens", "Hugging Face access tokens"]] },
    brave: { title: "How to get a Brave Search API key", steps: { any: [
      ["Sign up for the Brave Search API. The free plan is enough for a household."], ["Create a key in the dashboard and paste it here."]] },
      links: [["https://brave.com/search/api/", "Brave Search API"]] },
    searxng: { title: "Running SearXNG yourself", steps: { any: [
      ["Run it with Docker, and turn on JSON results in its settings.yml (search: formats: [html, json]). Then enter its address here."]] },
      links: [["https://docs.searxng.org/admin/installation-docker.html", "SearXNG Docker install"]] },
    comfy: { title: "Installing ComfyUI by hand", steps: { any: [
      ["Clone ComfyUI, make a Python environment in its folder, and install PyTorch for your GPU, then ComfyUI's requirements. Point setup at that folder."]] },
      links: [["https://docs.comfy.org/installation/manual_install", "ComfyUI manual install"], ["https://github.com/Comfy-Org/ComfyUI", "ComfyUI on GitHub"]] },
  };

  let CHAT_MODELS = [
    { id: "qwen4-35b-a3b", name: "Qwen4 35B-A3B", repo: "Qwen/Qwen4-35B-A3B-GGUF", params: 35, moe: true, vision: true, lora: true, kvKB: 48,
      desc: "A mixture of experts, so it's quick for its size. Reads images and has an Unfiltered adapter." },
    { id: "qwen3-30b-a3b", name: "Qwen3 30B-A3B", repo: "Qwen/Qwen3-30B-A3B-GGUF", params: 30.5, moe: true, kvKB: 48,
      desc: "A mixture of experts too. Text only." },
    { id: "gemma3-27b", name: "Gemma 3 27B", repo: "unsloth/gemma-3-27b-it-GGUF", params: 27, vision: true, kvKB: 110,
      desc: "Dense and reads images. Slower than a mixture of experts of the same size." },
    { id: "qwen3-8b", name: "Qwen3 8B", repo: "Qwen/Qwen3-8B-GGUF", params: 8.2, kvKB: 72,
      desc: "Small and quick. The pick for a processor or a small GPU." },
    { id: "qwen3-4b", name: "Qwen3 4B", repo: "Qwen/Qwen3-4B-GGUF", params: 4.0, kvKB: 56,
      desc: "Lightweight and fast. Fits easily on 8 GB laptops and mini PCs." },
  ];
  let QUANTS = [
    { q: "Q8_0", bpw: 8.5, qual: "Same as the original" }, { q: "Q6_K", bpw: 6.6, qual: "No difference you'd notice" },
    { q: "Q5_K_M", bpw: 5.7, qual: "Very close" }, { q: "Q4_K_M", bpw: 4.85, qual: "Close, the usual choice" },
    { q: "Q3_K_M", bpw: 3.9, qual: "Noticeably weaker" }, { q: "IQ2_M", bpw: 2.7, qual: "Last resort" },
  ];
  let CTX = [16, 32, 64, 128, 256, 512];
  let IMAGE_MODELS = [
    { id: "wai", name: "WAI-Illustrious v17", base: "SDXL", desc: "Anime and illustration. Prompted with Danbooru tags.",
      variants: { mac: { engine: "drawthings", label: "Draw Things, fp16", dl: 6.8, peak: 2.5 }, cuda: { engine: "comfy", label: "ComfyUI, fp16", dl: 6.9, peak: 8.5 },
        rocm: { engine: "comfy", label: "ComfyUI, fp16", dl: 6.9, peak: 8.5 }, cpu: { engine: "comfy", label: "ComfyUI on the processor", dl: 6.9, peak: 9, slow: true } } },
    { id: "flux2", name: "FLUX.2 klein 9B", base: "FLUX.2", gated: true, page: "https://huggingface.co/black-forest-labs/FLUX.2-klein-9B",
      license: "FLUX Non-Commercial License", terms: "It doesn't allow commercial use.",
      desc: "Photos, illustration and lettering. Prompted in plain sentences.",
      variants: { mac: { engine: "drawthings", label: "Draw Things, 6-bit", dl: 15.8, peak: 10 }, cuda: { engine: "comfy", label: "ComfyUI, fp8", dl: 12.1, peak: 12.5 },
        rocm: { engine: "comfy", label: "ComfyUI, fp8", dl: 12.1, peak: 12.5 } }, none: "Too slow without a GPU." },
    { id: "krea2", name: "Krea 2 Turbo", base: "Krea 2", gated: true, page: "https://huggingface.co/krea/Krea-2-Turbo",
      license: "Krea 2 Community License", terms: "It makes whoever runs it responsible for filtering content.",
      desc: "Photoreal people and scenes. Prompted in plain sentences.",
      variants: { mac: { engine: "drawthings", label: "Draw Things, 4-bit", dl: 12.4, peak: 2 } }, none: "Runs on Apple Silicon only, for now." },
  ];

  const STEPS = [
    { id: "machine", title: "This computer" }, { id: "access", title: "Who can use it" }, { id: "chat", title: "Chat model" },
    { id: "images", title: "Images" }, { id: "extras", title: "Extras" }, { id: "review", title: "Review and install" }, { id: "done", title: "Done" },
  ];

  // ------------------------------------------------------------------ mode & state
  let LIVE = false;
  let EMBEDDED = false;
  let LIVE_EXPRESS = null;
  let LIVE_EXPRESS_OLLAMA = null;
  let SSE = null;
  let S;
  const M = () => MACHINES[S.machine];

  function fresh(machine) {
    const mc = MACHINES[machine], d = mc.defaults;
    const oTags = mc.ollamaTags || [];
    S = {
      machine, step: 0, maxStep: 0, fixed: new Set(), checking: "", openHowto: new Set(), reveal: null,
      access: "local", cfDomain: "", cfAud: "", cfAdmin: "", cfTested: false, cfMsg: "", cfErr: "",
      backend: "managed", model: d.model, quant: null, quantTouched: false, ctx: d.ctx, parallel: d.parallel, vision: true, lora: false,
      customRepo: "", customTested: false, customMsg: "", customErr: "", customModel: null,
      ollamaTag: oTags[0]?.tag || "", serverUrl: "", serverKey: "", serverModel: "", serverTested: false, serverMsg: "", serverErr: "",
      wantImages: d.images.length > 0, images: new Set(d.images), comfy: mc.accel === "rocm" && !mc.has.rocm ? "" : d.comfy,
      dt: mc.has.drawthings ? "existing" : "install", dtPath: mc.details?.drawthings_bin || "", dtPathTested: false, dtMsg: "", dtErr: "", dtLoras: false,
      comfyDir: mc.details?.comfy_dir || "", comfyDirTested: false, comfyDirMsg: "", comfyDirErr: "",
      comfyUrl: "", comfyTested: false, comfyMsg: "", comfyErr: "", licenses: new Set(), hfToken: "",
      code: false, search: "builtin", searchTouched: false, braveKey: "", searxUrl: "", api: false, autostart: true,
      install: null, accessUrl: "http://127.0.0.1:8090", installErr: "",
    };
    S.quant = recommend();
  }

  function applyChoices(c) {
    if (!c || typeof c !== "object") return;
    const keys = ["access", "cfDomain", "cfAud", "cfAdmin", "backend", "model", "quant", "ctx", "parallel", "vision", "lora",
      "ollamaTag", "serverUrl", "serverKey", "serverModel", "wantImages", "comfy", "dt", "dtPath", "dtLoras",
      "comfyDir", "comfyUrl", "hfToken", "code", "search", "braveKey", "searxUrl", "api", "autostart"];
    for (const k of keys) {
      if (k in c && c[k] !== undefined) S[k] = c[k];
    }
    if (Array.isArray(c.images)) S.images = new Set(c.images);
    if (Array.isArray(c.licenses)) S.licenses = new Set(c.licenses);
    if (!S.quant) S.quant = recommend();
  }

  function exportChoices() {
    return {
      access: S.access, cfDomain: S.cfDomain, cfAud: S.cfAud, cfAdmin: S.cfAdmin,
      backend: S.backend, model: S.model, quant: S.quant, ctx: S.ctx, parallel: S.parallel,
      vision: S.vision, lora: S.lora, customModel: S.customModel,
      ollamaTag: S.ollamaTag, serverUrl: S.serverUrl, serverKey: S.serverKey, serverModel: S.serverModel,
      wantImages: S.wantImages, images: Array.from(S.images), comfy: S.comfy,
      dt: S.dt, dtPath: S.dtPath, dtLoras: S.dtLoras,
      comfyDir: S.comfyDir, comfyUrl: S.comfyUrl, hfToken: S.hfToken, licenses: Array.from(S.licenses),
      code: S.code, search: S.search, braveKey: S.braveKey, searxUrl: S.searxUrl,
      api: S.api, autostart: S.autostart,
    };
  }

  // ------------------------------------------------------------------ memory fit
  const chatModel = () => {
    if (S.model === "custom" && S.customModel) return S.customModel;
    return CHAT_MODELS.find((m) => m.id === S.model) || CHAT_MODELS[0];
  };
  const ollamaTags = () => M().ollamaTags || [];
  const has = (k) => !!M().has[k] || S.fixed.has(k);
  const hasRocm = () => M().accel !== "rocm" || has("rocm");
  const variant = (im) => (im.variants || im.v || {})[M().accel] || null;
  const selectedImages = () => (S.wantImages ? IMAGE_MODELS.filter((im) => S.images.has(im.id) && variant(im)) : []);
  const usesComfy = () => selectedImages().some((im) => variant(im).engine === "comfy");
  const usesDt = () => selectedImages().some((im) => variant(im).engine === "drawthings");
  const needsHf = (im) => im.gated && variant(im).engine !== "drawthings";
  const imagePeak = () => Math.max(0, ...selectedImages().map((im) => variant(im).peak));
  const loraOn = () => S.backend === "managed" && S.lora && chatModel().lora;

  function llmParts(q) {
    const m = chatModel(), Q = QUANTS.find((x) => x.q === q) || QUANTS[3];
    let file = (m.files && m.files[q]?.gb) ? m.files[q].gb : (m.params * Q.bpw / 8);
    let w = file;
    if (S.vision && m.vision) w += 0.9;
    if (S.lora && m.lora) w += 0.35;
    return { w, file, ctx: S.ctx * S.parallel * (m.kvKB || 64) / 1024 + 1.2 };
  }

  function layout(q = S.quant, withImages = true) {
    const pools = M().pools.map((p) => ({ ...p, segs: [{ k: "sys", gb: p.sys }], used: p.sys }));
    const add = (p, k, gb) => { if (p && gb > 0) { p.segs.push({ k, gb }); p.used += gb; } };
    const gpu = pools.find((p) => p.id === "vram"), ram = pools.find((p) => p.id === "ram");
    const main = pools.find((p) => p.id === "main") || (!gpu ? ram : null);
    let mode = "ok", imgWhere = null;
    if (S.backend === "managed") {
      const { w, ctx } = llmParts(q);
      if (main) { add(main, "weights", w); add(main, "kv", ctx); }
      else if (w + ctx <= gpu.gb - gpu.sys) { add(gpu, "weights", w); add(gpu, "kv", ctx); }
      else {
        const onGpu = chatModel().moe ? w * 0.12 : Math.max(0, gpu.gb - gpu.sys - ctx - 1);
        add(gpu, "weights", onGpu); add(gpu, "kv", ctx); add(ram, "weights", Math.max(0, w - onGpu));
        mode = chatModel().moe ? "offload" : "slow";
      }
    } else if (S.backend === "ollama") {
      const t = ollamaTags().find((x) => x.tag === S.ollamaTag) || { gb: 8 };
      add(main || gpu || ram, "weights", t.gb || 8); add(main || gpu || ram, "kv", 2.5);
    }
    const ip = withImages ? imagePeak() : 0;
    if (ip) {
      if (main) add(main, "img", ip);
      else if (gpu && gpu.gb - gpu.used >= ip) { add(gpu, "img", ip); imgWhere = "gpu"; }
      else { add(ram, "img", ip); imgWhere = "ram"; }
    }
    for (const p of pools) {
      p.free = p.gb - p.used;
      p.state = p.free < 0 ? "no" : p.free < Math.max(1.5, p.gb * 0.1) ? "tight" : "ok";
    }
    return { pools, mode, imgWhere };
  }

  function fitOf(q) {
    const shared = !M().pools.some((p) => p.id === "vram");
    const L = layout(q, shared);
    if (L.pools.some((p) => p.state === "no")) return "no";
    if (L.mode !== "ok") return L.mode;
    return L.pools.some((p) => p.state === "tight") ? "tight" : "ok";
  }
  const FIT_LABEL = { ok: "Fits", tight: "Tight", offload: "Experts in RAM", slow: "Partly on the processor", no: "Too big" };
  const FIT_TAG = { ok: "ok", tight: "signal", offload: "signal", slow: "signal", no: "danger" };

  function recommend() {
    const st = Object.fromEntries(QUANTS.map((x) => [x.q, fitOf(x.q)]));
    const good = QUANTS.slice(0, 4).map((x) => x.q), low = QUANTS.slice(4).map((x) => x.q);
    return good.find((q) => st[q] === "ok") || good.find((q) => st[q] === "tight")
      || ["Q5_K_M", "Q4_K_M"].find((q) => st[q] === "offload")
      || low.find((q) => st[q] === "ok" || st[q] === "tight")
      || good.slice().reverse().find((q) => st[q] !== "no") || QUANTS[QUANTS.length - 1].q;
  }
  function refit() { if (!S.quantTouched) S.quant = recommend(); }

  function withState(patch, fn) {
    const saved = {};
    for (const k of Object.keys(patch).concat("quant")) saved[k] = S[k];
    Object.assign(S, patch);
    S.quant = patch.quant || recommend();
    try { return fn(); } finally { Object.assign(S, saved); }
  }
  function rangePlans() {
    const d = M().defaults;
    const low = withState({ backend: "managed", model: "qwen3-4b", quant: "Q4_K_M", ctx: 16, parallel: 1, vision: false, lora: false, wantImages: false, code: false },
      () => ({ L: layout(), dl: downloadGb() }));
    const high = withState({ backend: "managed", model: d.model, ctx: d.ctx, parallel: d.parallel, vision: true, lora: false,
      wantImages: d.images.length > 0, images: new Set(d.images) }, () => ({ L: layout(), dl: downloadGb() }));
    return { low, high };
  }
  const exact = () => S.maxStep >= 2;

  // ------------------------------------------------------------------ what Install will do
  function actions() {
    const mc = M(), a = [];
    if (S.backend === "managed") {
      const m = chatModel(), p = llmParts(S.quant);
      a.push({ id: "llama", what: "Download llama.cpp", detail: `${mc.llama.build} build from ggml-org/llama.cpp`, gb: mc.llama.mb / 1024 });
      a.push({ id: "model", what: `Download ${m.name}, ${S.quant}`, detail: `From ${m.repo} on Hugging Face`, gb: p.file });
      if (S.vision && m.vision) a.push({ id: "mmproj", what: "Download the image reader", detail: "mmproj GGUF, lets the model see pictures you upload", gb: 0.9 });
      if (S.lora && m.lora) a.push({ id: "lora", what: "Download the Unfiltered adapter", detail: "Loaded switched off; profiles turn it on per chat", gb: 0.35 });
      a.push({ id: "key", what: "Create a local model key", detail: "Generated on this computer and kept in ~/.config/frith/api-key" });
    } else if (S.backend === "ollama") {
      a.push({ id: "ollama", what: "Connect to Ollama", detail: `Model ${S.ollamaTag} on http://127.0.0.1:11434` });
    } else {
      a.push({ id: "server", what: "Connect to your model server", detail: S.serverUrl || "http://127.0.0.1:8080" });
    }
    if (usesComfy()) {
      if (S.comfy === "install") a.push({ id: "comfy", what: "Install ComfyUI", detail: `In ~/ComfyUI with its own Python environment and ${mc.torch}`, gb: 4.6 });
      else if (S.comfy === "existing") a.push({ id: "comfy", what: "Connect to your ComfyUI", detail: "Port 8188, sharing ~/ComfyUI-Shared/models" });
      else if (S.comfy === "folder") a.push({ id: "comfy", what: "Use your ComfyUI folder", detail: `${S.comfyDir}: Frith shares its models folder` });
      else a.push({ id: "comfy", what: "Connect to ComfyUI", detail: S.comfyUrl });
    }
    if (usesDt()) {
      if (S.dt === "install") a.push({ id: "dt", what: "Install draw-things-cli", detail: "v26.1128.0 from GitHub releases into ~/.local/bin", gb: 0.28 });
      else a.push({ id: "dt", what: "Use your draw-things-cli", detail: S.dt === "path" ? S.dtPath : (mc.details?.drawthings_bin || "~/.local/bin/draw-things-cli") });
    }
    for (const im of selectedImages()) {
      const v = variant(im);
      if (v.engine === "drawthings" && v.dt_manual) {
        a.push({ id: "img-" + im.id, what: `Note ${im.name} for Draw Things`, detail: "Import once in the Draw Things app (epsilon prediction) or use ComfyUI" });
      } else {
        a.push({ id: "img-" + im.id, what: `Download ${im.name}`, detail: v.engine === "drawthings" ? `${v.label}, via draw-things-cli models ensure` : v.label, gb: v.engine === "drawthings" ? v.dl : 0 });
      }
    }
    if (S.code) a.push({ id: "code", what: "Install Qwen Code", detail: "Into ~/.local/share/qwen-code, pointed at your model", gb: 0.25 });
    if (S.search === "searxng" && has("docker") && !S.searxUrl) a.push({ id: "searx", what: "Run SearXNG in Docker", detail: "Port 8888 on 127.0.0.1, JSON results enabled", gb: 0.2 });
    if (S.api) a.push({ id: "api", what: "Turn on the model API proxy", detail: "Port 8081, with per-account keys from Settings" });
    if (S.access === "cloudflare") a.push({ id: "cf", what: "Enable Cloudflare Access verification", detail: S.cfDomain });
    if (S.access === "tailscale") a.push({ id: "ts", what: "Turn on tailscale serve", detail: `HTTPS at https://${mc.tailscaleDns || mc.host + ".tailnet.ts.net"}` });
    a.push({ id: "save", what: "Save your Frith configuration", detail: "~/.config/frith/webui.json and stack.json" });
    if (S.autostart) a.push({ id: "svc", what: `Set up ${mc.svc}`, detail: `${mc.svcPath}, so Frith starts with your computer` });
    else a.push({ id: "svc", what: "Start Frith in the background", detail: "Run frith start or frith stop anytime" });
    a.push({ id: "start", what: "Start everything and verify it answers", detail: "Checks Frith on http://127.0.0.1:8090" });
    return a;
  }
  const downloadGb = () => actions().reduce((s, x) => s + (x.gb || 0), 0);

  // Express summary helper (matches setup_plan.express_choices)
  function expressSummary() {
    if (LIVE && LIVE_EXPRESS) {
      const c = LIVE_EXPRESS.choices, p = LIVE_EXPRESS.plan;
      const m = CHAT_MODELS.find((x) => x.id === c.model) || CHAT_MODELS[0];
      return {
        modelLabel: `${m.name} (${c.quant})`,
        gb: p.total_gb,
        choices: c,
        ollama: LIVE_EXPRESS_OLLAMA,
      };
    }
    const mc = M(), d = mc.defaults;
    const m = CHAT_MODELS.find((x) => x.id === d.model) || CHAT_MODELS[0];
    const q = withState({ backend: "managed", model: d.model, ctx: d.ctx, parallel: d.parallel, vision: !!m.vision, lora: false, wantImages: false }, () => recommend());
    const gb = withState({ backend: "managed", model: d.model, quant: q, ctx: d.ctx, parallel: d.parallel, vision: !!m.vision, lora: false, wantImages: false, code: false, search: "builtin", access: "local", autostart: true }, () => downloadGb());
    const oTags = ollamaTags();
    return {
      modelLabel: `${m.name} (${q})`,
      gb,
      choices: {
        access: "local", backend: "managed", model: d.model, quant: q, ctx: d.ctx, parallel: d.parallel,
        vision: !!m.vision, lora: false, wantImages: false, images: [], code: false, search: "builtin", api: false, autostart: true,
      },
      ollama: oTags.length ? {
        choices: { access: "local", backend: "ollama", ollamaTag: oTags[0].tag, wantImages: false, images: [], code: false, search: "builtin", api: false, autostart: true },
        plan: { total_gb: 0, model_name: oTags[0].tag },
      } : null,
    };
  }

  // ------------------------------------------------------------------ building blocks
  const choice = (name, value, title, desc, { checked, disabled, tag, tagCls, type = "radio", more = "", why = "" } = {}) => `
    <div class="choice${type === "checkbox" ? " multi" : ""}"><label class="choice-main">
      <input class="mk" type="${type}" name="${name}" value="${esc(value)}" ${checked ? "checked" : ""} ${disabled ? "disabled" : ""} data-k="${name}">
      <span class="choice-title">${title}</span>
      ${tag ? `<span class="choice-tag"><span class="tag ${tagCls || ""}">${tag}</span></span>` : ""}
      ${desc ? `<span class="choice-desc">${desc}</span>` : ""}
      </label>${why ? `<p class="why">${ico("alert")}<span>${why}</span></p>` : ""}
      ${more ? `<div class="choice-more">${more}</div>` : ""}
    </div>`;
  const field = (k, label, { type = "text", hint = "", ph = "", value = "" } = {}) => `
    <label class="field"><span class="field-label">${label}</span>
      <input type="${type}" id="f-${k}" data-text="${k}" placeholder="${esc(ph)}" value="${esc(value)}" autocomplete="off" spellcheck="false">
      ${hint ? `<span class="field-hint">${hint}</span>` : ""}</label>`;
  const sw = (k, title, desc, { disabled, why, more = "" } = {}) => `
    <div class="switch-block"><label class="switch-row"><span class="switch-text"><span class="switch-title">${title}</span><span class="switch-desc">${desc}</span>${why ? `<span class="why">${ico("alert")}<span>${why}</span></span>` : ""}</span>
      <input type="checkbox" class="switch" data-k="${k}" ${S[k] ? "checked" : ""} ${disabled ? "disabled" : ""}></label>${more ? `<div class="switch-more">${more}</div>` : ""}</div>`;
  const head = (title, lead, dim = "") => `<header class="step-head"><h2 class="display">${title}${dim ? ` <span class="dim">${dim}</span>` : ""}</h2><p class="lead">${lead}</p></header>`;
  const recheck = (k, label = "Check again") => `<button type="button" class="btn small" data-act="recheck" data-what="${k}" ${S.checking === k ? 'aria-busy="true"' : ""}>${
    S.checking === k ? '<span class="door sm live" aria-hidden="true"></span><span class="live-text">Checking</span>' : ico("retry") + " " + label}</button>`;
  const ok = (text) => `<span class="inline-ok">${ico("check")} ${esc(text)}</span>`;
  const errMsg = (text) => `<span class="inline-err">${ico("fail")} ${esc(text)}</span>`;

  function howto(key, { open, after = "" } = {}) {
    const h = HOWTO[key], os = M().osKind;
    const steps = h.steps[os] || h.steps.any || h.steps.linux || [];
    const isOpen = open || S.openHowto.has(key);
    return `<details class="howto" data-howto="${key}" ${isOpen ? "open" : ""}><summary>${h.title}</summary><div class="howto-body">
      <ol>${steps.map(([text, cmd]) => `<li>${text}${cmd ? `<div class="cmd copy-row"><code class="copy-value">${esc(cmd)}</code><button type="button" class="btn small copy" data-copy="${esc(cmd)}">Copy</button></div>` : ""}</li>`).join("")}</ol>
      <p class="howto-links">${h.links.map(([href, label]) => ext(href, label)).join("")}</p>${after}</div></details>`;
  }

  // ------------------------------------------------------------------ step views
  const VIEWS = {
    machine() {
      const mc = M();
      const ex = expressSummary();
      const ollamaBtn = ex.ollama
        ? `<button type="button" class="btn" data-act="express-ollama">Use Ollama (${esc(ex.ollama.choices.ollamaTag)}, 0 GB)</button>`
        : "";
      const expressCard = `<section class="express" aria-label="Express one-click setup">
        <div class="express-head">
          <h3 class="express-title">One-click Express Setup</h3>
          <span class="tag accent">Recommended</span>
        </div>
        <p class="express-desc">Installs <b>${esc(ex.modelLabel)}</b>, llama.cpp, and built-in web search for this computer (${fmt(ex.gb)} download). You can add images, Code mode, or remote access anytime later.</p>
        <div class="express-actions">
          <button type="button" class="btn-primary" data-act="express">Install now (1 click)</button>
          ${ollamaBtn}
          <button type="button" class="btn-quiet" data-goto="1">Customize step by step</button>
        </div>
      </section>`;
      const warn = mc.accel === "rocm" && !hasRocm()
        ? `<div class="notice">${ico("alert")}<div><p><b>ROCm isn't installed.</b> Chat doesn't need it: llama.cpp runs on Vulkan. Image generation through ComfyUI does.</p>
            <p class="muted">Setup never installs drivers or runs sudo, so this one is yours to do. You can also skip it and turn images off.</p>
            ${howto("rocm", { open: true, after: `<p>${recheck("rocm")}</p>` })}</div></div>`
        : mc.accel === "rocm" ? `<div class="notice ok">${ico("found")}<div><p><b>ROCm found.</b> Image generation can use the GPU.</p></div></div>`
          : mc.accel === "cpu" ? `<div class="notice">${ico("alert")}<div><p><b>No GPU found.</b> Small models still answer at a few words a second.
            Images are off by default here, because one picture would take many minutes.</p></div></div>` : "";
      return head("Let's set up", "Here's what setup found on this computer. Nothing has been installed or changed yet.", "this computer") + expressCard + warn + `
        <section class="group"><h3 class="group-title">Hardware</h3><dl class="facts">${mc.facts.map(([k, v]) => `<div class="kv"><dt>${esc(k)}</dt><dd>${esc(v)}</dd></div>`).join("")}</dl></section>
        <section class="group"><h3 class="group-title">Already here</h3><ul class="found">${mc.found.map((f) => {
          const fixed = f.k && has(f.k), isOk = f.ok || fixed;
          const help = f.k && !fixed && f.k !== "rocm" && HOWTO[f.k] ? howto(f.k, { after: `<p>${recheck(f.k)}</p>` }) : "";
          return `<li class="${isOk ? "is-found" : "missing"}"><span class="found-ico">${ico(isOk ? "found" : "missing")}</span>
            <span class="found-text"><span class="found-title">${esc(fixed && f.fixT ? f.fixT : f.t)}</span><small>${esc(fixed && f.fixD ? f.fixD : f.d)}</small>${help}</span>
            <span class="found-state">${isOk ? "Found" : "Not found"}</span></li>`;
        }).join("")}</ul></section>`;
    },

    access() {
      const mc = M();
      const tsDns = mc.tailscaleDns || `${mc.host}.your-tailnet.ts.net`;
      const cfMore = `<div class="field-row">${field("cfDomain", "Team domain", { value: S.cfDomain, ph: "yourteam.cloudflareaccess.com" })}</div>
        <div class="field-row">${field("cfAud", "Application audience (AUD) tag", { value: S.cfAud, ph: "64 hex characters" })}
        <button type="button" class="btn-quiet" data-act="cftest">Test</button></div>
        <div class="field-row">${field("cfAdmin", "Admin email (optional)", { value: S.cfAdmin, ph: "you@example.com" })}</div>
        ${S.cfTested ? ok(S.cfMsg || "Cloudflare answered and the tag matches") : S.cfErr ? errMsg(S.cfErr) : ""}${howto("cloudflare")}`;
      const tsMore = has("tailscale")
        ? `<p class="field-hint">Setup turns on <code>tailscale serve</code>, so your devices open <code>https://${esc(tsDns)}</code> with automatic HTTPS (supports mobile PWA &amp; push notifications).</p>`
        : `<p class="why">${ico("alert")}<span>Tailscale isn't signed in on this computer yet.</span></p>${howto("tailscale", { open: true, after: `<p>${recheck("tailscale")}</p>` })}`;
      return head("Who can use it", "Pick who can open Frith. Everything stays private on your own hardware. You can change this later.") + `
        <fieldset class="group"><legend class="sr-only">Access</legend><div class="choices">
          ${choice("access", "local", "Only this computer", `Open it at <code>http://127.0.0.1:8090</code>. Nobody else can reach it, so there's no sign-in needed.`, { checked: S.access === "local", tag: "Simplest", tagCls: "accent" })}
          ${choice("access", "tailscale", "My Tailscale network (phones &amp; laptops)", "Private HTTPS across your devices, at home or away, with automatic app install and notifications.", { checked: S.access === "tailscale", tag: has("tailscale") ? "Found" : "", tagCls: "ok", more: S.access === "tailscale" ? tsMore : "" })}
          ${choice("access", "cloudflare", "Anywhere, through Cloudflare Access", "A Cloudflare Tunnel brings invited people in, and Access signs them in with their email.", { checked: S.access === "cloudflare", more: S.access === "cloudflare" ? cfMore : "" })}
        </div></fieldset>`;
    },

    chat() {
      const mc = M(), m = chatModel(), oTags = ollamaTags();
      const backends = `<fieldset class="group"><legend class="group-title">Where it runs</legend><div class="choices">
        ${choice("backend", "managed", "Download llama.cpp for me", `The ${esc(mc.llama.build)} build, ${mc.llama.mb} MB. Frith starts and stops it automatically.`, { checked: S.backend === "managed", tag: "Recommended", tagCls: "accent" })}
        ${mc.has.ollama && oTags.length ? choice("backend", "ollama", "Use Ollama", "Use a model Ollama already has pulled — instant setup, zero extra download.", { checked: S.backend === "ollama", tag: "Found", tagCls: "ok" }) : ""}
        ${choice("backend", "server", "Use a model server I already run", "llama-server, LM Studio, vLLM, or anything with an OpenAI-style API.", {
          checked: S.backend === "server",
          more: S.backend === "server" ? `<div class="field-row">${field("serverUrl", "Address", { value: S.serverUrl, ph: "http://127.0.0.1:8080" })}${field("serverKey", "API key, if it needs one", { type: "password", value: S.serverKey })}
            <button type="button" class="btn-quiet" data-act="servertest">Test</button></div>
            ${S.serverTested ? ok(S.serverMsg || "Connected") : S.serverErr ? errMsg(S.serverErr) : ""}` : "" })}
      </div></fieldset>`;
      const lead = "The model that answers in chats, writes image prompts and drives Code mode.";
      if (S.backend === "ollama") {
        return head("Chat model", lead) + backends + `
          <fieldset class="group"><legend class="group-title">Model</legend><div class="choices">${oTags.map((t) =>
            choice("ollamaTag", t.tag, esc(t.tag), `${fmt(t.gb || 8)} on disk. Ollama manages its own memory; the plan shows an estimate.`, { checked: S.ollamaTag === t.tag })).join("")}</div></fieldset>`;
      }
      if (S.backend === "server") return head("Chat model", lead) + backends + `<p class="group-hint">Your server's memory isn't counted in the plan, because setup can't see what it has loaded.</p>`;
      const rec = recommend();
      const rows = QUANTS.map((x) => {
        const f = fitOf(x.q), size = llmParts(x.q).file;
        return `<label class="qrow fit-${f}" data-quant="${x.q}">
          <input class="mk" type="radio" name="quant" value="${x.q}" ${x.q === S.quant ? "checked" : ""} data-k="quant">
          <span class="q">${x.q}${x.q === rec ? ' <span class="tag accent">Recommended</span>' : ""}</span>
          <span class="qual">${esc(x.qual)}</span><span class="size num">${fmt(size)}</span>
          <span class="fit"><span class="tag ${FIT_TAG[f]}">${FIT_LABEL[f]}</span></span></label>`;
      }).join("");
      const ctxLabel = (k) => (k >= 1000 ? k / 1024 + "M" : k + "K");
      const kv = llmParts(S.quant).ctx;
      const customMore = S.model === "custom" ? `<div class="field-row">${field("customRepo", "Hugging Face GGUF repository", { value: S.customRepo, ph: "Qwen/Qwen3-14B-GGUF" })}
        <button type="button" class="btn-quiet" data-act="hftest">Check</button></div>
        ${S.customTested ? ok(S.customMsg) : S.customErr ? errMsg(S.customErr) : ""}` : "";
      return head("Chat model", lead + " The memory plan shows what fits.") + backends + `
        <fieldset class="group"><legend class="group-title">Model</legend><div class="choices">
          ${CHAT_MODELS.map((x) => choice("model", x.id, esc(x.name), esc(x.desc), { checked: S.model === x.id, tag: x.id === mc.defaults.model ? "Recommended" : "", tagCls: "accent" })).join("")}
          ${choice("model", "custom", "Another model from Hugging Face", "Paste any GGUF repository. Setup reads its files and sizes before anything downloads.", { checked: S.model === "custom", disabled: !LIVE, why: LIVE ? "" : "Available in live setup.", more: customMore })}
        </div></fieldset>
        <section class="group"><h3 class="group-title">Quantization</h3>
          <p class="group-hint">Smaller files fit in less memory and answer faster, and lose a little quality. Sizes are for ${esc(m.name)}.</p>
          <div class="quants" role="radiogroup" aria-label="Quantization">
            <div class="qhead" aria-hidden="true"><span></span><span>Quantization</span><span class="qual">Quality</span><span class="size">File</span><span>On this computer</span></div>
            ${rows}</div>
        </section>
        <section class="group"><h3 class="group-title">Context</h3>
          <p class="group-hint">How much text one chat can hold: messages, attachments and web pages it read. Each chat at once needs its own.</p>
          <div class="segmented" role="radiogroup" aria-label="Context per chat">${CTX.map((k) =>
            `<label><input type="radio" name="ctx" value="${k}" data-k="ctx" ${S.ctx === k ? "checked" : ""}><span>${ctxLabel(k)}</span></label>`).join("")}</div>
          <p class="seg-note">${ctxLabel(S.ctx)} tokens, about ${Math.round(S.ctx * 0.75)}K words per chat.</p>
          <div class="segmented seg-2" role="radiogroup" aria-label="Chats at once">${[1, 2, 4].map((n) =>
            `<label><input type="radio" name="parallel" value="${n}" data-k="parallel" ${S.parallel === n ? "checked" : ""}><span>${n} ${n === 1 ? "chat" : "chats"} at once</span></label>`).join("")}</div>
          <p class="seg-note">Context and working memory: ${fmt(kv)}. More chats wait their turn.</p>
        </section>
        <section class="group"><h3 class="group-title">Options</h3><div class="panel">
          ${sw("vision", "Read images and video", "Adds the image reader, ~0.9 GB.", { disabled: !m.vision, why: m.vision ? "" : `${esc(m.name)} reads text only.` })}
          ${sw("lora", "Unfiltered adapter", "Adds a switch to profiles that turns it on per chat.", { disabled: !m.lora, why: m.lora ? "" : `There's no built-in adapter for ${esc(m.name)}.` })}
        </div></section>`;
    },

    images() {
      const mc = M();
      const ask = `<fieldset class="group"><legend class="group-title">Set up image generation?</legend><div class="choices">
        ${choice("wantImages", "yes", "Yes, set it up", "Draw in the Image tab, and let the chat model make pictures when you ask.", {
          checked: S.wantImages, why: mc.accel === "cpu" ? "Without a GPU, one picture takes several minutes." : "" })}
        ${choice("wantImages", "no", "Not now", "Skip it for now. You can add images anytime later by running frith setup.", { checked: !S.wantImages })}
      </div></fieldset>`;
      if (!S.wantImages) return head("Images", "Make pictures from a description, on this computer.") + ask;

      const models = IMAGE_MODELS.map((im) => {
        const v = variant(im), on = S.images.has(im.id) && !!v;
        const lic = v && im.license && on
          ? `<label class="license${S.reveal === im.id ? " swing" : ""}"><input class="mk" type="checkbox" data-lic="${im.id}" ${S.licenses.has(im.id) ? "checked" : ""}>
             <span>I accept the ${ext(im.page, im.license)}. ${esc(im.terms)}</span></label>` : "";
        return choice("img", im.id, esc(im.name), `${esc(im.desc)}${v ? `<span class="meta num">${esc(v.label)} · ${fmt(v.dl)} download · up to ${fmt(v.peak)} while it draws</span>` : ""}`,
          { type: "checkbox", checked: on, disabled: !v, tag: im.base, why: !v ? im.none : v.slow ? "Takes several minutes per picture without a GPU." : "", more: lic });
      }).join("");
      const comfyModels = selectedImages().filter((im) => variant(im).engine === "comfy");
      const noRocm = mc.accel === "rocm" && !hasRocm();
      const comfyBlock = !comfyModels.length ? "" : `
        <fieldset class="group"><legend class="group-title">ComfyUI</legend>
          <p class="group-hint">${comfyModels.map((im) => esc(im.name)).join(" and ")} ${comfyModels.length > 1 ? "run" : "runs"} in ComfyUI. Use one you have, or let setup install it.</p>
          <div class="choices">
          ${mc.has.comfy ? choice("comfy", "existing", "Use the ComfyUI that's running", "Port 8188. Setup shares ~/ComfyUI-Shared/models so checkpoints and LoRAs show up in both.", { checked: S.comfy === "existing", tag: "Found", tagCls: "ok" }) : ""}
          ${choice("comfy", "folder", "Use my ComfyUI folder", "Point setup at the folder ComfyUI is installed in. Setup links its models folder.", {
            checked: S.comfy === "folder", more: S.comfy === "folder" ? `<div class="field-row">${field("comfyDir", "ComfyUI folder", { value: S.comfyDir, ph: mc.osKind === "mac" ? "~/ComfyUI or /Applications/ComfyUI" : "~/ComfyUI" })}
              <button type="button" class="btn-quiet" data-act="comfydir">Check</button></div>
              ${S.comfyDirTested ? ok(S.comfyDirMsg || "ComfyUI folder verified") : S.comfyDirErr ? errMsg(S.comfyDirErr) : ""}${howto("comfy")}` : "" })}
          ${choice("comfy", "install", "Install ComfyUI for me", `Clones ComfyUI into ~/ComfyUI with its own Python environment and ${esc(mc.torch)}. About 4.6 GB.`, {
            checked: S.comfy === "install", disabled: noRocm, why: noRocm ? 'Needs ROCm first. <button type="button" class="link" data-goto="0">How to install it, on This computer</button>' : "" })}
          ${choice("comfy", "url", "Use a ComfyUI on another computer", "Somewhere on your network, by its address.", {
            checked: S.comfy === "url", more: S.comfy === "url" ? `<div class="field-row">${field("comfyUrl", "Address", { value: S.comfyUrl, ph: "http://192.168.1.60:8188" })}<button type="button" class="btn-quiet" data-act="comfytest">Test</button></div>
              ${S.comfyTested ? ok(S.comfyMsg || "ComfyUI answered") : S.comfyErr ? errMsg(S.comfyErr) : ""}` : "" })}
          </div></fieldset>`;
      const dtModels = selectedImages().filter((im) => variant(im).engine === "drawthings");
      const dtBlock = !dtModels.length ? "" : `
        <fieldset class="group"><legend class="group-title">Draw Things</legend>
          <p class="group-hint">${dtModels.map((im) => esc(im.name)).join(" and ")} ${dtModels.length > 1 ? "render" : "renders"} with draw-things-cli, built for Apple Silicon: one process per picture, so nothing stays in memory between pictures.</p>
          <div class="choices">
          ${mc.has.drawthings ? choice("dt", "existing", "Use the draw-things-cli that's installed", `Found at ${esc(mc.details?.drawthings_bin || "~/.local/bin/draw-things-cli")}.`, { checked: S.dt === "existing", tag: "Found", tagCls: "ok" }) : ""}
          ${choice("dt", "install", "Install draw-things-cli for me", "The release build from Draw Things' GitHub into ~/.local/bin. About 280 MB. No sudo.", { checked: S.dt === "install", tag: mc.has.drawthings ? "" : "Recommended", tagCls: "accent" })}
          ${choice("dt", "path", "Use a copy I installed", "Homebrew's, or one you downloaded yourself.", {
            checked: S.dt === "path", more: S.dt === "path" ? `<div class="field-row">${field("dtPath", "Path to draw-things-cli", { value: S.dtPath, ph: "/opt/homebrew/bin/draw-things-cli" })}
              <button type="button" class="btn-quiet" data-act="dtpath">Check</button></div>
              ${S.dtPathTested ? ok(S.dtMsg || "draw-things-cli ready") : S.dtErr ? errMsg(S.dtErr) : ""}${howto("drawthings")}` : "" })}
          </div>
        </fieldset>`;
      const gated = selectedImages().filter(needsHf);
      const hf = gated.length ? `<section class="group"><h3 class="group-title">Hugging Face</h3>
        <p class="group-hint">${gated.map((im) => esc(im.name)).join(" and ")} ${gated.length > 1 ? "are" : "is"} gated: Hugging Face only lets you download ${gated.length > 1 ? "them" : "it"} after you accept the license on its page, signed in.</p>
        ${field("hfToken", "Hugging Face token", { type: "password", value: S.hfToken, ph: "hf_…", hint: "Used only for these downloads. Stored on this computer." })}
        ${howto("hf")}</section>` : "";
      return head("Images", "Make pictures from a description, on this computer.") + ask + `
        <fieldset class="group"><legend class="group-title">Models</legend>
        <p class="group-hint">Only one loads at a time, and it unloads after 15 quiet minutes so the chat model gets the memory back.</p>
        <div class="choices">${models}</div>
        <p class="group-hint after">More checkpoints and LoRAs from Civitai can be added later, from the Image tab.</p></fieldset>
        ${dtBlock}${comfyBlock}${hf}`;
    },

    extras() {
      const mc = M();
      const codeMore = has("node") ? "" : howto("node", { after: `<p>${recheck("node")}</p>` });
      const searxRec = loraOn();
      const searxMore = S.search !== "searxng" ? "" : has("docker")
        ? `<p class="field-hint">Docker is here, so setup runs SearXNG for you on port 8888. Already run one? Enter its address instead.</p>
           ${field("searxUrl", "Address of your SearXNG (optional)", { value: S.searxUrl, ph: "http://127.0.0.1:8888" })}`
        : `<p class="why">${ico("alert")}<span>Setup can run SearXNG for you once Docker is installed. Or enter the address of one you run.</span></p>
           ${field("searxUrl", "Address of your SearXNG", { value: S.searxUrl, ph: "http://127.0.0.1:8888" })}
           ${howto("docker", { after: `<p>${recheck("docker")}</p>` })}${howto("searxng")}`;
      return head("Extras", "Optional parts. Each one can be turned on later.") + `
        <section class="group"><div class="panel">
          ${sw("code", "Code mode", "Lets the model work in folders you pick: file edits go ahead, commands wait for your OK.", { disabled: !has("node") || mc.osKind === "windows", why: mc.osKind === "windows" ? "Code mode daemon currently supports macOS and Linux." : (has("node") ? "" : "Needs Node.js 20 or newer."), more: mc.osKind === "windows" ? "" : codeMore })}
          ${sw("api", "Model API", "Gives each account a key for coding agents and other apps that speak the OpenAI API.")}
          ${sw("autostart", "Start with the computer", `Adds a ${esc(mc.svc)} so Frith starts automatically. Without it, run <code>frith start</code> whenever you want.`)}
        </div></section>
        <fieldset class="group"><legend class="group-title">Web search</legend>
          ${searxRec ? `<p class="group-hint">You turned on the Unfiltered adapter, so SearXNG is recommended: it asks many engines at once and filters nothing itself.</p>` : ""}
          <div class="choices">
          ${choice("search", "builtin", "Built in", "Works with no setup. Results come from public search engines.", { checked: S.search === "builtin" })}
          ${choice("search", "brave", "Brave Search API", "Steadier results. The free plan covers a few thousand searches a month.", {
            checked: S.search === "brave", more: S.search === "brave" ? field("braveKey", "Brave Search API key", { type: "password", value: S.braveKey }) + howto("brave") : "" })}
          ${choice("search", "searxng", "SearXNG", "Your own search engine. It asks many engines at once and adds no filtering of its own.", {
            checked: S.search === "searxng", tag: searxRec ? "Recommended" : "", tagCls: "accent", more: searxMore })}
          </div>
        </fieldset>`;
    },

    review() {
      if (S.install) return installView();
      const acts = actions(), dl = downloadGb(), m = chatModel();
      const accessText = { local: "Only this computer", cloudflare: `Cloudflare Access, ${esc(S.cfDomain)}`, tailscale: "My Tailscale network" }[S.access] || "Only this computer";
      const chatText = S.backend === "managed" ? `${esc(m.name)}, ${esc(S.quant)}<small>llama.cpp, ${S.ctx}K context, ${S.parallel} at once${S.vision && m.vision ? ", reads images" : ""}${S.lora && m.lora ? ", Unfiltered adapter" : ""}</small>`
        : S.backend === "ollama" ? `${esc(S.ollamaTag)}<small>Ollama</small>` : `Your server<small>${esc(S.serverUrl)}</small>`;
      const comfyText = { existing: "your ComfyUI", folder: "your ComfyUI folder", install: "a new ComfyUI", url: "ComfyUI at " + esc(S.comfyUrl) }[S.comfy];
      const imgText = selectedImages().length ? selectedImages().map((im) => esc(im.name)).join(", ") + `<small>${[usesDt() && "Draw Things", usesComfy() && comfyText].filter(Boolean).join(" and ")}</small>` : "None";
      let extras = [S.code && "Code mode", S.api && "Model API", { builtin: "built-in search", brave: "Brave Search", searxng: "SearXNG search" }[S.search], S.autostart && "starts with the computer"].filter(Boolean).join(", ");
      extras = extras.charAt(0).toUpperCase() + extras.slice(1);
      const row = (k, v, step) => `<div class="kv"><dt>${k}</dt><dd>${v}</dd><dd class="kv-act"><button type="button" class="link" data-goto="${step}">Change</button></dd></div>`;
      const errBanner = S.installErr ? `<div class="notice bad">${ico("fail")}<div><p><b>Could not start install.</b> ${esc(S.installErr)}</p></div></div>` : "";
      return head("Review", "Check the plan. Nothing changes on this computer until you press Install.", "and install") + errBanner + `
        <section class="group"><dl class="summary">
          ${row("Who can use it", accessText, 1)}${row("Chat model", chatText, 2)}${row("Images", imgText, 3)}${row("Extras", extras || "None", 4)}
        </dl></section>
        <section class="group"><h3 class="group-title">What Install will do</h3>
          <ol class="actions">${acts.map((x) => `<li class="wait"><span class="st"><span class="pending-dot"></span></span><span class="what">${esc(x.what)}</span>
            <span class="amt num">${x.gb ? fmtSize(x.gb) : ""}</span><span class="detail">${esc(x.detail)}</span></li>`).join("")}</ol>
          <p class="actions-total"><span>Downloads resume if the connection drops, and files are verified before use. If a step fails, you can retry just that step.</span>
            <span class="total">Total <b class="num">${fmt(dl)}</b></span></p>
        </section>`;
    },

    done() {
      const mc = M();
      const host = S.accessUrl || ({ tailscale: `https://${mc.tailscaleDns || mc.host + ".your-tailnet.ts.net"}` }[S.access]) || "http://127.0.0.1:8090";
      const svcs = [
        S.backend === "managed" && ["Model server", "llama.cpp, port 8080"],
        S.backend === "ollama" && ["Model server", `Ollama (${S.ollamaTag})`],
        S.backend === "server" && ["Model server", S.serverUrl],
        ["Web app", "port 8090"],
        usesComfy() && ["ComfyUI", S.comfy === "url" ? S.comfyUrl : "port 8188"],
        usesDt() && ["Draw Things", "draw-things-cli, started per picture"],
        S.code && ["Qwen Code", "port 4170"], S.api && ["Model API", "port 8081"],
        S.search === "searxng" && ["SearXNG", S.searxUrl || "Docker, port 8888"],
      ].filter(Boolean);
      return `<div class="done-hero">
          <span class="done-door" aria-hidden="true"><img src="frith-glyph-light.svg" alt="" width="132" height="162"></span>
          <h2 class="display hero">Frith <span class="dim">is running</span></h2>
          <p class="lead">${EMBEDDED
            ? "Your local Frith workspace is ready right inside this app."
            : `Open it at <code>${esc(host)}</code>. ${S.access === "local" ? "Bookmark it, or add it to your Dock or Home Screen from the browser's menu." : "Share that address with the people who'll use it."}`}</p>
          <p class="done-go">${EMBEDDED
            ? `<button type="button" class="btn-ground btn-lg" data-act="open-embedded">Open Frith ${ico("arrow")}</button>`
            : `<a class="btn-ground btn-lg" href="${esc(host)}" target="_blank" rel="noopener">Open Frith ${ico("ext")}</a>`}</p>
        </div>
        <div class="done-facts">
          <section class="group"><h3 class="group-title">Running now</h3><dl class="services">${svcs.map(([n, w]) => `<div class="kv"><dt><span class="on" aria-hidden="true"></span>${esc(n)}</dt><dd class="num">${esc(w)}</dd></div>`).join("")}</dl></section>
          <section class="group"><h3 class="group-title">Where things live</h3><dl class="paths">${mc.paths.map(([k, v]) => `<div class="kv"><dt>${esc(k)}</dt><dd><code>${esc(v)}</code></dd></div>`).join("")}</dl></section>
        </div>
        <p class="group-hint">Anytime you want to open Frith again, change models, or add features, run <code>frith</code> or <code>frith setup</code>.</p>`;
    },
  };

  // ------------------------------------------------------------------ install view + live SSE / mock runner
  function installView() {
    const I = S.install;
    const all = I.items.length > 0 && I.items.every((x) => x.state === "done");
    const failed = I.items.some((x) => x.state === "fail");
    const P = installProgress();
    return head(all ? "Installed" : failed ? "Paused" : "Installing", all ? "Everything is in place and answering."
      : failed ? "One step didn't finish. What's done stays done; retry the step to carry on."
        : "You can leave this page open while downloads finish. Progress updates live.") + `
      <div class="progress${failed ? " failed" : all ? " complete" : ""}">
        <div class="progress-head"><span class="num" id="progSteps">${P.steps}</span><span class="num" id="progGb">${P.gb}</span></div>
        <div class="pbar" role="progressbar" aria-label="Install progress" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${Math.round(P.frac * 100)}"><i id="progBar" style="width:${(P.frac * 100).toFixed(1)}%"></i></div>
      </div>
      <ol class="actions" id="actionList">${I.items.map((x, i) => `<li class="${x.state}" data-i="${i}">
        <span class="st">${x.state === "done" ? ico("check") : x.state === "run" ? '<span class="door live" aria-hidden="true"></span>' : x.state === "fail" ? ico("fail") : '<span class="pending-dot"></span>'}</span>
        <span class="what${x.state === "run" ? " live-text" : ""}">${esc(x.what)}</span>
        <span class="amt num">${x.state === "fail" ? `<button type="button" class="btn small" data-act="retry" data-i="${i}">${ico("retry")} Retry</button>` : itemAmount(x)}</span>
        <span class="detail">${esc(x.state === "fail" ? x.err : x.detail)}</span>
        ${x.gb && (x.state === "run" || x.state === "fail") ? `<span class="bar"><i style="width:${((x.p || 0) * 100).toFixed(1)}%"></i></span>` : ""}
      </li>`).join("")}</ol>
      <details class="logbox"><summary>Show the log</summary><pre class="log" id="log">${logHtml(I.log)}</pre></details>`;
  }

  const logHtml = (lines) => lines.map((ln) => {
    const m = /^(\[[\d:]+\])(.*)$/.exec(ln) || [null, "", ln];
    const cls = /^\s*error:/.test(m[2]) ? "err" : /^\s{2,}/.test(m[2]) ? "ok" : "";
    return `<span class="t">${esc(m[1])}</span><span${cls ? ` class="${cls}"` : ""}>${esc(m[2])}</span>`;
  }).join("\n");
  const itemAmount = (x) => (x.gb ? (x.state === "run" ? `${fmtSize(x.gb * (x.p || 0))} of ` : "") + fmtSize(x.gb) : "");

  function installProgress() {
    const its = S.install.items, n = Math.max(1, its.length);
    const done = its.filter((x) => x.state === "done").length;
    const frac = its.reduce((s, x) => s + (x.state === "done" ? 1 : x.p || 0), 0) / n;
    const total = its.reduce((s, x) => s + (x.gb || 0), 0), got = its.reduce((s, x) => s + (x.gb || 0) * (x.state === "done" ? 1 : x.p || 0), 0);
    return { frac, steps: `${done} of ${its.length} steps done`, gb: total ? `${fmt(got)} of ${fmt(total)} downloaded` : "" };
  }

  function applySnapshot(snap) {
    if (!snap) return;
    S.install = { items: snap.items || [], log: snap.log || [] };
    if (snap.access_url) S.accessUrl = snap.access_url;
    paintInstall();
  }

  function connectSSE() {
    if (SSE) { try { SSE.close(); } catch (_) {} }
    SSE = new EventSource("/api/setup/events");
    SSE.onmessage = (e) => {
      let ev;
      try { ev = JSON.parse(e.data); } catch (_) { return; }
      if (ev.type === "snapshot" && ev.snapshot) {
        applySnapshot(ev.snapshot);
        if (!ev.snapshot.running) { try { SSE.close(); } catch (_) {} SSE = null; }
      } else if (ev.type === "item" && S.install && S.install.items[ev.index]) {
        S.install.items[ev.index] = ev.item;
        paintInstall();
      } else if (ev.type === "log" && S.install) {
        S.install.log.push(ev.line);
        paintInstall();
      }
    };
    SSE.onerror = () => {
      if (SSE && SSE.readyState === EventSource.CLOSED) SSE = null;
    };
  }

  async function startInstall() {
    S.installErr = "";
    if (!LIVE) {
      S.install = { items: actions().map((x) => ({ ...x, state: "wait", p: 0, tries: 0 })), log: [] };
      render(); tickMock();
      return;
    }
    try {
      const r = await fetch("/api/setup/install", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ choices: exportChoices() }),
      });
      const data = await r.json();
      if (!r.ok) {
        S.installErr = data.error || "Could not start installation.";
        render();
        return;
      }
      applySnapshot(data.snapshot);
      render();
      connectSSE();
    } catch (e) {
      S.installErr = "Lost connection to setup server: " + e.message;
      render();
    }
  }

  const stamp = () => new Date().toTimeString().slice(0, 8);
  function tickMock() {
    const I = S.install;
    if (!I) return;
    const x = I.items.find((y) => y.state === "run") || I.items.find((y) => y.state === "wait");
    if (!x) { render(); return; }
    if (I.items.some((y) => y.state === "fail")) return;
    if (x.state === "wait") { x.state = "run"; x.tries++; I.log.push(`[${stamp()}] ${x.what}: ${x.detail}`); }
    const total = x.gb ? Math.min(4.5, 0.8 + x.gb * 0.12) : 0.5 + Math.random() * 0.6;
    x.p = Math.min(1, x.p + 0.1 / total);
    if (M().flaky && x.id === "model" && x.tries === 1 && x.p >= 0.61) {
      x.state = "fail"; x.err = `Connection reset at ${fmt(x.gb * x.p)} of ${fmt(x.gb)}. Retry picks up where it stopped.`;
      I.log.push(`[${stamp()}] error: ${x.err}`);
      render(); return;
    }
    if (x.p >= 1) { x.state = "done"; I.log.push(`[${stamp()}]   ${x.gb ? "sha256 ok, " : ""}done`); }
    paintInstall();
    setTimeout(tickMock, 100);
  }

  function paintInstall() {
    if (STEPS[S.step].id !== "review" || !S.install) return;
    const body = $("#stepBody"), I = S.install, sig = I.items.map((x) => x.state).join();
    if (body.dataset.sig !== sig || !$("#actionList")) {
      const open = $(".logbox", body)?.open;
      body.innerHTML = VIEWS.review();
      body.dataset.sig = sig;
      if (open) { $(".logbox", body).open = true; const l = $("#log"); l.scrollTop = l.scrollHeight; }
    } else {
      I.items.forEach((x, i) => {
        if (x.state !== "run") return;
        const li = $(`#actionList li[data-i="${i}"]`);
        if (!li) return;
        $(".amt", li).textContent = itemAmount(x);
        const bar = $(".bar i", li);
        if (bar) bar.style.width = ((x.p || 0) * 100).toFixed(1) + "%";
      });
      const P = installProgress();
      $("#progSteps").textContent = P.steps; $("#progGb").textContent = P.gb;
      $("#progBar").style.width = (P.frac * 100).toFixed(1) + "%";
      $("#progBar").parentElement.setAttribute("aria-valuenow", Math.round(P.frac * 100));
      const l = $("#log");
      if (l && Number(l.dataset.n || 0) !== I.log.length) {
        l.innerHTML = logHtml(I.log); l.dataset.n = I.log.length;
        if ($(".logbox", body)?.open) l.scrollTop = l.scrollHeight;
      }
    }
    paintNav();
  }

  // ------------------------------------------------------------------ sidebar: memory plan and download
  const SEG_LABEL = { sys: "System and other apps", weights: "Chat model", kv: "Context and working memory", img: "Image model, while drawing" };
  const SEG_KINDS = ["sys", "weights", "kv", "img", "range"];
  function poolSkeleton(pools) {
    const host = $("#pools"), key = S.machine + ":" + pools.map((p) => p.id).join(",");
    if (host.dataset.key === key) return;
    host.dataset.key = key;
    host.innerHTML = pools.map((p) => `<div class="pool" data-pool="${p.id}">
      <div class="pool-head"><span class="pool-name">${esc(p.label)}</span><span class="pool-val num"></span></div>
      <div class="track" role="img">${SEG_KINDS.map((k) => `<span class="seg ${k}" data-seg="${k}"></span>`).join("")}<span class="over"></span><span class="cap"></span></div>
      <div class="pool-notes"></div></div>`).join("");
  }
  function paintPool(id, { val, aria, gb, scale, state = "", notes = "", over = 0, titles = {} }) {
    const el = $(`#pools .pool[data-pool="${id}"]`);
    if (!el) return;
    const pct = (x) => (Math.max(0, x) / scale * 100).toFixed(2) + "%";
    el.className = "pool" + (state ? " " + state : "");
    $(".pool-val", el).textContent = val;
    $(".track", el).setAttribute("aria-label", aria);
    for (const k of SEG_KINDS) {
      const s = $(`[data-seg="${k}"]`, el);
      s.style.width = pct(gb[k] || 0);
      s.title = titles[k] || "";
    }
    const cap = $(".cap", el), size = M().pools.find((p) => p.id === id).gb;
    $(".over", el).style.width = pct(over);
    cap.hidden = !(scale > size);
    cap.style.left = pct(size);
    $(".pool-notes", el).innerHTML = notes;
  }
  const legendRow = (k, label, v = "") => `<li><i class="sw ${k}"></i><span class="lg-label">${label}</span>${v ? `<span class="v num">${v}</span>` : ""}</li>`;
  function renderBudget() {
    const mc = M();
    const shared = !mc.pools.some((p) => p.id === "vram");
    poolSkeleton(mc.pools);
    if (!exact()) {
      const { low, high } = rangePlans();
      $("#budgetSub").textContent = "Depends on the models you pick. Exact numbers from the Chat model step.";
      mc.pools.forEach((p, i) => {
        const lo = low.L.pools[i].used, hi = Math.max(lo, high.L.pools[i].used), scale = Math.max(p.gb, hi);
        paintPool(p.id, { val: `${fmtRange(lo, hi)} of ${p.gb} GB`, aria: `${p.label}: ${fmtRange(lo, hi)} of ${p.gb} GB`, scale,
          gb: { sys: p.sys, weights: Math.max(0, lo - p.sys), range: Math.max(0, hi - lo) } });
      });
      $("#legend").innerHTML = legendRow("sys", SEG_LABEL.sys) + legendRow("weights", "The smallest setup") + legendRow("range", "Up to what this computer runs well");
      return;
    }
    const L = layout();
    $("#budgetSub").textContent = S.backend === "server" ? "Your model server isn't counted." : shared
      ? `Chat and images share ${mc.pools[0].gb} GB. Peak use, while chatting and drawing.` : "Peak use, while chatting and drawing.";
    L.pools.forEach((p) => {
      const scale = Math.max(p.gb, p.used);
      const gb = {}, titles = {};
      for (const s of p.segs) { gb[s.k] = (gb[s.k] || 0) + s.gb; titles[s.k] = `${SEG_LABEL[s.k]}: ${fmt(gb[s.k])}`; }
      const n = (cls, text) => `<p class="pool-note${cls ? " " + cls : ""}">${cls ? ico("alert") : ""}<span>${text}</span></p>`;
      let note = "";
      if (p.state === "no") note = n("bad", `${fmt(-p.free)} too much. Pick a smaller quantization, less context, or fewer chats at once.`);
      else if (p.state === "tight") note = p.id === "vram"
        ? n("warn", `Only ${fmt(p.free)} to spare on the GPU. Long chats with images attached could run out.`)
        : n("warn", `Only ${fmt(p.free)} to spare. Fine for chatting; other big apps may slow things down.`);
      if (p.id === "ram" && L.mode === "offload") note += n("", "Part of the model sits in RAM. Answers come about a third slower.");
      if (p.id === "ram" && L.mode === "slow") note += n("warn", "Part of the model runs on the processor. Answers come several times slower.");
      if (p.id === "ram" && L.imgWhere === "ram") note += n("", "The image model doesn't fit beside the chat model on the GPU, so ComfyUI keeps part of it in RAM.");
      paintPool(p.id, { val: `${fmt(Math.max(0, p.used))} of ${p.gb} GB`, aria: `${p.label}: ${fmt(p.used)} of ${p.gb} GB planned`,
        scale, gb, titles, over: Math.max(0, -p.free), state: p.state === "ok" ? "" : p.state, notes: note });
    });
    const sum = (k) => L.pools.reduce((s, p) => s + p.segs.filter((x) => x.k === k).reduce((a, x) => a + x.gb, 0), 0);
    const free = L.pools.reduce((s, p) => s + Math.max(0, p.free), 0);
    $("#legend").innerHTML = ["sys", "weights", "kv", "img"].filter((k) => sum(k) > 0).map((k) => legendRow(k, SEG_LABEL[k], fmt(sum(k)))).join("")
      + (free > 0 ? legendRow("free", "Free", fmt(free)) : "");
  }

  function renderDownload() {
    const mc = M();
    let big, rows;
    if (!exact()) {
      const { low, high } = rangePlans();
      big = fmtRange(low.dl, high.dl).replace("about ", "");
      rows = [["Free disk", fmtDisk(mc.disk)], ["Exact size", "from the Chat model step"]];
    } else {
      const dl = downloadGb();
      big = fmt(dl);
      rows = [["Free disk now", fmtDisk(mc.disk)], ["Free afterwards", fmtDisk(Math.max(0, mc.disk - dl))],
        ...(dl > 0 ? [["At 400 Mbit/s", `about ${Math.max(1, Math.round(dl * 8 / 0.4 / 60))} min`]] : [])];
    }
    $("#dlBig").textContent = big;
    $("#dlBig").classList.toggle("approx", !exact());
    $("#dlRows").innerHTML = rows.map(([k, v]) => `<dt>${k}</dt><dd class="num">${v}</dd>`).join("");
  }

  // ------------------------------------------------------------------ navigation and validation
  function blocker() {
    const id = STEPS[S.step].id;
    if (id === "access") {
      if (S.access === "cloudflare" && !S.cfTested) return "Fill in both fields and press Test.";
      if (S.access === "tailscale" && !has("tailscale")) return "Install and sign in to Tailscale, then click Check again.";
    }
    if (id === "chat") {
      if (S.backend === "server" && !S.serverTested) return "Enter your server's address and press Test.";
      if (S.backend === "managed" && S.model === "custom" && !S.customTested) return "Enter a Hugging Face repo and press Check.";
      if (S.backend === "managed" && fitOf(S.quant) === "no") return "That quantization doesn't fit. Pick one marked Fits or Tight.";
    }
    if (id === "images" && S.wantImages) {
      if (!selectedImages().length) return "Pick at least one image model, or choose Not now.";
      const need = selectedImages().filter((im) => im.license && !S.licenses.has(im.id));
      if (need.length) return `Accept the license for ${need.map((im) => im.name).join(" and ")}, or untick it.`;
      if (selectedImages().some(needsHf) && S.hfToken.length < 8) return "Paste a Hugging Face token for the gated models.";
      if (usesComfy() && !S.comfy) return "Choose where ComfyUI runs.";
      if (usesComfy() && S.comfy === "folder" && !S.comfyDirTested) return "Enter your ComfyUI folder and press Check.";
      if (usesDt() && S.dt === "path" && !S.dtPathTested) return "Enter the path to draw-things-cli and press Check.";
      if (usesComfy() && S.comfy === "url" && !S.comfyTested) return "Enter ComfyUI's address and press Test.";
    }
    if (id === "extras") {
      if (S.search === "brave" && S.braveKey.length < 8) return "Paste your Brave Search API key, or pick another search.";
      if (S.search === "searxng" && !has("docker") && !/^https?:\/\//.test(S.searxUrl)) return "Install Docker, or enter the address of a SearXNG you run.";
    }
    if (id === "review" && M().disk > 0 && downloadGb() > M().disk - 5) return "Not enough free disk space.";
    return "";
  }

  function paintNav() {
    const id = STEPS[S.step].id, b = blocker();
    const installing = id === "review" && S.install && S.install.items.some((x) => x.state !== "done");
    const installed = id === "review" && S.install && !installing;
    $("#stepNav").hidden = id === "done";
    $("#side").hidden = id === "done";
    document.body.dataset.step = id;
    $("#back").hidden = S.step === 0 || !!S.install;
    $("#next").textContent = id === "review" ? (installed ? "Finish" : installing ? "Installing…" : "Install") : "Continue";
    $("#next").disabled = !!b || installing;
    $("#navNote").textContent = installing && S.install.items.some((x) => x.state === "fail") ? "One step needs a retry." : b;
  }

  function renderSteps() {
    $("#stepList").innerHTML = STEPS.map((s, i) => {
      const cur = i === S.step, done = i < S.step || (s.id === "review" && S.install && S.install.items.every((x) => x.state === "done"));
      const locked = i > S.maxStep || (S.install && s.id !== "done" && s.id !== "review");
      return `<li class="${done ? "done" : ""}"><button type="button" data-goto="${i}" ${cur ? 'aria-current="step"' : ""} ${locked ? "disabled" : ""}>
        <span class="n num">${done && !cur ? ico("check") + `<span class="sr-only">Done: </span>` : i + 1}</span><span class="t">${s.title}</span></button></li>`;
    }).join("");
    const installed = S.install && S.install.items.every((x) => x.state === "done");
    $("#stepsMobile").innerHTML = `<span class="sm-text"><span class="num">Step ${S.step + 1} of ${STEPS.length}</span> · <b>${STEPS[S.step].title}</b></span>
      <span class="sm-line">${STEPS.map((s, i) => `<i class="${i < S.step || (s.id === "review" && installed) ? "done" : i === S.step ? "cur" : ""}"></i>`).join("")}</span>`;
    $("#topWhere").textContent = M().name;
    $("#topWhere").title = M().name;
  }

  function render(enter = false) {
    renderSteps();
    const body = $("#stepBody");
    const focusId = document.activeElement?.id;
    const logOpen = !enter && $(".logbox", body)?.open;
    body.innerHTML = VIEWS[STEPS[S.step].id]();
    delete body.dataset.sig;
    if (logOpen && $(".logbox", body)) { $(".logbox", body).open = true; const l = $("#log"); l.scrollTop = l.scrollHeight; }
    S.reveal = null;
    if (enter) { body.classList.remove("enter"); void body.offsetWidth; body.classList.add("enter"); }
    if (focusId && !enter) $("#" + CSS.escape(focusId))?.focus();
    renderBudget();
    renderDownload();
    paintNav();
  }

  function go(i) {
    S.step = i; S.maxStep = Math.max(S.maxStep, i);
    render(true);
    $("#pane").focus({ preventScroll: true });
    const smooth = matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth";
    $("#pane").scrollTo({ top: 0, behavior: "auto" });
    window.scrollTo({ top: 0, behavior: smooth });
  }

  // ------------------------------------------------------------------ live API helpers
  async function apiPost(url, payload) {
    const r = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload || {}),
    });
    return r.json();
  }

  async function runTest(kind, payload, okKey, msgKey, errKey, onOk) {
    S[okKey] = false; S[errKey] = "";
    $("#navNote").textContent = "Checking…";
    if (!LIVE) {
      setTimeout(() => { S[okKey] = true; S[msgKey] = "Verified"; if (onOk) onOk({}); render(); }, 450);
      return;
    }
    try {
      const res = await apiPost("/api/setup/test", { kind, ...payload });
      if (res.ok) {
        S[okKey] = true; S[msgKey] = res.message || "Verified"; S[errKey] = "";
        if (onOk) onOk(res);
      } else {
        S[okKey] = false; S[errKey] = res.message || "Check failed.";
      }
    } catch (e) {
      S[okKey] = false; S[errKey] = e.message;
    }
    render();
  }

  // ------------------------------------------------------------------ events
  const stepBody = $("#stepBody");
  stepBody.addEventListener("change", (e) => {
    const t = e.target, k = t.dataset.k;
    if (t.dataset.lic) { t.checked ? S.licenses.add(t.dataset.lic) : S.licenses.delete(t.dataset.lic); paintNav(); return; }
    if (!k) return;
    if (k === "img") { if (t.checked) { S.images.add(t.value); S.reveal = t.value; } else S.images.delete(t.value); refit(); }
    else if (k === "wantImages") { S.wantImages = t.value === "yes"; if (S.wantImages && !S.images.size) S.images.add("wai"); refit(); }
    else if (t.type === "checkbox") {
      S[k] = t.checked;
      if (k === "vision" || k === "lora") refit();
      if (k === "lora" && !S.searchTouched) S.search = loraOn() ? "searxng" : "builtin";
    }
    else if (k === "ctx" || k === "parallel") { S[k] = Number(t.value); refit(); }
    else if (k === "quant") { S.quant = t.value; S.quantTouched = true; }
    else if (k === "model") { S.model = t.value; S.quantTouched = false; S.lora = S.lora && chatModel().lora; refit(); }
    else if (k === "backend") { S.backend = t.value; refit(); }
    else if (k === "search") { S.search = t.value; S.searchTouched = true; }
    else S[k] = t.value;
    render();
    if (t.id) $("#" + CSS.escape(t.id))?.focus();
    else stepBody.querySelector(`input[data-k="${k}"][value="${CSS.escape(t.value)}"]`)?.focus();
  });

  stepBody.addEventListener("input", (e) => {
    const k = e.target.dataset.text;
    if (!k) return;
    S[k] = e.target.value;
    if (k === "cfDomain" || k === "cfAud") { S.cfTested = false; S.cfErr = ""; }
    if (k === "serverUrl" || k === "serverKey") { S.serverTested = false; S.serverErr = ""; }
    if (k === "comfyUrl") { S.comfyTested = false; S.comfyErr = ""; }
    if (k === "comfyDir") { S.comfyDirTested = false; S.comfyDirErr = ""; }
    if (k === "dtPath") { S.dtPathTested = false; S.dtErr = ""; }
    if (k === "customRepo") { S.customTested = false; S.customErr = ""; }
    paintNav(); renderDownload();
  });

  stepBody.addEventListener("toggle", (e) => {
    const k = e.target.dataset?.howto;
    if (k) e.target.open ? S.openHowto.add(k) : S.openHowto.delete(k);
  }, true);

  stepBody.addEventListener("click", (e) => {
    const c = e.target.closest("[data-copy]");
    if (c) {
      navigator.clipboard?.writeText(c.dataset.copy).then(() => { c.textContent = "Copied"; setTimeout(() => { c.textContent = "Copy"; }, 1400); }, () => {});
      return;
    }
    const a = e.target.closest("[data-act]");
    if (a) act(a.dataset.act, a);
    const g = e.target.closest("[data-goto]");
    if (g) { e.preventDefault(); go(Number(g.dataset.goto)); }
  });

  async function act(name, el) {
    if (name === "express" || name === "express-ollama") {
      const ex = expressSummary();
      const chosen = (name === "express-ollama" && ex.ollama) ? ex.ollama.choices : ex.choices;
      applyChoices(chosen);
      S.maxStep = 5;
      go(5);
      startInstall();
      return;
    }
    if (name === "recheck") {
      const k = el.dataset.what;
      S.checking = k; render();
      if (LIVE) {
        try {
          const data = await apiPost("/api/setup/recheck", { what: k });
          if (data.probe) {
            MACHINES.live = data.probe;
            LIVE_EXPRESS = data.express;
            LIVE_EXPRESS_OLLAMA = data.expressOllama;
          }
        } catch (_) {}
        S.checking = "";
        render();
      } else {
        setTimeout(() => {
          S.checking = ""; S.fixed.add(k);
          if (k === "rocm" && !S.comfy) S.comfy = "install";
          render();
        }, 700);
      }
      return;
    }
    if (name === "cftest") runTest("cloudflare", { domain: S.cfDomain, aud: S.cfAud }, "cfTested", "cfMsg", "cfErr");
    if (name === "servertest") runTest("server", { url: S.serverUrl, key: S.serverKey }, "serverTested", "serverMsg", "serverErr", (res) => {
      if (res.models && res.models[0]) S.serverModel = res.models[0];
    });
    if (name === "comfytest") runTest("comfy_url", { url: S.comfyUrl }, "comfyTested", "comfyMsg", "comfyErr");
    if (name === "comfydir") runTest("comfy_dir", { dir: S.comfyDir }, "comfyDirTested", "comfyDirMsg", "comfyDirErr");
    if (name === "dtpath") runTest("dt_path", { path: S.dtPath }, "dtPathTested", "dtMsg", "dtErr");
    if (name === "hftest") runTest("hf_repo", { repo: S.customRepo, token: S.hfToken }, "customTested", "customMsg", "customErr", (res) => {
      if (res.repo) {
        const slug = res.repo.split("/").pop().toLowerCase().replace(/[^a-z0-9-]+/g, "-");
        S.customModel = { id: slug, name: res.repo, display_name: res.repo.split("/").pop(), repo: res.repo, params: 12, moe: false, vision: !!res.vision, lora: false, kvKB: 64, files: res.quants || {} };
        S.quantTouched = false;
        refit();
      }
    });
    if (name === "open-embedded") {
      try {
        await apiPost("/_desktop/setup/complete", { server_url: "http://127.0.0.1:8090" });
      } catch (_) {}
      location.href = "/";
      return;
    }
    if (name === "retry") {
      const idx = Number(el.dataset.i);
      if (LIVE) {
        const res = await apiPost("/api/setup/retry", { index: idx });
        if (res.snapshot) applySnapshot(res.snapshot);
        render();
        connectSSE();
      } else {
        const x = S.install.items[idx];
        x.state = "run"; x.tries++; S.install.log.push(`[${stamp()}] retrying from ${fmt(x.gb * x.p)}`);
        render(); tickMock();
      }
    }
  }

  $("#stepList").addEventListener("click", (e) => { const g = e.target.closest("[data-goto]"); if (g && !g.disabled) go(Number(g.dataset.goto)); });
  $("#back").addEventListener("click", () => go(Math.max(0, S.step - 1)));
  $("#next").addEventListener("click", () => {
    if (STEPS[S.step].id === "review" && !S.install) { startInstall(); return; }
    go(Math.min(STEPS.length - 1, S.step + 1));
  });

  // ------------------------------------------------------------------ boot (live vs prototype)
  async function boot() {
    const qs = new URLSearchParams(location.search);
    EMBEDDED = qs.get("embedded") === "1" || Boolean(window.__TAURI_INTERNALS__);
    if (EMBEDDED) {
      document.body.classList.add("embedded");
      if (/Mac/i.test(navigator.platform || navigator.userAgent)) document.body.classList.add("platform-macos");
      const top = $(".top");
      if (top && !$("#backToApp")) {
        const backBtn = document.createElement("button");
        backBtn.id = "backToApp";
        backBtn.type = "button";
        backBtn.className = "btn-ground-quiet small";
        backBtn.textContent = "Back to Frith";
        backBtn.addEventListener("click", () => { location.href = "/"; });
        top.append(backBtn);
      }
      document.addEventListener("click", (e) => {
        const a = e.target.closest?.("a[href]");
        if (!a) return;
        const href = a.getAttribute("href") || "";
        if (/^https?:\/\//i.test(href) && !href.startsWith(location.origin)) {
          e.preventDefault();
          apiPost("/_desktop/open-external", { url: href }).catch(() => {});
        }
      });
    }
    const forceProto = qs.get("prototype") === "1" || location.protocol === "file:";
    if (!forceProto) {
      try {
        const r = await fetch("/api/setup/state", { cache: "no-store" });
        if (r.ok) {
          const data = await r.json();
          if (data.live && data.probe) {
            LIVE = true;
            MACHINES.live = data.probe;
            if (data.catalog?.chat_models) CHAT_MODELS = data.catalog.chat_models;
            if (data.catalog?.quants) QUANTS = data.catalog.quants;
            if (data.catalog?.context_sizes) CTX = data.catalog.context_sizes;
            if (data.catalog?.image_models) IMAGE_MODELS = data.catalog.image_models;
            LIVE_EXPRESS = data.express || null;
            LIVE_EXPRESS_OLLAMA = data.expressOllama || null;
            fresh("live");
            if (data.draft) applyChoices(data.draft);
            if (data.install) {
              applySnapshot(data.install);
              S.step = S.maxStep = 5;
              if (data.install.running) connectSSE();
            }
            render(true);
            return;
          }
        }
      } catch (_) {}
    }

    // Prototype preview mode
    const protoBar = $("#protoBar");
    if (protoBar) protoBar.hidden = false;
    const pick = $("#machinePick");
    pick.innerHTML = Object.entries(MACHINES).map(([k, m]) => `<option value="${k}">${esc(m.name)} (${esc(m.os)})</option>`).join("");
    pick.addEventListener("change", () => { fresh(pick.value); render(true); });
    $("#restart").addEventListener("click", () => { fresh(S.machine); render(true); });
    fresh(qs.get("machine") in MACHINES ? qs.get("machine") : "mac");
    pick.value = S.machine;
    S.step = S.maxStep = Math.min(STEPS.length - 2, Math.max(0, Number(qs.get("step")) || 0));
    render(true);
  }

  boot();
})();
