/* AI-Builder local web desk. No framework, no remote requests, no innerHTML. */
(() => {
  "use strict";

  const MAX_CHARS = 1000;
  const MAX_FEEDBACK_CHARS = 500;
  const MAX_IMAGE_BYTES = 20 * 1024 * 1024;
  const MAX_IMAGE_EDGE = 1600;
  const JPEG_QUALITY = 0.88;
  const IMAGE_TYPES = ["image/png", "image/jpeg", "image/webp", "image/jpg"];
  const AI_KINDS = new Set(["requirements", "revision", "plan"]);
  const REFERENCE_LEVELS = {
    mood: { label: "配色与氛围", desc: "只借主色、明暗和气质，建筑形制自由发挥。" },
    style: { label: "风格与母题", desc: "借鉴风格、轮廓、装饰纹样与材料感觉，不照搬布局。" },
    layout: { label: "体量与布局", desc: "尽量参考大轮廓、体块关系和前后层次；不是逐块复刻或精确施工图。" },
  };
  const PHASE_VIEW = {
    compose: "compose",
    parsing: "progress",
    review: "review",
    revising: "progress",
    planning: "progress",
    plan: "plan",
    building: "progress",
    done: "done",
  };
  const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  const $ = (id) => document.getElementById(id);
  const views = {
    compose: $("compose-view"),
    review: $("review-view"),
    progress: $("progress-view"),
    plan: $("plan-view"),
    done: $("result-view"),
  };
  const wish = $("wish");
  const form = $("wish-form");
  const wishError = $("wish-error");
  const charCount = $("char-count");
  const imageForm = $("image-form");
  const imageWish = $("image-wish");
  const imageError = $("image-wish-error");
  const imageCount = $("image-char-count");
  const refFile = $("ref-file");
  const refDrop = $("ref-drop");
  const refPreview = $("ref-preview");
  const refThumb = $("ref-thumb");
  const refFileName = $("ref-file-name");
  const refFileMeta = $("ref-file-meta");
  const refProcessing = $("ref-processing");
  const imageParseBtn = $("image-parse-btn");
  const reviewFeedback = $("review-feedback");
  const resultFeedback = $("result-feedback");
  const buildError = $("build-error");
  const progressBar = $("progress-bar");
  const progressCard = document.querySelector(".progress-card");
  const progressSteps = $("progress-steps");
  const srStatus = $("sr-status");

  const state = {
    phase: "compose",       // compose | parsing | review | revising | planning | plan | building | done
    mode: "text",           // text | image
    card: null,
    plan: null,
    result: null,
    jobId: null,
    job: null,
    buildError: "",         // errors shown on the review card (revision / plan generation)
    planError: "",          // errors shown on the plan preview (build start / build job)
    resultError: "",        // errors shown on the result page (revision from result)
    revisionOrigin: "review",
    lastText: "",
    imageDataUrl: "",
    imageName: "",
    imageWidth: 0,
    imageHeight: 0,
    imageOriginalWidth: 0,
    imageOriginalHeight: 0,
    imageSize: 0,
    imageProcessing: false,
    saves: [],
    savesLoaded: false,
    savesLoading: false,
    vaultError: "",
  };
  let pollToken = 0;
  let imageLoadToken = 0;
  let progressSignature = "";

  const EXAMPLES = {
    "月影观星台": "想要一座小巧精致的月影观星台，深蓝穹顶配银白墙体和紫色点缀，气氛神秘梦幻。花园里要有喷泉、灯柱和夜光花，灯多一些。",
    "森语圣所": "建一座清新自然的森语圣所，白墙配翡翠绿屋顶和圆穹顶，正门有柱廊，不要高塔。花园里多栽些树，花草丰盛，氛围宁静。",
    "王庭大教堂": "想要一座宏伟庄严的哥特式王庭大教堂，高耸的尖顶双塔、陡峭山墙和飞扶壁，石墙庄重，有玫瑰窗，花园对称。",
  };

  /* ── helpers ─────────────────────────────────────────────────────── */
  const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
  const setText = (id, text) => {
    const el = $(id);
    if (el) el.textContent = text == null ? "" : String(text);
  };
  const setHidden = (id, hidden) => {
    const el = $(id);
    if (el) el.hidden = !!hidden;
  };

  function announce(message) {
    srStatus.textContent = "";
    window.setTimeout(() => { srStatus.textContent = message; }, 60);
  }

  async function api(path, options = {}) {
    let response;
    try {
      response = await fetch(path, { cache: "no-store", ...options });
    } catch (_) {
      const err = new Error("连不上本地工坊服务。请确认启动网页的窗口仍在运行，然后刷新页面重试。");
      err.status = 0;
      throw err;
    }
    let data = null;
    try { data = await response.json(); } catch (_) { /* handled below */ }
    if (!response.ok) {
      const err = new Error((data && data.error) || `请求没有成功（${response.status}）。`);
      err.status = response.status;
      err.code = data && data.code ? data.code : "";
      throw err;
    }
    return data;
  }

  function focusHeading(id) {
    window.requestAnimationFrame(() => {
      const el = $(id);
      if (!el) return;
      el.focus({ preventScroll: false });
    });
  }

  function renderPhase() {
    const key = PHASE_VIEW[state.phase] || "compose";
    for (const [name, el] of Object.entries(views)) el.hidden = name !== key;
    document.body.dataset.phase = state.phase;
    if (vaultDialog && vaultDialog.open) renderVault();
    if (vaultDetailDialog && vaultDetailDialog.open) updateVaultDetailControls();
  }

  function asText(value) {
    if (value == null) return "";
    if (Array.isArray(value)) return value.map(asText).filter(Boolean).join("、");
    if (typeof value === "boolean") return value ? "是" : "否";
    if (typeof value === "object") {
      try { return JSON.stringify(value); } catch (_) { return String(value); }
    }
    return String(value);
  }

  function toList(value) {
    if (Array.isArray(value)) {
      return value.map((item) => asText(item).trim()).filter(Boolean);
    }
    const text = asText(value).trim();
    return text ? [text] : [];
  }

  function formatChangeValue(value) {
    const text = asText(value).trim();
    return text || "（无）";
  }

  function addListItems(list, items) {
    list.replaceChildren();
    toList(items).forEach((item) => {
      const li = document.createElement("li");
      li.textContent = item;
      list.appendChild(li);
    });
  }

  function getCardVersion(card) {
    if (!card) return 1;
    const fromField = Number(card.revision_number);
    if (Number.isFinite(fromField) && fromField > 0) return fromField;
    if (card.revision && Number.isFinite(Number(card.revision.version))) return Number(card.revision.version);
    return 1;
  }

  /* ── compose: mode tabs ──────────────────────────────────────────── */
  const tabs = Array.from(document.querySelectorAll(".mode-tab"));
  const panels = { text: $("panel-text"), image: $("panel-image") };

  function setMode(mode, options = {}) {
    const next = mode === "image" ? "image" : "text";
    state.mode = next;
    tabs.forEach((tab) => {
      const selected = tab.dataset.mode === next;
      tab.setAttribute("aria-selected", selected ? "true" : "false");
      tab.tabIndex = selected ? 0 : -1;
      const panel = panels[tab.dataset.mode];
      if (panel) panel.hidden = !selected;
    });
    if (options.focus) {
      const active = tabs.find((tab) => tab.dataset.mode === next);
      if (active) active.focus({ preventScroll: false });
    }
  }

  tabs.forEach((tab, index) => {
    tab.addEventListener("click", () => {
      if (state.phase !== "compose") return;
      setMode(tab.dataset.mode);
    });
    tab.addEventListener("keydown", (event) => {
      if (state.phase !== "compose") return;
      let next = null;
      if (event.key === "ArrowRight") next = tabs[(index + 1) % tabs.length];
      else if (event.key === "ArrowLeft") next = tabs[(index - 1 + tabs.length) % tabs.length];
      else if (event.key === "Home") next = tabs[0];
      else if (event.key === "End") next = tabs[tabs.length - 1];
      if (!next) return;
      event.preventDefault();
      setMode(next.dataset.mode, { focus: true });
    });
  });

  /* ── compose: text mode ──────────────────────────────────────────── */
  function updateCounter(field, el) {
    const len = field.value.length;
    el.textContent = `${len} / ${MAX_CHARS}`;
    el.classList.toggle("is-near", len >= 900);
  }

  function updateCount() { updateCounter(wish, charCount); }
  function updateImageCount() { updateCounter(imageWish, imageCount); }

  function showWishError(message) {
    wish.setAttribute("aria-invalid", "true");
    wishError.textContent = message;
    wishError.hidden = false;
  }

  function clearWishError() {
    wish.removeAttribute("aria-invalid");
    wishError.textContent = "";
    wishError.hidden = true;
  }

  function showImageError(message) {
    imageError.textContent = message;
    imageError.hidden = false;
  }

  function clearImageError() {
    imageWish.removeAttribute("aria-invalid");
    imageError.textContent = "";
    imageError.hidden = true;
  }

  function readWish() {
    const text = wish.value.trim();
    if (!text) {
      showWishError("先写下一点想法吧，哪怕只是一句“想要一座安静的小圣所”。");
      wish.focus();
      return null;
    }
    if (text.length > MAX_CHARS) {
      showWishError(`需求最多写 ${MAX_CHARS} 个字符，请精简后再试。`);
      wish.focus();
      return null;
    }
    clearWishError();
    return text;
  }

  wish.addEventListener("input", () => {
    updateCount();
    if (wish.getAttribute("aria-invalid") === "true" && wish.value.trim()) clearWishError();
  });
  wish.addEventListener("blur", () => {
    if (wish.getAttribute("aria-invalid") === "true" && wish.value.trim()) clearWishError();
  });
  imageWish.addEventListener("input", () => {
    updateImageCount();
    if (imageWish.getAttribute("aria-invalid") === "true" && imageWish.value.trim().length <= MAX_CHARS) {
      imageWish.removeAttribute("aria-invalid");
    }
  });

  document.querySelectorAll(".example-chip").forEach((chip) => {
    chip.addEventListener("click", () => {
      if (state.phase !== "compose") return;
      wish.value = EXAMPLES[chip.dataset.example] || "";
      updateCount();
      clearWishError();
      wish.focus();
      wish.setSelectionRange(wish.value.length, wish.value.length);
    });
  });

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (state.phase !== "compose" || state.mode !== "text") return;
    const text = readWish();
    if (!text) return;
    state.lastText = text;
    state.phase = "parsing";
    state.job = null;
    state.jobId = null;
    state.buildError = "";
    state.planError = "";
    state.resultError = "";
    progressSignature = "";
    renderProgress(null, "requirements");
    renderPhase();
    try {
      const data = await api("/api/requirements", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ input_mode: "text", text }),
      });
      state.jobId = data.job_id;
      await followJob(data.job_id, "requirements");
    } catch (error) {
      // Transport failure before a job was accepted: return to the text.
      state.phase = "compose";
      state.jobId = null;
      renderPhase();
      showWishError(error.message || "需求整理没有成功，请再试一次。");
      wish.focus();
    }
  });

  /* ── compose: image reference + optional notes ───────────────────── */
  const levelInputs = Array.from(document.querySelectorAll('input[name="reference-level"]'));
  const levelOptions = Array.from(document.querySelectorAll(".ref-level-option"));

  function getReferenceLevel() {
    const checked = levelInputs.find((input) => input.checked);
    return checked && REFERENCE_LEVELS[checked.value] ? checked.value : "mood";
  }

  function syncLevelStyles() {
    levelOptions.forEach((option) => {
      const input = option.querySelector('input[type="radio"]');
      option.classList.toggle("is-checked", !!(input && input.checked));
    });
  }

  levelInputs.forEach((input) => input.addEventListener("change", syncLevelStyles));

  function formatBytes(bytes) {
    const value = Number(bytes);
    if (!Number.isFinite(value) || value <= 0) return "";
    if (value < 1024 * 1024) return `${Math.max(1, Math.round(value / 1024))} KB`;
    return `${(value / (1024 * 1024)).toFixed(2).replace(/\.?0+$/, "")} MB`;
  }

  function referenceMetaText() {
    if (!state.imageDataUrl) return "";
    const parts = [];
    if (state.imageOriginalWidth && state.imageOriginalHeight) {
      parts.push(`原图 ${state.imageOriginalWidth} × ${state.imageOriginalHeight}`);
    }
    if (state.imageSize) parts.push(formatBytes(state.imageSize));
    const source = parts.length ? `${parts.join(" · ")} → ` : "";
    return `${source}已在本机压缩为 ${state.imageWidth} × ${state.imageHeight} JPEG`;
  }

  function setImageBusy(busy) {
    state.imageProcessing = !!busy;
    imageParseBtn.disabled = !!busy;
    imageParseBtn.setAttribute("aria-busy", busy ? "true" : "false");
  }

  function renderReferencePicker() {
    const hasImage = !!state.imageDataUrl;
    refPreview.hidden = !hasImage;
    refDrop.hidden = hasImage || state.imageProcessing;
    refProcessing.hidden = !state.imageProcessing;
    if (hasImage) {
      refThumb.src = state.imageDataUrl;
      refThumb.alt = `已选参考图缩略图：${state.imageName || "参考图"}`;
      refFileName.textContent = state.imageName || "参考图";
      refFileMeta.textContent = referenceMetaText();
    } else {
      refThumb.removeAttribute("src");
      refThumb.alt = "";
      refFileName.textContent = "";
      refFileMeta.textContent = "";
    }
  }

  function clearReference() {
    imageLoadToken += 1;
    state.imageDataUrl = "";
    state.imageName = "";
    state.imageWidth = 0;
    state.imageHeight = 0;
    state.imageOriginalWidth = 0;
    state.imageOriginalHeight = 0;
    state.imageSize = 0;
    refFile.value = "";
    $("card-ref-thumb").removeAttribute("src");
    $("card-ref-thumb").alt = "";
    $("card-ref-figure").hidden = true;
    setText("card-ref-name", "");
    setImageBusy(false);
    refDrop.classList.remove("is-dragging");
    renderReferencePicker();
    clearImageError();
  }

  function readFileAsDataURL(file) {
    return new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(String(reader.result || ""));
      reader.onerror = () => reject(new Error("读取图片文件失败，请重试或换一张图片。"));
      reader.onabort = () => reject(new Error("读取图片已取消，请重新选择。"));
      reader.readAsDataURL(file);
    });
  }

  function loadImageElement(src) {
    return new Promise((resolve, reject) => {
      const img = new Image();
      img.decoding = "async";
      img.onload = () => resolve(img);
      img.onerror = () => reject(new Error("无法识别这张图片，请换一张有效的 PNG / JPEG / WebP 图片。"));
      img.src = src;
    });
  }

  async function compressReference(file) {
    const dataUrl = await readFileAsDataURL(file);
    const img = await loadImageElement(dataUrl);
    const sourceW = img.naturalWidth || img.width;
    const sourceH = img.naturalHeight || img.height;
    if (!sourceW || !sourceH) throw new Error("无法识别这张图片的尺寸，请换一张图片再试。");
    const scale = Math.min(1, MAX_IMAGE_EDGE / Math.max(sourceW, sourceH));
    const width = Math.max(1, Math.round(sourceW * scale));
    const height = Math.max(1, Math.round(sourceH * scale));
    const canvas = document.createElement("canvas");
    canvas.width = width;
    canvas.height = height;
    const ctx = canvas.getContext("2d");
    if (!ctx) throw new Error("当前浏览器无法处理这张图片，请换一个浏览器或换一张较小的图片。");
    // JPEG has no alpha channel: paint transparent PNG/WebP areas white instead of black.
    ctx.fillStyle = "#ffffff";
    ctx.fillRect(0, 0, width, height);
    ctx.imageSmoothingEnabled = true;
    ctx.imageSmoothingQuality = "high";
    ctx.drawImage(img, 0, 0, width, height);
    const jpeg = canvas.toDataURL("image/jpeg", JPEG_QUALITY);
    if (!/^data:image\/jpeg;base64,/.test(jpeg)) throw new Error("参考图压缩失败，请换一张图片再试。");
    return { dataUrl: jpeg, width, height, sourceW, sourceH };
  }

  function isAllowedImage(file) {
    if (IMAGE_TYPES.includes(file.type)) return true;
    return !file.type && /\.(png|jpe?g|webp)$/i.test(file.name || "");
  }

  async function handleReferenceFile(file) {
    if (!file || state.phase !== "compose") return;
    if (!isAllowedImage(file)) {
      showImageError("只支持 PNG、JPEG 或 WebP 格式的参考图，请换一张。");
      return;
    }
    if (!file.size) {
      showImageError("这张图片文件是空的，请换一张有效的参考图。");
      return;
    }
    if (file.size > MAX_IMAGE_BYTES) {
      showImageError(`参考图原始文件不能超过 20MB（当前约 ${formatBytes(file.size)}），请压缩或换一张。`);
      return;
    }
    const token = ++imageLoadToken;
    clearImageError();
    state.imageDataUrl = "";
    state.imageName = "";
    state.imageWidth = 0;
    state.imageHeight = 0;
    state.imageOriginalWidth = 0;
    state.imageOriginalHeight = 0;
    state.imageSize = 0;
    setImageBusy(true);
    renderReferencePicker();
    try {
      const result = await compressReference(file);
      if (token !== imageLoadToken) return;
      state.imageDataUrl = result.dataUrl;
      state.imageName = file.name || "reference.jpg";
      state.imageWidth = result.width;
      state.imageHeight = result.height;
      state.imageOriginalWidth = result.sourceW;
      state.imageOriginalHeight = result.sourceH;
      state.imageSize = file.size;
      setImageBusy(false);
      clearImageError();
      renderReferencePicker();
      announce(`已选择参考图 ${state.imageName}，已在本机压缩为 ${result.width} × ${result.height} 的 JPEG。`);
    } catch (error) {
      if (token !== imageLoadToken) return;
      state.imageDataUrl = "";
      state.imageName = "";
      state.imageWidth = 0;
      state.imageHeight = 0;
      state.imageOriginalWidth = 0;
      state.imageOriginalHeight = 0;
      state.imageSize = 0;
      setImageBusy(false);
      renderReferencePicker();
      showImageError(error && error.message ? error.message : "参考图处理失败，请换一张图片再试。");
      refFile.focus({ preventScroll: false });
    }
  }

  refFile.addEventListener("change", () => {
    const file = refFile.files && refFile.files[0];
    // Clear the native value so choosing the same file again still fires "change".
    refFile.value = "";
    if (file) handleReferenceFile(file);
  });

  ["dragenter", "dragover"].forEach((type) => {
    refDrop.addEventListener(type, (event) => {
      if (state.phase !== "compose") return;
      event.preventDefault();
      event.stopPropagation();
      if (event.dataTransfer) event.dataTransfer.dropEffect = "copy";
      refDrop.classList.add("is-dragging");
    });
  });
  refDrop.addEventListener("dragleave", (event) => {
    event.preventDefault();
    if (!event.relatedTarget || !refDrop.contains(event.relatedTarget)) refDrop.classList.remove("is-dragging");
  });
  refDrop.addEventListener("drop", (event) => {
    event.preventDefault();
    event.stopPropagation();
    refDrop.classList.remove("is-dragging");
    if (state.phase !== "compose") return;
    const files = event.dataTransfer && event.dataTransfer.files;
    if (!files || !files.length) return;
    if (files.length > 1) announce("一次只需要一张参考图，已使用第一张。");
    handleReferenceFile(files[0]);
  });

  $("ref-remove-btn").addEventListener("click", () => {
    if (state.phase !== "compose") return;
    clearReference();
    refFile.focus({ preventScroll: false });
    announce("已移除参考图。");
  });

  imageForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (state.phase !== "compose" || state.mode !== "image") return;
    if (state.imageProcessing) {
      showImageError("参考图还在本机处理中，请稍候再提交。");
      return;
    }
    const note = imageWish.value.trim();
    if (note.length > MAX_CHARS) {
      imageWish.setAttribute("aria-invalid", "true");
      showImageError(`补充描述最多写 ${MAX_CHARS} 个字符，请精简后再试。`);
      imageWish.focus();
      return;
    }
    if (!state.imageDataUrl || !state.imageName) {
      showImageError("先选一张参考图吧（支持 PNG / JPEG / WebP，原始文件不超过 20MB）。");
      refFile.focus({ preventScroll: false });
      return;
    }
    if (!/^data:image\/jpeg;base64,/.test(state.imageDataUrl)) {
      showImageError("参考图数据无效，请移除后重新选择。");
      return;
    }
    clearImageError();
    const level = getReferenceLevel();
    state.lastText = note;
    state.phase = "parsing";
    state.job = null;
    state.jobId = null;
    state.buildError = "";
    state.planError = "";
    state.resultError = "";
    progressSignature = "";
    renderProgress(null, "requirements");
    renderPhase();
    try {
      const data = await api("/api/requirements", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        // Only the compressed JPEG data URL and the chosen level leave the page.
        body: JSON.stringify({ input_mode: "image", reference_level: level, image_data: state.imageDataUrl, text: note }),
      });
      state.jobId = data.job_id;
      await followJob(data.job_id, "requirements");
    } catch (error) {
      state.phase = "compose";
      state.jobId = null;
      renderPhase();
      showImageError(error.message || "需求整理没有成功，请再试一次。");
      imageWish.focus({ preventScroll: false });
    }
  });

  /* ── progress ────────────────────────────────────────────────────── */
  const PROGRESS_COPY = {
    requirements: {
      title: "正在读懂你的想法…",
      lead: "本地模型正在把你的描述整理成一张可以确认的需求卡。先理解，再动工。",
      idle: "读懂你的想法，整理成需求卡",
    },
    revision: {
      title: "正在按你的反馈修改需求卡…",
      lead: "本地模型正在理解你的补充与调整，并据此更新当前需求卡。不会重置为初始版本，也不会开始施工。",
      idle: "理解你的反馈，更新需求卡",
    },
    plan: {
      title: "正在把需求卡变成方案预览…",
      lead: "设计师正在落笔推演方案，并估算方块数、材料用量与离线施工时间。方案预览与估算尚未写入游戏，确认后才施工。",
      idle: "生成方案预览与成本估算",
    },
    build: {
      title: "正在把想法变成图纸…",
      lead: "方案已确认。设计师正在落笔，之后由工程师逐块校验，把蓝图写进一个全新的存档。",
      idle: "准备开工",
    },
  };

  function progressCopy(kind) {
    if (kind === "requirements" && state.mode === "image") {
      return {
        title: "正在读懂参考图与你的想法…",
        lead: "本地视觉分析正在观察参考图的配色、风格与体量，再由本地模型结合你的补充整理成一张可以确认的需求卡。参考图只是辅助设计，不会逐像素复刻。",
        idle: "观察参考图并整理成需求卡",
      };
    }
    return PROGRESS_COPY[kind] || PROGRESS_COPY.build;
  }

  function renderProgress(job, kind) {
    const copy = progressCopy(kind);
    setText("progress-title", copy.title);
    setText("progress-lead", copy.lead);

    let steps;
    if (job && Array.isArray(job.steps) && job.steps.length) {
      steps = job.steps;
    } else {
      steps = [{ label: copy.idle, status: "active", detail: "" }];
    }
    const activeIndex = steps.findIndex((s) => s.status === "active");
    const progress = job ? Math.max(0, Math.min(100, Number(job.progress) || 0)) : 0;
    const thinking = !job || job.status === "queued" || (AI_KINDS.has(kind) && job.status === "running" && progress <= 0);
    progressCard.classList.toggle("is-thinking", thinking);

    if (thinking) {
      progressBar.removeAttribute("value");
      $("progress-percent").textContent = "思考中";
      $("progress-percent").classList.add("is-word");
    } else {
      progressBar.value = progress;
      $("progress-percent").textContent = `${progress}%`;
      $("progress-percent").classList.remove("is-word");
    }

    if (!job) {
      setText("progress-stage", "正在连接本地工坊…");
    } else if (job.status === "queued") {
      setText("progress-stage", "工坊正在准备…");
    } else if (activeIndex >= 0) {
      setText("progress-stage", steps[activeIndex].label + "…");
    } else {
      setText("progress-stage", "即将完成…");
    }

    const signature = kind + "|" + steps.map((s) => `${s.status}|${s.label}|${s.detail || ""}`).join("~");
    if (signature === progressSignature) return;
    progressSignature = signature;
    progressSteps.replaceChildren();
    const statusWords = { pending: "等待中", active: "进行中", done: "已完成", error: "未完成" };
    steps.forEach((step, index) => {
      const li = document.createElement("li");
      li.dataset.status = step.status;
      const marker = document.createElement("span");
      marker.className = "step-marker";
      marker.setAttribute("aria-hidden", "true");
      marker.textContent = step.status === "error" ? "!" : String(index + 1).padStart(2, "0");
      const copyEl = document.createElement("div");
      copyEl.className = "step-copy";
      const strong = document.createElement("strong");
      strong.textContent = step.label;
      const status = document.createElement("span");
      status.className = "visually-hidden";
      status.textContent = `，${statusWords[step.status] || ""}`;
      strong.appendChild(status);
      copyEl.appendChild(strong);
      if (step.detail) {
        const small = document.createElement("small");
        small.textContent = step.detail;
        copyEl.appendChild(small);
      }
      li.append(marker, copyEl);
      progressSteps.appendChild(li);
    });
  }

  async function followJob(jobId, kind) {
    const token = ++pollToken;
    let transientFailures = 0;
    while (state.jobId === jobId && token === pollToken) {
      let job;
      try {
        job = await api(`/api/jobs/${jobId}`);
        transientFailures = 0;
      } catch (error) {
        if (error.status === 0 && transientFailures < 5) {
          transientFailures += 1;
          await sleep(1500);
          continue;
        }
        throw error;
      }
      if (state.jobId !== jobId || token !== pollToken) return;
      state.job = job;
      if (job.status === "done") {
        handleDone(job, kind);
        return;
      }
      if (job.status === "error") {
        handleJobFailure(job, kind);
        return;
      }
      renderProgress(job, kind);
      await sleep(650);
    }
  }

  function handleDone(job, kind) {
    if (kind === "requirements") {
      const card = job.result && job.result.card;
      if (!card) {
        handleJobFailure({ error: "本地模型没有返回需求卡，请再试一次。" }, kind);
        return;
      }
      state.phase = "review";
      state.card = card;
      state.plan = null;
      state.result = null;
      state.job = null;
      state.jobId = null;
      state.buildError = "";
      state.planError = "";
      state.resultError = "";
      renderReview();
      renderPhase();
      focusHeading("review-title");
      announce("需求卡已整理好。请确认这张卡，再生成方案预览。");
    } else if (kind === "revision") {
      const card = job.result && job.result.card;
      if (!card) {
        handleJobFailure({ error: "本地模型没有返回更新后的需求卡，请再试一次。" }, kind);
        return;
      }
      state.phase = "review";
      state.card = card;
      state.job = null;
      state.jobId = null;
      state.buildError = "";
      state.planError = "";
      state.resultError = "";
      reviewFeedback.value = "";
      resultFeedback.value = "";
      renderReview();
      renderPhase();
      focusHeading("review-title");
      announce(`需求卡已更新为第 ${getCardVersion(card)} 版，请查看本次修改。`);
    } else if (kind === "plan") {
      const plan = job.result && job.result.plan;
      if (!plan) {
        handleJobFailure({ error: "工坊没有返回方案预览，请再试一次。" }, kind);
        return;
      }
      state.phase = "plan";
      state.plan = plan;
      state.job = null;
      state.jobId = null;
      state.planError = "";
      state.buildError = "";
      renderPlan();
      renderPhase();
      focusHeading("plan-title");
      announce(`方案预览已生成：${plan.design_name || plan.title || "新方案"}。方案预览与估算，尚未写入游戏；确认后才施工。`);
    } else {
      if (!job.result) {
        handleJobFailure({ error: "工坊没有返回施工结果，请稍后重试。" }, kind);
        return;
      }
      state.phase = "done";
      state.result = job.result;
      state.result.elapsed_s = Number(job.elapsed_s) || 0;
      if (job.result.card) state.card = job.result.card;
      state.job = null;
      state.jobId = null;
      state.resultError = "";
      state.planError = "";
      resultFeedback.value = "";
      renderResult();
      renderPhase();
      focusHeading("result-title");
      announce(`新存档已落成：${state.result.world_name}。没有覆盖任何原有存档。`);
      loadSaves({ quiet: true });
    }
  }

  function handleJobFailure(job, kind) {
    const message = (job && job.error) || "工坊这次没能完成，请再试一次。";
    if (kind === "requirements") {
      state.phase = "compose";
      state.job = null;
      state.jobId = null;
      renderPhase();
      if (state.mode === "image") {
        showImageError(message);
        if (state.imageDataUrl) imageWish.focus({ preventScroll: false });
        else refFile.focus({ preventScroll: false });
      } else {
        showWishError(message);
        wish.focus();
      }
      announce(message);
    } else if (kind === "revision") {
      state.job = null;
      state.jobId = null;
      if (state.revisionOrigin === "done") {
        state.phase = "done";
        state.resultError = message;
        renderResultError();
        renderPhase();
        $("result-error").focus({ preventScroll: false });
      } else {
        state.phase = "review";
        state.buildError = message;
        renderReview();
        renderPhase();
        buildError.focus({ preventScroll: false });
      }
      announce(message);
    } else if (kind === "plan") {
      state.phase = "review";
      state.job = null;
      state.jobId = null;
      state.buildError = message;
      renderReview();
      renderPhase();
      buildError.focus({ preventScroll: false });
      announce(message);
    } else if (kind === "build") {
      state.phase = "plan";
      state.job = null;
      state.jobId = null;
      state.planError = message;
      renderPlanError();
      renderPhase();
      $("plan-error").focus({ preventScroll: false });
      announce(message);
    } else {
      state.phase = "review";
      state.job = null;
      state.jobId = null;
      state.buildError = message;
      renderReview();
      renderPhase();
      buildError.focus({ preventScroll: false });
      announce(message);
    }
  }

  /* ── requirement card ────────────────────────────────────────────── */
  function renderCardRevision(card) {
    const block = $("card-revision");
    const rev = card.revision && typeof card.revision === "object" ? card.revision : null;
    if (!rev) {
      block.hidden = true;
      return;
    }
    block.hidden = false;
    const parent = rev.parent_version != null ? Number(rev.parent_version) : NaN;
    const version = rev.version != null ? Number(rev.version) : getCardVersion(card);
    const range = $("card-revision-range");
    if (Number.isFinite(parent) && Number.isFinite(version)) range.textContent = `第 ${parent} 版 → 第 ${version} 版`;
    else if (Number.isFinite(version)) range.textContent = `更新为第 ${version} 版`;
    else range.textContent = "";
    range.hidden = !range.textContent;

    const feedback = asText(rev.feedback).trim();
    $("card-revision-feedback-wrap").hidden = !feedback;
    setText("card-revision-feedback", feedback);

    const changes = Array.isArray(rev.changes) ? rev.changes : [];
    const list = $("card-revision-changes");
    list.replaceChildren();
    changes.forEach((change) => {
      if (!change || typeof change !== "object") return;
      const li = document.createElement("li");
      li.className = "revision-change";
      const label = document.createElement("p");
      label.className = "revision-change-label";
      label.textContent = asText(change.label || change.field || "调整内容");
      li.appendChild(label);
      const diff = document.createElement("div");
      diff.className = "revision-diff";
      diff.appendChild(createRevisionSide("before", "修改前", formatChangeValue(change.before)));
      const arrow = document.createElement("span");
      arrow.className = "revision-arrow";
      arrow.setAttribute("aria-hidden", "true");
      arrow.textContent = "→";
      diff.appendChild(arrow);
      diff.appendChild(createRevisionSide("after", "修改后", formatChangeValue(change.after)));
      li.appendChild(diff);
      list.appendChild(li);
    });
    $("card-revision-changes-wrap").hidden = list.childElementCount === 0;

    const notes = toList(rev.notes);
    $("card-revision-notes-wrap").hidden = notes.length === 0;
    addListItems($("card-revision-notes"), notes);
  }

  function createRevisionSide(kind, caption, value) {
    const side = document.createElement("div");
    side.className = `revision-side revision-${kind}`;
    const cap = document.createElement("span");
    cap.textContent = caption;
    const p = document.createElement("p");
    p.textContent = value;
    side.append(cap, p);
    return side;
  }

  const HEX_COLOR = /^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})$/;

  function normalizeColor(value) {
    if (typeof value !== "string") return "";
    const color = value.trim();
    return HEX_COLOR.test(color) ? color : "";
  }

  function renderPalette(container, items) {
    container.replaceChildren();
    const list = Array.isArray(items) ? items : toList(items);
    list.forEach((item) => {
      let hex = "";
      let label = "";
      if (item && typeof item === "object") {
        hex = normalizeColor(item.hex || item.color || item.value || item.code || "");
        label = asText(item.label || item.name || item.zh || hex || "").trim();
      } else {
        const text = asText(item).trim();
        const match = text.match(/#[0-9a-fA-F]{3,8}/);
        hex = match ? normalizeColor(match[0]) : "";
        label = text;
      }
      if (!label && hex) label = hex;
      if (!label) return;
      const chip = document.createElement("span");
      chip.className = "palette-chip";
      if (hex) {
        // SVG presentation attributes keep this compatible with a strict style-src CSP.
        const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
        svg.setAttribute("class", "palette-swatch");
        svg.setAttribute("viewBox", "0 0 16 16");
        svg.setAttribute("aria-hidden", "true");
        const circle = document.createElementNS("http://www.w3.org/2000/svg", "circle");
        circle.setAttribute("cx", "8");
        circle.setAttribute("cy", "8");
        circle.setAttribute("r", "8");
        circle.setAttribute("fill", hex);
        svg.appendChild(circle);
        chip.appendChild(svg);
      }
      const text = document.createElement("span");
      text.textContent = label;
      chip.appendChild(text);
      container.appendChild(chip);
    });
    return container.childElementCount > 0;
  }

  function fillRefChips(container, items, variant) {
    container.replaceChildren();
    items.forEach((item) => {
      const chip = document.createElement("span");
      chip.className = "ref-chip" + (variant ? ` ${variant}` : "");
      chip.textContent = item;
      container.appendChild(chip);
    });
  }

  function renderCardReference(card, ref) {
    const block = $("card-reference");
    const isImage = card.input_mode === "image" || !!ref;
    if (!isImage) {
      block.hidden = true;
      return;
    }
    block.hidden = false;
    const obs = ref && ref.observation && typeof ref.observation === "object" ? ref.observation : {};

    // The local compressed data URL is the only thumbnail source; never rely on the server echoing the image.
    const figure = $("card-ref-figure");
    const thumb = $("card-ref-thumb");
    if (state.imageDataUrl) {
      const localName = state.imageName || (ref && ref.image_name) || "参考图";
      thumb.src = state.imageDataUrl;
      thumb.alt = `已选参考图缩略图：${localName}`;
      figure.hidden = false;
    } else {
      thumb.removeAttribute("src");
      thumb.alt = "";
      figure.hidden = true;
    }
    const name = state.imageName || (ref && ref.image_name) || "";
    const width = state.imageWidth || (ref && Number(ref.width)) || 0;
    const height = state.imageHeight || (ref && Number(ref.height)) || 0;
    const dims = width && height ? `${width} × ${height}` : "";
    setText("card-ref-name", name && dims ? `${name} · ${dims}` : (name || dims || "参考图"));

    const levelKey = (ref && ref.level) || card.reference_level || "";
    const levelLabel = (ref && ref.level_label) || card.reference_label ||
      (REFERENCE_LEVELS[levelKey] && REFERENCE_LEVELS[levelKey].label) || "未指定";
    setText("card-ref-level", levelLabel);
    if (REFERENCE_LEVELS[levelKey]) $("card-ref-level").title = REFERENCE_LEVELS[levelKey].desc;
    else $("card-ref-level").removeAttribute("title");

    const summary = asText(obs.summary).trim();
    setText("card-ref-summary", summary || "本次没有返回观察摘要，可结合缩略图与下方标签判断。");

    const tags = toList(obs.style_tags);
    $("card-ref-tags-wrap").hidden = tags.length === 0;
    fillRefChips($("card-ref-tags"), tags);

    const hasPalette = renderPalette($("card-ref-palette"), obs.palette);
    $("card-ref-palette-wrap").hidden = !hasPalette;

    const motifs = toList(obs.motifs);
    $("card-ref-motifs-wrap").hidden = motifs.length === 0;
    fillRefChips($("card-ref-motifs"), motifs, "ref-chip-motif");

    const details = $("card-ref-details");
    details.replaceChildren();
    const rows = [];
    const sceneType = asText(obs.scene_type).trim();
    if (sceneType) rows.push(["场景类型", sceneType]);
    const composition = asText(obs.composition).trim();
    if (composition) rows.push(["构图", composition]);
    const architecture = asText(obs.architecture).trim();
    if (architecture) rows.push(["建筑特征", architecture]);
    const landscape = asText(obs.landscape).trim();
    if (landscape) rows.push(["环境与景观", landscape]);
    if (obs.confidence !== undefined && obs.confidence !== null && obs.confidence !== "") {
      const raw = obs.confidence;
      const num = Number(raw);
      let confidenceText;
      if (typeof raw !== "boolean" && Number.isFinite(num)) {
        if (num >= 0 && num <= 1) confidenceText = `${Math.round(num * 100)}%`;
        else if (num > 1 && num <= 100) confidenceText = `${Math.round(num)}%`;
        else confidenceText = String(raw);
      } else {
        const text = asText(raw).trim();
        confidenceText = { low: "低", medium: "中", high: "高" }[text.toLowerCase()] || text;
      }
      if (confidenceText) rows.push(["观察置信度", confidenceText]);
    }
    rows.forEach(([label, value]) => {
      const div = document.createElement("div");
      const dt = document.createElement("dt");
      dt.textContent = label;
      const dd = document.createElement("dd");
      dd.textContent = value;
      div.append(dt, dd);
      details.appendChild(div);
    });
    details.hidden = rows.length === 0;

    const uncertainties = toList(obs.uncertainties);
    $("card-ref-uncertain-wrap").hidden = uncertainties.length === 0;
    addListItems($("card-ref-uncertain"), uncertainties);

    const notes = toList(ref && ref.notes);
    $("card-ref-notes-wrap").hidden = notes.length === 0;
    addListItems($("card-ref-notes"), notes);
  }

  function setReviewError(message) {
    state.buildError = message || "";
    buildError.hidden = !state.buildError;
    buildError.textContent = state.buildError;
  }

  function renderReview() {
    const card = state.card;
    if (!card) return;
    setText("card-original-tag", card.input_mode === "image"
      ? (asText(card.original_text).trim() ? "由参考图与你的补充整理" : "由参考图与观察整理")
      : (card.original_text ? "由你的描述整理" : "AI 整理"));
    setText("card-version-badge", `第 ${getCardVersion(card)} 版`);

    const ref = card.reference && typeof card.reference === "object" ? card.reference : null;
    const providerLabel = ref && ref.provider_label ? asText(ref.provider_label).trim() : "";
    const providerBadge = $("card-provider-badge");
    providerBadge.hidden = !providerLabel;
    providerBadge.textContent = providerLabel;
    if (ref && ref.provider) providerBadge.title = `参考图分析来源：${asText(ref.provider_label || ref.provider)}`;
    else providerBadge.removeAttribute("title");

    renderCardRevision(card);
    renderCardReference(card, ref);

    setText("card-title", card.title);
    setText("card-summary", card.summary);
    setText("card-style", card.style_label);
    setText("card-style-note", card.style_note);
    setText("card-roof", card.roof_style === "dome" ? "古典穹顶" : "尖顶山墙");
    setText("card-roof-note", card.roof_style === "dome"
      ? "圆润穹顶，通常配正门柱廊"
      : "陡峭人字屋顶，可配双塔与飞扶壁");
    setText("card-scale", card.scale_label);
    setText("card-scale-note", card.scale_note);
    setText("card-vision", card.vision);
    setText("card-palette", card.palette_direction);
    addListItems($("card-highlights"), card.highlights || []);
    setText("card-garden", card.garden_theme);

    const featureLabels = [];
    if (card.towers) featureLabels.push("正立面双塔");
    if (card.portico) featureLabels.push("正门柱廊");
    if (card.buttresses) featureLabels.push("飞扶壁");
    if (card.rose_window) featureLabels.push("圆形玫瑰窗");
    if (card.fountain) featureLabels.push("中央喷泉");
    const interior = card.interior || {};
    if (interior.enabled === false) {
      featureLabels.push("朴素室内");
    } else if (interior.enabled) {
      featureLabels.push("风格化室内");
      if (interior.furniture) featureLabels.push("长椅与书架");
      if (interior.decor) featureLabels.push("挂毯与花槽");
      if (interior.lighting) featureLabels.push("吊灯与柱灯");
    }
    const crypt = card.crypt || {};
    if (crypt.enabled) {
      featureLabels.push(`可探索地下石墓室 · ${Number(crypt.depth) || 9} 级台阶`);
    }
    const tags = $("card-features");
    tags.replaceChildren();
    featureLabels.forEach((label) => {
      const tag = document.createElement("span");
      tag.className = "feature-tag";
      tag.textContent = label;
      tags.appendChild(tag);
    });
    setText("card-counts", `花园配置 · 乔木 ${card.trees} 棵 · 花簇 ${card.flowers} 处 · 灯柱 ${card.lanterns} 盏`);

    const assumptions = card.assumptions || [];
    $("card-assumptions-wrap").hidden = assumptions.length === 0;
    addListItems($("card-assumptions"), assumptions);

    const unsupported = card.unsupported || [];
    $("card-unsupported-wrap").hidden = unsupported.length === 0;
    addListItems($("card-unsupported"), unsupported);
    setText("card-scope", card.scope_note);

    setReviewError(state.buildError);
  }

  $("edit-wish-btn").addEventListener("click", () => {
    if (state.phase !== "review") return;
    returnToCompose({ reset: false });
    announce("已返回描述页，文字与参考图都保留着，可以继续修改后再提交。");
  });

  async function confirmPlan() {
    if (state.phase !== "review" || !state.card) return;
    state.phase = "planning";
    state.job = null;
    state.jobId = null;
    state.buildError = "";
    state.planError = "";
    progressSignature = "";
    renderProgress(null, "plan");
    renderPhase();
    try {
      const data = await api("/api/plans", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ card: state.card }),
      });
      state.jobId = data.job_id;
      await followJob(data.job_id, "plan");
    } catch (error) {
      state.phase = "review";
      state.jobId = null;
      state.buildError = (error.message || "方案预览没有生成成功，请再试一次。") +
        (error.status === 0 ? " 如果刚才已经开始，任务可能仍在后台完成，请稍候查看。" : "");
      renderReview();
      renderPhase();
      buildError.focus({ preventScroll: false });
    }
  }
  $("confirm-btn").addEventListener("click", confirmPlan);

  /* ── revisions (before building or from the result page) ─────────── */
  async function submitRevision(feedback, origin) {
    if (!state.card) return;
    state.revisionOrigin = origin;
    state.job = null;
    state.jobId = null;
    state.buildError = "";
    state.planError = "";
    state.resultError = "";
    if (origin === "done") renderResultError();
    state.phase = "revising";
    progressSignature = "";
    renderProgress(null, "revision");
    renderPhase();
    try {
      const data = await api("/api/revisions", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ card: state.card, feedback }),
      });
      state.jobId = data.job_id;
      await followJob(data.job_id, "revision");
    } catch (error) {
      state.jobId = null;
      const message = (error.message || "需求卡修改没有成功，请再试一次。") +
        (error.status === 0 ? " 如果刚才已经开始，任务可能仍在后台完成，请稍候查看。" : "");
      if (origin === "done") {
        state.phase = "done";
        state.resultError = message;
        renderResultError();
        renderPhase();
        $("result-error").focus({ preventScroll: false });
      } else {
        state.phase = "review";
        state.buildError = message;
        renderReview();
        renderPhase();
        buildError.focus({ preventScroll: false });
      }
    }
  }

  $("revise-btn").addEventListener("click", () => {
    if (state.phase !== "review" || !state.card) return;
    const feedback = reviewFeedback.value.trim();
    if (!feedback) {
      setReviewError("先写下想补充或调整的内容，例如“屋顶改尖顶山墙”或“去掉喷泉”。");
      reviewFeedback.focus({ preventScroll: false });
      return;
    }
    if (feedback.length > MAX_FEEDBACK_CHARS) {
      setReviewError(`修改反馈请控制在 ${MAX_FEEDBACK_CHARS} 字以内（当前 ${feedback.length} 字），可以分段多次修改。`);
      reviewFeedback.focus({ preventScroll: false });
      return;
    }
    submitRevision(feedback, "review");
  });

  $("result-revise-btn").addEventListener("click", () => {
    if (state.phase !== "done" || !state.card) return;
    const feedback = resultFeedback.value.trim();
    if (!feedback) {
      state.resultError = "先写下想调整的地方，例如“屋顶再高一点、颜色再亮一些、去掉喷泉”。";
      renderResultError();
      resultFeedback.focus({ preventScroll: false });
      return;
    }
    if (feedback.length > MAX_FEEDBACK_CHARS) {
      state.resultError = `修改反馈请控制在 ${MAX_FEEDBACK_CHARS} 字以内（当前 ${feedback.length} 字），可以分段多次修改。`;
      renderResultError();
      resultFeedback.focus({ preventScroll: false });
      return;
    }
    submitRevision(feedback, "done");
  });

  /* ── plan preview ────────────────────────────────────────────────── */
  function formatMeasure(value) {
    if (value == null || value === "") return "—";
    if (typeof value === "number" && Number.isFinite(value)) return value.toLocaleString("zh-CN");
    return asText(value).trim() || "—";
  }

  function renderPlanChipList(container, items, emptyText) {
    container.replaceChildren();
    if (!items.length) {
      const span = document.createElement("span");
      span.className = "plan-param-empty";
      span.textContent = emptyText;
      container.appendChild(span);
      return;
    }
    items.forEach((item) => {
      const chip = document.createElement("span");
      chip.className = "plan-chip";
      chip.textContent = item;
      container.appendChild(chip);
    });
  }

  function renderPlanError() {
    const el = $("plan-error");
    el.hidden = !state.planError;
    el.textContent = state.planError || "";
  }

  function renderPlan() {
    const plan = state.plan;
    if (!plan) return;
    const cost = plan.cost && typeof plan.cost === "object" ? plan.cost : {};

    const designName = asText(plan.design_name).trim() || asText(plan.title).trim() || "未命名方案";
    setText("plan-design-name", designName);
    const titleAlt = asText(plan.title).trim();
    const altEl = $("plan-title-alt");
    altEl.textContent = titleAlt && titleAlt !== designName ? titleAlt : "";
    altEl.hidden = !altEl.textContent;

    [["plan-style-chip", plan.style_label], ["plan-roof-chip", plan.roof_label], ["plan-scale-chip", plan.scale_label]]
      .forEach(([id, value]) => {
        const text = asText(value).trim();
        setText(id, text);
        setHidden(id, !text);
      });
    const versionChip = $("plan-version-chip");
    const version = state.card && state.card.revision ? getCardVersion(state.card) : 0;
    versionChip.textContent = version ? `基于第 ${version} 版需求卡` : "";
    versionChip.hidden = !version;

    const img = $("plan-preview");
    const figure = $("plan-figure");
    const previewUrl = typeof plan.preview_url === "string" ? plan.preview_url : "";
    if (previewUrl) {
      img.src = previewUrl;
      img.alt = `${designName} 的等轴测方案预览`;
      figure.hidden = false;
    } else {
      img.removeAttribute("src");
      img.alt = "";
      figure.hidden = true;
    }
    const captionParts = [plan.style_label, plan.roof_label, plan.scale_label]
      .map((value) => asText(value).trim()).filter(Boolean);
    setText("plan-preview-caption", captionParts.join(" · ") || "方案预览");

    const concept = asText(plan.concept).trim();
    setText("plan-concept", concept || "这份方案暂时没有附带概念说明，可从左侧预览与下方要点了解设计。");
    const palette = asText(plan.palette_direction).trim();
    $("plan-palette-wrap").hidden = !palette;
    setText("plan-palette", palette);

    const highlights = toList(plan.highlights);
    $("plan-highlights-wrap").hidden = highlights.length === 0;
    addListItems($("plan-highlights"), highlights);

    /* cost & scale estimate */
    const blocks = Number(cost.blocks_total);
    setText("plan-cost-blocks", Number.isFinite(blocks) ? blocks.toLocaleString("zh-CN") : formatMeasure(cost.blocks_total));
    const materialsCount = Number(cost.materials_count);
    setText("plan-cost-materials", Number.isFinite(materialsCount) ? materialsCount.toLocaleString("zh-CN") : formatMeasure(cost.materials_count));
    setText("plan-cost-footprint", formatMeasure(cost.footprint));
    let heightText = formatMeasure(cost.height);
    if (typeof cost.height === "number" && Number.isFinite(cost.height)) heightText = `${cost.height.toLocaleString("zh-CN")} 格`;
    setText("plan-cost-height", heightText);
    let timeText = asText(cost.estimated_label).trim();
    if (!timeText) {
      const seconds = Number(cost.estimated_seconds);
      timeText = Number.isFinite(seconds) && seconds > 0 ? `约 ${formatElapsed(seconds)}` : "—";
    }
    setText("plan-cost-time", timeText);

    const modBlocks = Number(cost.mod_blocks_total) || 0;
    setText("plan-cost-mod", modBlocks.toLocaleString("zh-CN"));
    const modWarning = $("plan-mod-warning");
    const modTile = $("plan-cost-mod-tile");
    if (modBlocks > 0) {
      modWarning.hidden = false;
      modWarning.textContent = `含 ${modBlocks.toLocaleString("zh-CN")} 个模组方块：需要已在游戏中安装对应模组，才能完整施工这些方块。`;
      if (modTile) modTile.classList.add("is-mod-alert");
    } else {
      modWarning.hidden = true;
      modWarning.textContent = "";
      if (modTile) modTile.classList.remove("is-mod-alert");
    }

    const materials = Array.isArray(plan.top_materials) ? plan.top_materials : [];
    const matList = $("plan-materials");
    matList.replaceChildren();
    materials.forEach((mat) => {
      if (mat == null) return;
      let label = "";
      let name = "";
      let count = NaN;
      if (typeof mat === "object") {
        label = asText(mat.label).trim();
        name = asText(mat.name).trim();
        count = Number(mat.count);
      } else {
        label = asText(mat).trim();
      }
      const li = document.createElement("li");
      const nameEl = document.createElement("span");
      nameEl.className = "mat-name";
      nameEl.textContent = label || name || "未命名材料";
      if (name && name !== label) nameEl.title = name;
      const dots = document.createElement("span");
      dots.className = "mat-dots";
      dots.setAttribute("aria-hidden", "true");
      const countEl = document.createElement("span");
      countEl.className = "mat-count";
      const strong = document.createElement("strong");
      strong.textContent = Number.isFinite(count) ? count.toLocaleString("zh-CN") : "—";
      countEl.appendChild(strong);
      if (Number.isFinite(count)) {
        const unit = document.createElement("small");
        unit.textContent = "个";
        countEl.appendChild(unit);
      }
      li.append(nameEl, dots, countEl);
      matList.appendChild(li);
    });
    if (!matList.childElementCount) {
      const li = document.createElement("li");
      li.className = "plan-materials-empty";
      li.textContent = "暂无主要材料用量数据";
      matList.appendChild(li);
    }
    const note = asText(cost.note).trim();
    $("plan-cost-note").hidden = !note;
    setText("plan-cost-note", note);

    /* layout, interior, crypt, garden, features, warnings */
    const layout = asText(plan.layout_summary).trim();
    setText("plan-layout-summary", layout || "—");
    renderPlanChipList($("plan-interior"), toList(plan.interior_labels), "未包含风格化室内配置");
    const crypt = asText(plan.crypt_label).trim();
    setText("plan-crypt", crypt || "未包含地下空间");
    renderPlanChipList($("plan-garden"), toList(plan.garden_labels), "未包含花园配置");

    const features = toList(plan.features);
    $("plan-features-wrap").hidden = features.length === 0;
    const featuresEl = $("plan-features");
    featuresEl.replaceChildren();
    features.forEach((item) => {
      const chip = document.createElement("span");
      chip.className = "feature-tag";
      chip.textContent = item;
      featuresEl.appendChild(chip);
    });

    const warnings = toList(plan.warnings);
    $("plan-warnings-wrap").hidden = warnings.length === 0;
    addListItems($("plan-warnings"), warnings);

    renderPlanError();
  }

  $("plan-back-btn").addEventListener("click", () => {
    if (state.phase !== "plan") return;
    // Pure client-side return: the current card and local reference thumbnail are kept, no model call.
    state.phase = "review";
    state.plan = null;
    state.planError = "";
    state.buildError = "";
    renderReview();
    renderPhase();
    focusHeading("review-title");
    announce("已返回需求卡，当前需求与本地参考图都已保留，可继续修改。");
  });

  async function confirmBuild() {
    if (state.phase !== "plan" || !state.plan) return;
    const planId = state.plan.plan_id;
    if (!planId) {
      state.planError = "方案缺少编号，无法开始施工，请返回重新生成方案。";
      renderPlanError();
      $("plan-error").focus({ preventScroll: false });
      return;
    }
    state.phase = "building";
    state.job = null;
    state.jobId = null;
    state.planError = "";
    state.resultError = "";
    progressSignature = "";
    renderProgress(null, "build");
    renderPhase();
    try {
      const data = await api("/api/build", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ plan_id: planId }),
      });
      state.jobId = data.job_id;
      await followJob(data.job_id, "build");
    } catch (error) {
      state.phase = "plan";
      state.jobId = null;
      state.planError = (error.message || "施工没有成功。") +
        (error.status === 0 ? " 如果刚才已经开始，任务可能仍在后台完成，请稍候查看。" : "");
      renderPlanError();
      renderPhase();
      $("plan-error").focus({ preventScroll: false });
    }
  }
  $("plan-confirm-btn").addEventListener("click", confirmBuild);

  /* ── result ──────────────────────────────────────────────────────── */
  function formatElapsed(seconds) {
    const s = Math.max(1, Math.round(Number(seconds) || 0));
    if (s < 60) return `${s} 秒`;
    return `${Math.floor(s / 60)} 分 ${s % 60} 秒`;
  }

  function renderResultError() {
    const el = $("result-error");
    el.hidden = !state.resultError;
    el.textContent = state.resultError || "";
  }

  function renderResult() {
    const r = state.result;
    if (!r) return;
    setText("result-title-name", r.title);
    setText("result-summary", r.summary);
    const img = $("result-preview");
    img.src = r.preview_url;
    img.alt = `${r.world_name} 的等轴测预览：${r.style_label}风格，${r.vision}`;
    const cryptNote = r.card && r.card.crypt && r.card.crypt.enabled ? " · 含地下石墓室" : "";
    setText("result-caption", `${r.style_label} · ${r.scale_label}方案${cryptNote}`);
    setText("result-world-name", r.world_name);
    setText("result-style-line", `${r.style_label} · ${r.roof_style === "dome" ? "古典穹顶" : "尖顶山墙"} · ${r.scale_label}`);
    setText("result-palette-line", r.palette_direction);
    const modMats = Array.isArray(r.mod_materials) ? r.mod_materials : [];
    const modLine = $("result-mod-line");
    if (modLine) {
      modLine.hidden = modMats.length === 0;
      if (modMats.length) {
        const names = modMats.map((m) => m.zh || m.name).join("、");
        setText("result-mod-text", `${Number(r.mod_blocks_total).toLocaleString("zh-CN")} 个方块 · ${modMats.length} 种材质（${names}）`);
      }
    }
    setText("result-blocks", Number(r.blocks_total).toLocaleString("zh-CN"));
    setText("result-materials", String(r.materials_count));
    setText("result-time", formatElapsed(r.elapsed_s));
    $("result-preview-link").href = r.preview_url;
    $("result-showcase-link").href = r.showcase_url;
    setText("result-path", r.world_dir);
    renderResultError();
  }

  function returnToCompose({ reset }) {
    pollToken += 1;
    state.phase = "compose";
    state.card = null;
    state.plan = null;
    state.result = null;
    state.job = null;
    state.jobId = null;
    state.buildError = "";
    state.planError = "";
    state.resultError = "";
    state.revisionOrigin = "review";
    progressSignature = "";
    if (reset) {
      wish.value = "";
      imageWish.value = "";
      state.lastText = "";
      clearWishError();
      levelInputs.forEach((input) => { input.checked = input.value === "mood"; });
      syncLevelStyles();
      clearReference();
      reviewFeedback.value = "";
      resultFeedback.value = "";
      $("result-preview").removeAttribute("src");
      $("plan-preview").removeAttribute("src");
      setMode("text");
    }
    clearWishError();
    clearImageError();
    setReviewError("");
    renderPlanError();
    renderResultError();
    updateCount();
    updateImageCount();
    renderPhase();
    window.requestAnimationFrame(() => {
      if (state.mode === "image") {
        if (state.imageDataUrl) imageWish.focus({ preventScroll: false });
        else refFile.focus({ preventScroll: false });
      } else {
        wish.focus({ preventScroll: false });
        wish.setSelectionRange(wish.value.length, wish.value.length);
      }
    });
  }

  $("again-btn").addEventListener("click", () => {
    returnToCompose({ reset: true });
    announce("已清空输入与参考图，可以开始设计一座新建筑。");
  });
  $("revise-done-btn").addEventListener("click", () => {
    if (state.phase !== "done") return;
    resultFeedback.focus({ preventScroll: false });
    resultFeedback.scrollIntoView({ block: "center", behavior: reduceMotion ? "auto" : "smooth" });
  });

  /* ── save library: only AI-Builder-marked worlds ─────────────────── */
  const vaultDialog = $("saves-dialog");
  const vaultDetailDialog = $("vault-detail-dialog");
  const vaultConfirmDialog = $("vault-confirm-dialog");
  const vaultList = $("vault-list");
  const vaultRenameInput = $("vault-rename-input");
  const vaultSubmit = $("vault-confirm-submit");
  const vaultCancel = $("vault-confirm-cancel");
  const vault = {
    busy: false, action: "", save: null, submitLabel: "", focusAfterClose: true,
    detailSave: null, selectedName: "", focusDetailAfterClose: true,
  };
  const JOB_PHASES = new Set(["parsing", "revising", "planning", "building"]);

  function makeEl(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text != null) node.textContent = String(text);
    return node;
  }

  function openModal(dialog) {
    if (dialog.open) return;
    if (typeof dialog.showModal === "function") dialog.showModal();
    else dialog.setAttribute("open", "");
  }

  function closeModal(dialog) {
    if (!dialog.open) return;
    if (typeof dialog.close === "function") dialog.close();
    else {
      dialog.removeAttribute("open");
      dialog.dispatchEvent(new Event("close"));
    }
  }

  function formatSavedAt(value) {
    if (!value) return "";
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return "";
    try {
      return new Intl.DateTimeFormat("zh-CN", {
        year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hour12: false,
      }).format(date);
    } catch (_) {
      return "";
    }
  }

  function updateVaultBadge() {
    const badge = $("saves-count");
    if (!badge) return;
    if (state.savesLoaded) {
      badge.hidden = false;
      badge.textContent = state.saves.length > 99 ? "99+" : String(state.saves.length);
      $("saves-open-btn").title = `工坊存档库：${state.saves.length} 座工坊存档，点击查看与修改`;
    } else {
      badge.hidden = true;
      $("saves-open-btn").title = "查看工坊落成的存档";
    }
  }

  function vaultFactValues(save) {
    const values = [
      `${Number(save.blocks_total || 0).toLocaleString("zh-CN")} 个方块`,
      `${Number(save.materials_count || 0)} 种材料`,
    ];
    if (save.style_label) values.push(save.style_label);
    if (save.scale_label) values.push(`${save.scale_label}规模`);
    return values;
  }

  function buildVaultItem(save) {
    const item = makeEl("li", "vault-item");
    item.dataset.save = save.name;
    if (vault.selectedName === save.name) item.classList.add("is-selected");

    // The whole card is one real button. Actions live in the detail workbench
    // so there is a single, obvious way in and no nested-button ambiguity.
    const entry = makeEl("button", "vault-entry");
    entry.type = "button";
    entry.dataset.save = save.name;
    entry.setAttribute("aria-haspopup", "dialog");
    entry.setAttribute("aria-label", `打开存档「${save.name}」的详情与修改选项`);
    entry.addEventListener("click", () => openVaultDetail(save));

    const thumb = makeEl("span", "vault-thumb");
    if (save.preview_url) {
      const img = document.createElement("img");
      img.src = save.preview_url;
      img.alt = `${save.name} 的等轴测预览`;
      img.width = 1064;
      img.height = 772;
      img.loading = "lazy";
      img.decoding = "async";
      thumb.appendChild(img);
    } else {
      thumb.appendChild(makeEl("span", "vault-thumb-empty", "暂无预览"));
    }
    thumb.appendChild(makeEl("span", `vault-state ${save.has_snapshot ? "is-editable" : "is-readonly"}`,
      save.has_snapshot ? "可修改建筑" : "仅管理存档"));

    const body = makeEl("span", "vault-item-body");
    const head = makeEl("span", "vault-item-head");
    const titleWrap = makeEl("span", "vault-title-wrap");
    titleWrap.appendChild(makeEl("span", "vault-name", save.name));
    if (save.renamed && save.original_name) {
      titleWrap.appendChild(makeEl("span", "vault-origin", `工坊原名：${save.original_name}`));
    }
    head.appendChild(titleWrap);
    if (Array.isArray(save.requires_mods) && save.requires_mods.length) {
      head.appendChild(makeEl("span", "vault-mod-tag", "需异天庄模组"));
    }
    body.appendChild(head);

    body.appendChild(makeEl("span", "vault-summary", save.summary || "这座存档没有留下文字摘要。"));
    const facts = makeEl("span", "vault-facts");
    vaultFactValues(save).forEach((value) => facts.appendChild(makeEl("span", "vault-fact", value)));
    body.appendChild(facts);

    const dateText = formatSavedAt(save.written_at);
    body.appendChild(makeEl("span", "vault-date", dateText ? `落成于 ${dateText}` : "工坊落成存档"));

    const openRow = makeEl("span", "vault-open-row");
    openRow.appendChild(makeEl("span", "vault-open-label", save.has_snapshot ? "查看详情 · 修改建筑" : "查看详情 · 管理存档"));
    const arrow = makeEl("span", "vault-open-arrow", "→");
    arrow.setAttribute("aria-hidden", "true");
    openRow.appendChild(arrow);
    body.appendChild(openRow);

    entry.append(thumb, body);
    item.appendChild(entry);
    return item;
  }

  function syncVaultSelection() {
    vaultList.querySelectorAll(".vault-item").forEach((item) => {
      item.classList.toggle("is-selected", item.dataset.save === vault.selectedName);
    });
  }

  function updateVaultDetailControls() {
    const save = vault.detailSave;
    if (!save) return;
    const locked = JOB_PHASES.has(state.phase) || vault.busy;
    const modify = $("vault-op-modify");
    const badge = $("vault-op-modify-badge");
    modify.disabled = locked || !save.has_snapshot;
    badge.hidden = !save.has_snapshot || locked;
    if (!save.has_snapshot) {
      setText("vault-op-modify-title", "这座存档没有可编辑快照");
      setText("vault-op-modify-desc", "它没有保存可编辑的需求卡，因此无法取回工作台修改建筑；仍然可以改名或删除。");
      setText("vault-op-modify-cta", "无法取回需求卡修改");
      modify.title = "这个存档没有保存可编辑的设计快照。";
    } else if (locked) {
      setText("vault-op-modify-title", "修改这座建筑");
      setText("vault-op-modify-desc", "工坊正在处理任务，完成后再回来取回需求卡修改；也可以稍后改名或删除。");
      setText("vault-op-modify-cta", "暂时不可操作");
      modify.title = "工坊正在处理任务，请稍后再试。";
    } else {
      setText("vault-op-modify-title", "修改这座建筑");
      setText("vault-op-modify-desc", "取回需求卡到工作台；补充或修改要求并确认后，会生成新方案并施工成新存档，原存档不会被覆盖。");
      setText("vault-op-modify-cta", "取回需求卡，去修改");
      modify.title = "把这座建筑的需求卡取回工作台继续修改。";
    }
    const rename = $("vault-op-rename");
    const remove = $("vault-op-delete");
    rename.disabled = locked;
    remove.disabled = locked;
    rename.title = locked ? "工坊正在处理任务，请稍后再试。" : "只修改存档名、文件夹名和游戏内世界名，不改变建筑。";
    remove.title = locked ? "工坊正在处理任务，请稍后再试。" : "永久删除这个工坊存档，删除前会再次确认。";
    const note = $("vault-detail-lock-note");
    note.hidden = !locked;
    note.textContent = locked ? "工坊正在处理任务，完成后再来整理存档。" : "";
  }

  function renderVaultDetail(save) {
    if (!save || !vaultDetailDialog) return;
    const saves = Array.isArray(state.saves) ? state.saves : [];
    const index = saves.findIndex((item) => item.name === save.name);
    setText("vault-detail-position", index >= 0 ?
      `已选存档 ${String(index + 1).padStart(2, "0")} / ${String(saves.length).padStart(2, "0")}` : "已选存档");
    setText("vault-detail-title", save.name);
    const originEl = $("vault-detail-origin");
    const hasOrigin = Boolean(save.renamed && save.original_name);
    originEl.hidden = !hasOrigin;
    originEl.textContent = hasOrigin ? `工坊原名：${save.original_name}` : "";

    const preview = $("vault-detail-preview");
    const img = $("vault-detail-preview-img");
    const empty = $("vault-detail-preview-empty");
    if (save.preview_url) {
      img.src = save.preview_url;
      img.alt = `${save.name} 的等轴测预览`;
      img.hidden = false;
      empty.hidden = true;
      preview.classList.remove("is-empty");
    } else {
      img.removeAttribute("src");
      img.alt = "";
      img.hidden = true;
      empty.hidden = false;
      preview.classList.add("is-empty");
    }
    setText("vault-detail-summary", save.summary || "这座存档没有留下文字摘要。");
    const facts = $("vault-detail-facts");
    facts.replaceChildren();
    vaultFactValues(save).forEach((value) => facts.appendChild(makeEl("span", "vault-fact", value)));
    const dateText = formatSavedAt(save.written_at);
    $("vault-detail-date").textContent = dateText ? `落成于 ${dateText}` : "工坊落成存档";
    const palette = typeof save.palette_direction === "string" ? save.palette_direction.trim() : "";
    const paletteEl = $("vault-detail-palette");
    paletteEl.hidden = !palette;
    paletteEl.textContent = palette ? `配色方向：${palette}` : "";
    const mods = Array.isArray(save.requires_mods) ? save.requires_mods.filter(Boolean) : [];
    const modsEl = $("vault-detail-mods");
    modsEl.hidden = mods.length === 0;
    modsEl.textContent = mods.length ? `进入游戏所需模组：${mods.join("、")}` : "";
    updateVaultDetailControls();
  }

  function openVaultDetail(save) {
    if (!vaultDetailDialog || vault.busy) return;
    vault.detailSave = save;
    vault.selectedName = save.name;
    syncVaultSelection();
    renderVaultDetail(save);
    openModal(vaultDetailDialog);
    window.setTimeout(() => {
      if (!vaultDetailDialog.open) return;
      const primary = $("vault-op-modify");
      (primary.disabled ? $("vault-detail-close-btn") : primary).focus({ preventScroll: false });
    }, 0);
  }

  function closeVaultDetail() {
    if (vault.busy) return;
    closeModal(vaultDetailDialog);
  }

  function renderVault() {
    if (!vaultDialog) return;
    if (vault.selectedName && !state.saves.some((save) => save.name === vault.selectedName)) {
      vault.selectedName = "";
    }
    vaultList.replaceChildren();
    const errorEl = $("vault-error");
    errorEl.hidden = !state.vaultError;
    errorEl.textContent = state.vaultError || "";
    const loading = $("vault-loading");
    loading.hidden = !(state.savesLoading && state.saves.length === 0);
    const empty = $("vault-empty");
    empty.hidden = !(state.savesLoaded && !state.savesLoading && state.saves.length === 0 && !state.vaultError);
    vaultList.hidden = state.saves.length === 0;
    state.saves.forEach((save) => vaultList.appendChild(buildVaultItem(save)));
    setText("vault-count", String(state.saves.length));
    const refresh = $("vault-refresh-btn");
    refresh.disabled = state.savesLoading || vault.busy;
    refresh.textContent = state.savesLoading ? "刷新中…" : "刷新列表";
  }

  async function loadSaves({ quiet = false } = {}) {
    if (state.savesLoading) return;
    state.savesLoading = true;
    if (!quiet) state.vaultError = "";
    renderVault();
    try {
      const data = await api("/api/saves");
      state.saves = Array.isArray(data.saves) ? data.saves : [];
      state.savesLoaded = true;
      state.vaultError = "";
    } catch (error) {
      state.vaultError = error.message || "读取存档库没有成功，请稍后重试。";
    } finally {
      state.savesLoading = false;
      renderVault();
      updateVaultBadge();
    }
  }

  function openVault() {
    state.vaultError = "";
    vault.focusAfterClose = true;
    openModal(vaultDialog);
    renderVault();
    loadSaves();
  }

  function closeVault() {
    closeModal(vaultDialog);
  }

  function openVaultConfirm(action, save) {
    if (JOB_PHASES.has(state.phase) || vault.busy) return;
    vault.action = action;
    vault.save = save;
    const renameField = $("vault-rename-field");
    const errorEl = $("vault-confirm-error");
    errorEl.hidden = true;
    errorEl.textContent = "";
    vaultRenameInput.removeAttribute("aria-invalid");
    renameField.hidden = action !== "rename";
    if (action === "restore") {
      $("vault-confirm-kicker").textContent = "修改这座建筑";
      $("vault-confirm-title").textContent = `取回「${save.name}」的需求卡？`;
      $("vault-confirm-message").textContent = "取回后你会回到需求卡确认页，可以补充或修改要求。原存档不会被改动；之后确认方案并施工，会另存为一个新的工坊存档。当前页面里尚未落成的输入或方案会被替换。";
      vaultSubmit.textContent = "取回需求卡，去修改";
      vaultSubmit.className = "btn btn-primary";
      vaultCancel.textContent = "暂不修改";
      vaultRenameInput.value = "";
    } else if (action === "rename") {
      $("vault-confirm-kicker").textContent = "给存档改名";
      $("vault-confirm-title").textContent = "换一个更好记的名字";
      $("vault-confirm-message").textContent = "只修改存档的显示名、文件夹名和游戏内世界名；建筑本身不会被重建或改动。";
      vaultSubmit.textContent = "保存新名字";
      vaultSubmit.className = "btn btn-primary";
      vaultCancel.textContent = "先不改";
      vaultRenameInput.value = save.name;
    } else {
      $("vault-confirm-kicker").textContent = "删除存档";
      $("vault-confirm-title").textContent = `永久删除「${save.name}」？`;
      $("vault-confirm-message").textContent = "删除后，这个存档和里面的建筑会从磁盘永久移除，无法撤销。其他工坊存档和玩家自建世界不受影响。";
      vaultSubmit.textContent = "永久删除";
      vaultSubmit.className = "btn btn-danger";
      vaultCancel.textContent = "保留存档";
      vaultRenameInput.value = "";
    }
    openModal(vaultConfirmDialog);
    window.setTimeout(() => {
      if (action === "rename") {
        vaultRenameInput.focus({ preventScroll: false });
        vaultRenameInput.select();
      } else {
        vaultSubmit.focus({ preventScroll: false });
      }
    }, 0);
  }

  function showVaultConfirmError(message) {
    const errorEl = $("vault-confirm-error");
    errorEl.textContent = message || "操作没有成功，请稍后重试。";
    errorEl.hidden = false;
    if (vault.action === "rename") vaultRenameInput.setAttribute("aria-invalid", "true");
  }

  function setVaultBusy(busy) {
    vault.busy = busy;
    vaultCancel.disabled = busy;
    vaultSubmit.disabled = busy;
    if (busy) {
      vault.submitLabel = vaultSubmit.textContent;
      vaultSubmit.textContent = "正在处理…";
    } else if (vault.submitLabel) {
      vaultSubmit.textContent = vault.submitLabel;
    }
    renderVault();
    updateVaultDetailControls();
  }

  function applyRestoredSave(data) {
    pollToken += 1;
    state.phase = "review";
    state.card = data.card;
    state.plan = null;
    state.result = null;
    state.job = null;
    state.jobId = null;
    state.buildError = "";
    state.planError = "";
    state.resultError = "";
    state.revisionOrigin = "review";
    progressSignature = "";
    reviewFeedback.value = "";
    resultFeedback.value = "";
    setReviewError("");
    renderPlanError();
    renderResultError();
    vault.focusAfterClose = false;
    vault.focusDetailAfterClose = false;
    vault.action = "";
    vault.save = null;
    vault.detailSave = null;
    vault.selectedName = "";
    closeModal(vaultConfirmDialog);
    closeModal(vaultDetailDialog);
    closeVault();
    renderReview();
    renderPhase();
    focusHeading("review-title");
    announce(`已从存档库取回「${data.save.name}」的需求卡，可以继续修改。原存档没有被改动。`);
  }

  async function submitVaultConfirm(event) {
    event.preventDefault();
    if (vault.busy || !vault.action || !vault.save) return;
    const action = vault.action;
    const save = vault.save;
    let url = "/api/saves/restore";
    let payload = { name: save.name };
    if (action === "rename") {
      const newName = vaultRenameInput.value.trim();
      if (!newName) {
        showVaultConfirmError("请给存档写一个名字。");
        vaultRenameInput.focus({ preventScroll: false });
        return;
      }
      if (newName === save.name) {
        showVaultConfirmError("新名字和当前名称相同，不需要修改。");
        vaultRenameInput.focus({ preventScroll: false });
        return;
      }
      url = "/api/saves/rename";
      payload = { name: save.name, new_name: newName };
    } else if (action === "delete") {
      url = "/api/saves/delete";
    }
    const errorEl = $("vault-confirm-error");
    errorEl.hidden = true;
    errorEl.textContent = "";
    vaultRenameInput.removeAttribute("aria-invalid");
    setVaultBusy(true);
    try {
      const data = await api(url, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      if (action === "restore") {
        if (!data || !data.card || typeof data.card !== "object") throw new Error("工坊返回的需求卡不完整，请稍后重试。");
        applyRestoredSave(data);
      } else {
        closeModal(vaultConfirmDialog);
        vault.action = "";
        vault.save = null;
        vault.focusDetailAfterClose = false;
        vault.detailSave = null;
        vault.selectedName = action === "rename" ? data.save.name : "";
        closeModal(vaultDetailDialog);
        await loadSaves();
        announce(action === "rename" ? `存档已改名为「${data.save.name}」。` : `已永久删除工坊存档「${data.deleted}」。`);
        $("vault-close-btn").focus({ preventScroll: false });
      }
    } catch (error) {
      showVaultConfirmError(error.message || "操作没有成功，请稍后重试。");
    } finally {
      setVaultBusy(false);
    }
  }

  $("saves-open-btn").addEventListener("click", openVault);
  $("vault-close-btn").addEventListener("click", closeVault);
  $("vault-empty-close-btn").addEventListener("click", closeVault);
  $("vault-refresh-btn").addEventListener("click", () => loadSaves());
  $("vault-detail-close-btn").addEventListener("click", closeVaultDetail);
  $("vault-op-modify").addEventListener("click", () => {
    if (vault.detailSave) openVaultConfirm("restore", vault.detailSave);
  });
  $("vault-op-rename").addEventListener("click", () => {
    if (vault.detailSave) openVaultConfirm("rename", vault.detailSave);
  });
  $("vault-op-delete").addEventListener("click", () => {
    if (vault.detailSave) openVaultConfirm("delete", vault.detailSave);
  });
  $("vault-confirm-form").addEventListener("submit", submitVaultConfirm);
  vaultCancel.addEventListener("click", () => {
    if (!vault.busy) closeModal(vaultConfirmDialog);
  });
  vaultConfirmDialog.addEventListener("cancel", (event) => {
    if (vault.busy) event.preventDefault();
  });
  vaultConfirmDialog.addEventListener("close", () => {
    if (vault.busy) return;
    const action = vault.action;
    vault.action = "";
    vault.save = null;
    if (action && vaultDetailDialog.open) {
      const target = action === "rename" ? $("vault-op-rename") :
        action === "delete" ? $("vault-op-delete") : $("vault-op-modify");
      target.focus({ preventScroll: false });
    }
  });
  vaultDetailDialog.addEventListener("cancel", (event) => {
    if (vault.busy) event.preventDefault();
  });
  vaultDetailDialog.addEventListener("close", () => {
    if (vault.focusDetailAfterClose) {
      const target = Array.from(vaultList.querySelectorAll(".vault-entry"))
        .find((button) => button.dataset.save === vault.selectedName);
      if (target) target.focus({ preventScroll: false });
    }
    vault.focusDetailAfterClose = true;
  });
  vaultDetailDialog.addEventListener("click", (event) => {
    if (event.target === vaultDetailDialog && !vault.busy) closeVaultDetail();
  });
  vaultDialog.addEventListener("close", () => {
    if (vault.focusAfterClose) $("saves-open-btn").focus({ preventScroll: false });
    vault.focusAfterClose = true;
  });
  vaultDialog.addEventListener("click", (event) => {
    if (event.target === vaultDialog && !vault.busy) closeVault();
  });

  /* ── health chip ─────────────────────────────────────────────────── */
  let healthBusy = false;
  async function checkHealth() {
    if (healthBusy) return;
    healthBusy = true;
    const chip = $("model-status");
    try {
      const health = await api("/api/health");
      if (health.model_online) {
        chip.dataset.state = "online";
        setText("model-status-text", "本地模型在线");
        chip.title = `${health.model_label || "本地模型"} · 仅在本机运行`;
      } else {
        chip.dataset.state = "offline";
        setText("model-status-text", "本地模型未连接");
        chip.title = "请先运行 start-model.ps1 启动本地模型";
      }
    } catch (_) {
      chip.dataset.state = "offline";
      setText("model-status-text", "工坊服务未连接");
      chip.title = "本地网页服务没有响应，请刷新页面或重新启动网页服务";
    } finally {
      healthBusy = false;
    }
  }

  updateCount();
  updateImageCount();
  syncLevelStyles();
  renderReferencePicker();
  setMode("text");
  renderPhase();
  updateVaultBadge();
  loadSaves({ quiet: true });
  checkHealth();
  window.setInterval(checkHealth, 15000);
})();
