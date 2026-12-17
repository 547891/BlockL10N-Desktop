/* AI 皮肤工坊：AI 逐像素作画 / 风格参考 / 像素级编辑器 */
(function () {
  const { $, $$ } = Q;
  const { escapeHtml: esc, icon, toast, confirmBox, emptyState, fmtTime } = UI;

  const SIZE = 64;
  const SCALE = 8;           // 画布显示 512×512
  const RECENT_KEY = "blockl10n.skin.recent";

  const COLOR_LABEL = {
    skin: "皮肤", hair: "头发", top: "上衣", bottom: "裤子",
    shoes: "鞋", accent: "点缀", eye: "眼睛", mouth: "嘴",
  };

  const Skin = {
    // 运行时状态
    sid: null,
    data: null,
    poll: null,
    saveTimer: null,
    dollTimer: null,
    dirty: false,
    saving: false,
    mut: 0,
    _again: false,
    tool: "pen",
    brush: 1,
    color: "#d9b45b",
    showGrid: true,
    undo: [],
    redo: [],
    drawing: false,
    _eraseDrag: false,
    lastPaint: null,
    off: null,
    octx: null,
    canvas: null,
    ctx: null,
    grid: null,
    gctx: null,
    _key: null,
    _click: null,
    _ctx: null,

    cleanup() {
      this.flush();
      clearTimeout(this.poll);
      clearTimeout(this.saveTimer);
      clearTimeout(this.dollTimer);
      this.poll = null;
      this.saveTimer = null;
      this.dollTimer = null;
      this.sid = null;
      this.data = null;
      this.drawing = false;
      this.off = null;
      this.dirty = false;
      this._again = false;
      if (this._key) {
        window.removeEventListener("keydown", this._key);
        this._key = null;
      }
      if (this._click) {
        const v = $("#view");
        if (v) v.removeEventListener("click", this._click);
        this._click = null;
      }
      if (this._palClick) {
        const v = $("#view");
        if (v) v.removeEventListener("click", this._palClick);
        this._palClick = null;
      }
      if (this._ctx) {
        const v = $("#view");
        if (v) v.removeEventListener("contextmenu", this._ctx);
        this._ctx = null;
      }
    },

    async render(id) {
      if (id) return this.renderEditor(id);
      return this.renderHome();
    },

    // ---------------------------------------------------------------- 首页

    async renderHome() {
      const view = $("#view");
      const [tpl, list] = await Promise.all([
        API.get("/api/skins/templates"),
        API.get("/api/skins"),
      ]);
      const templates = tpl.items || [];
      const items = list.items || [];

      view.innerHTML = `
      <div class="page-head">
        <div>
          <div class="eyebrow">SKIN STUDIO</div>
          <h1 style="margin-top:10px">皮肤工坊</h1>
          <p class="sub">写一句描述，AI 逐像素画出 64×64 双层皮肤：底层 36 个面 + 帽子/外套/袖口/裤腿 6 块外层。右边是 3D 预览，可拖动旋转、滚轮放大。</p>
        </div>
        <div class="badge gold">${templates.length} 套模板</div>
      </div>

      <div class="panel tick-card skin-gen">
        <div class="panel-head"><h3>${icon("wand")} AI 画皮肤</h3><span class="badge gold">TEXT → SKIN</span></div>
        <div class="panel-body">
          <div class="field">
            <label>皮肤主题</label>
            <textarea class="textarea" id="skin-prompt" rows="3"
              placeholder="例如：常年在雪原狩猎的银发女猎手，披狼皮斗篷，眼睛是淡金色"></textarea>
          </div>
          <div class="skin-gen-row">
            <div class="field">
              <label>风格参考（可选）</label>
              <select class="select" id="skin-template">
                <option value="">不参考，从零画</option>
                ${templates.map((t) => `<option value="${t.id}">${esc(t.name)} · ${esc(t.tag)}</option>`).join("")}
              </select>
            </div>
            <div class="field">
              <label>名字（可选）</label>
              <input class="input" id="skin-name" maxlength="24" placeholder="留空由 AI 起名">
            </div>
            <button class="btn btn-primary" id="btn-skin-gen">${icon("play")} 生成皮肤</button>
          </div>
          <div class="hint">选一个风格参考，AI 会借鉴它的气质和配色倾向，画面仍从零绘制；不选则完全按你的描述原创。</div>
        </div>
      </div>

      <div class="section-head">
        <h2>模板库</h2>
        <span>点「照这个画」让 AI 参考它出一张，或「改这个风格」再补一句主题</span>
      </div>
      <div class="skin-tpl-grid">
        ${templates.map((t) => `
          <div class="skin-tpl">
            <div class="st-art">
              <div class="st-swatch">
                ${(t.colors || []).concat(t.colors || []).slice(0, 9).map((c, i) =>
                  `<i style="background:${c};opacity:${i % 3 === 0 ? 1 : i % 3 === 1 ? .82 : .62}"></i>`).join("")}
              </div>
              <span class="st-note">配色参考</span>
            </div>
            <div class="st-meta">
              <div class="st-name">${esc(t.name)}</div>
              <div class="st-tag">${esc(t.tag)}</div>
            </div>
            <div class="st-colors">
              ${t.colors.map((c) => `<i style="background:${c}"></i>`).join("")}
            </div>
            <div class="st-actions">
              <button class="btn btn-sm" data-tpl-use="${t.id}">照这个画</button>
              <button class="btn btn-sm btn-ghost" data-tpl-pick="${t.id}">改这个风格</button>
            </div>
          </div>`).join("")}
      </div>

      <div class="section-head">
        <h2>我的皮肤</h2>
        <span>${items.length ? items.length + " 个" : "还没有作品"}</span>
      </div>
      ${items.length ? `<div class="skin-grid">${items.map((s) => `
        <div class="skin-card" data-open="${s.id}">
          <div class="sc-art">
            ${s.png ? Skin3D.html(s.png, "", { size: "sm", live: false, spin: false }) : `<span class="sc-empty">${icon("image")}</span>`}
            ${s.status === "generating" ? `<span class="sc-status">${s.retouching ? "AI 修改中" : "生成中"}</span>` : ""}
            ${s.status === "error" ? `<span class="sc-status err">失败</span>` : ""}
          </div>
          <div class="sc-meta">
            <div class="sc-name">${esc(s.name)}</div>
            <div class="sc-sub">${fmtTime(s.updated_at)}</div>
          </div>
          <div class="sc-actions">
            <button class="btn btn-sm" data-open-btn="${s.id}">${icon("code")} 编辑</button>
            ${s.png ? `<a class="btn btn-sm btn-ghost" href="${s.png}${s.png.includes("?") ? "&" : "?"}download=1">${icon("download")}</a>` : ""}
            <button class="btn btn-sm btn-ghost icon-only" data-del="${s.id}" title="删除">${icon("trash")}</button>
          </div>
        </div>`).join("")}</div>`
        : emptyState("image", "还没有皮肤", "写一句描述让 AI 从零画一个，或从上面的风格参考起步。")}

      <div class="panel tick-card" style="margin-top:22px">
        <div class="panel-body skin-note">
          ${icon("help")}
          <div>
            <b>怎么改？</b> 进入编辑器后左键画、右键擦，支持填充、吸管、撤销；改完自动保存。
            导出的 PNG 可以直接丢进 <span class="mono">.minecraft/resourcepacks</span> 或基岩版的皮肤选择器。
          </div>
        </div>
      </div>`;

      Skin3D.mountAll(view);
      this.bindHome(templates);
    },

    bindHome(templates) {
      const view = $("#view");
      if (this._click) view.removeEventListener("click", this._click);
      this._click = async (e) => {
        if (e.target.closest("a[href]")) return; // 下载链接交给浏览器
        const use = e.target.closest("[data-tpl-use]");
        const pick = e.target.closest("[data-tpl-pick]");
        const openBtn = e.target.closest("[data-open-btn]");
        const del = e.target.closest("[data-del]");
        const card = e.target.closest("[data-open]");

        if (use) {
          e.stopPropagation();
          await this.create({ template_id: use.dataset.tplUse });
          return;
        }
        if (pick) {
          e.stopPropagation();
          const t = templates.find((x) => x.id === pick.dataset.tplPick);
          const sel = $("#skin-template");
          if (sel) sel.value = pick.dataset.tplPick;
          const input = $("#skin-prompt");
          if (input) {
            input.focus();
            input.scrollIntoView({ behavior: "smooth", block: "center" });
            if (t && !input.value.trim()) input.placeholder = `例如：把「${t.name}」改成深海主题，加一点荧光…`;
          }
          toast(`已把「${t ? t.name : "模板"}」设为风格参考`, "info");
          return;
        }
        if (del) {
          e.stopPropagation();
          if (!(await confirmBox("删除皮肤", "删除后无法恢复，确定吗？", "删除", true))) return;
          try {
            await API.del(`/api/skins/${del.dataset.del}`);
            toast("已删除", "ok");
            await this.renderHome();
          } catch (err) { toast(err.message, "err"); }
          return;
        }
        if (openBtn) {
          e.stopPropagation();
          location.hash = `#/skin/${openBtn.dataset.openBtn}`;
          return;
        }
        if (card) {
          location.hash = `#/skin/${card.dataset.open}`;
        }
      };
      view.addEventListener("click", this._click);
      this._key = (e) => {
        if (e.key === "Enter" && (e.ctrlKey || e.metaKey) && $("#skin-prompt")) {
          e.preventDefault();
          $("#btn-skin-gen")?.click();
        }
      };
      window.addEventListener("keydown", this._key);

      $("#btn-skin-gen")?.addEventListener("click", () => {
        const prompt = ($("#skin-prompt")?.value || "").trim();
        const template_id = $("#skin-template")?.value || "";
        const name = ($("#skin-name")?.value || "").trim();
        if (!prompt && !template_id) {
          toast("写一句皮肤主题，或选一个模板", "warn");
          return;
        }
        this.create({ prompt, template_id, name });
      });
    },

    async create(payload) {
      const btn = $("#btn-skin-gen");
      if (btn) { btn.disabled = true; btn.innerHTML = `<span class="spinner"></span> 处理中…`; }
      try {
        const res = await API.post("/api/skins", payload);
        location.hash = `#/skin/${res.id}`;
      } catch (e) {
        toast(e.message, "err");
        if (btn) { btn.disabled = false; btn.innerHTML = `${icon("play")} 生成皮肤`; }
      }
    },

    // ---------------------------------------------------------------- 编辑器

    async renderEditor(id) {
      const view = $("#view");
      let data;
      try {
        data = await API.get(`/api/skins/${id}`);
      } catch (e) {
        view.innerHTML = `<div class="panel"><div class="panel-body">
          <h2 style="font-size:16px">皮肤不存在</h2>
          <p class="muted" style="margin-top:8px">${esc(e.message)}</p>
          <a class="btn" href="#/skin" style="margin-top:14px">${icon("chevron")} 返回皮肤工坊</a>
        </div></div>`;
        return;
      }

      if (data.status === "generating") {
        this.sid = id;
        const retouching = data.retouching;
        view.innerHTML = `<div class="skin-loading">
          <span class="spinner"></span>
          <h2>${retouching ? "AI 正在按你的要求修改皮肤…" : "AI 正在逐像素作画…"}</h2>
          <p>${esc(data.prompt || (retouching ? "局部修改中" : "正在逐格铺色"))}</p>
          <div class="skin-loading-bar"><i></i></div>
          <p class="muted" id="skin-loading-tip">${retouching ? "只重画被点名的部位，其余保持原样，通常 10–30 秒" : "六个部位、三十六个面逐个画，通常 10–30 秒"}</p>
        </div>`;
        this.poll = setTimeout(() => this.renderEditor(id), 1200);
        return;
      }

      if (data.status === "error") {
        this.sid = id;
        view.innerHTML = `<div class="panel tick-card" style="max-width:640px">
          <div class="panel-head"><h3>${icon("alert")} 生成失败</h3></div>
          <div class="panel-body">
            <div class="warnbox">${icon("alert")}<span>${esc(data.error || "未知错误")}</span></div>
            ${UI.diagHtml(data.error_detail)}
            <p class="muted" style="margin:14px 0 0;font-size:12px">
              若诊断里显示「返回的是网页」，多为地址填成了网站首页或被防火墙拦截；显示「空响应」多为网络被重置或中转站限流。
            </p>
            <div style="display:flex;gap:8px;margin-top:16px">
              <a class="btn" href="#/settings">${icon("gear")} 去设置</a>
              <a class="btn btn-ghost" href="#/skin">返回工坊</a>
            </div>
          </div>
        </div>`;
        return;
      }

      this.sid = id;
      this.data = data;
      this.dirty = false;
      this.mut = 0;
      this._again = false;
      this.saving = false;
      this.undo = [];
      this.redo = [];

      view.innerHTML = `
      <div class="page-head skin-editor-head">
        <div>
          <div class="eyebrow">SKIN EDITOR</div>
          <h1 style="margin-top:10px" id="sk-title">${esc(data.name)}</h1>
          <p class="sub" id="sk-sub">${esc(data.notes || data.recipe?.details || data.prompt || "64×64 标准皮肤")}</p>
        </div>
        <div class="skin-head-actions">
          <span class="skin-save-state" id="sk-save-state">已保存</span>
          <a class="btn" id="sk-export" href="/api/skins/${id}/png?download=1&v=${data.version}">${icon("download")} 导出 PNG</a>
          <button class="btn btn-primary" id="sk-save">${icon("save")} 保存</button>
        </div>
      </div>

      <div class="skin-editor">
        <div class="skin-main">
          <div class="skin-toolbar">
            <div class="st-tools">
              <button class="skin-tool active" data-tool="pen" title="画笔 (B)">${icon("brush")}<span>画笔</span></button>
              <button class="skin-tool" data-tool="eraser" title="橡皮 (E)">${icon("eraser")}<span>橡皮</span></button>
              <button class="skin-tool" data-tool="picker" title="吸管 (I)">${icon("picker")}<span>吸管</span></button>
              <button class="skin-tool" data-tool="fill" title="填充 (G)">${icon("fill")}<span>填充</span></button>
            </div>
            <div class="st-sep"></div>
            <div class="st-tools">
              <button class="skin-tool" id="sk-undo" title="撤销 Ctrl+Z">${icon("undo")}</button>
              <button class="skin-tool" id="sk-redo" title="重做 Ctrl+Shift+Z">${icon("redo")}</button>
            </div>
            <div class="st-sep"></div>
            <div class="st-brush" id="sk-brush">
              <button class="active" data-brush="1">1px</button>
              <button data-brush="2">2px</button>
              <button data-brush="4">4px</button>
            </div>
            <div class="st-sep"></div>
            <label class="st-color" title="画笔颜色">
              <input type="color" id="sk-color" value="${this.color}">
              <span id="sk-color-hex">${this.color.toUpperCase()}</span>
            </label>
            <button class="skin-tool active" id="sk-grid" title="显示网格">${icon("grid")}<span>网格</span></button>
          </div>

          <div class="skin-stage" id="sk-stage">
            <canvas id="sk-canvas" width="${SIZE * SCALE}" height="${SIZE * SCALE}"></canvas>
            <canvas id="sk-grid-canvas" width="${SIZE * SCALE}" height="${SIZE * SCALE}"></canvas>
          </div>

          <div class="skin-palette" id="sk-palette"></div>
          <div class="skin-tip">左键画、右键擦；颜色可点下面的色块，也可以自己取色。改动会自动保存。</div>
        </div>

        <aside class="skin-side">
          <div class="panel tick-card">
            <div class="panel-head"><h3>3D 预览</h3><span class="badge">双层 · 64 × 64</span></div>
            <div class="panel-body">
              <div id="sk-doll" class="sk3d"></div>
              <p class="sk3d-tip">拖动旋转 · 滚轮缩放 · 双击复位</p>
            </div>
          </div>

          ${data.can_retouch ? `
          <div class="panel tick-card">
            <div class="panel-head"><h3>${icon("wand")} AI 修改</h3><span class="badge">第 ${data.version} 版基础上改</span></div>
            <div class="panel-body">
              <textarea class="textarea" id="sk-retouch" rows="2"
                placeholder="例如：把外套改成酒红色，加一条金色滚边"></textarea>
              <div style="display:flex;justify-content:flex-end;margin-top:8px">
                <button class="btn btn-primary" id="sk-retouch-btn">${icon("wand")} 让 AI 改</button>
              </div>
              <div class="hint">AI 只重画被点名的部位，其余像素原样保留，可以连续改很多次。手工涂抹的改动不参与 AI 修改。</div>
            </div>
          </div>` : ""}

          <div class="panel tick-card">
            <div class="panel-head"><h3>皮肤信息</h3></div>
            <div class="panel-body">
              <div class="kv"><span>来源</span><b>${
                data.mode === "pixels" ? "AI 逐像素绘制（双层）"
                  : (data.template ? "参考模板" : "AI 设计")
              }</b></div>
              ${data.mode === "pixels" && data.canvas_stats
                ? `<div class="kv"><span>画布</span><b>${data.canvas_stats.faces || 0} 面 + ${data.canvas_stats.overlay_faces || 0} 外层 · ${data.canvas_stats.colors || 0} 色</b></div>
                   <div class="kv"><span>精致度</span><b>${data.canvas_stats.quality == null ? "—" : data.canvas_stats.quality} / 100</b></div>`
                : ""}
              <div class="kv"><span>版本</span><b id="sk-version">v${data.version}</b></div>
              <div class="kv"><span>更新时间</span><b id="sk-updated">${fmtTime(data.updated_at)}</b></div>
              ${data.prompt ? `<div class="skin-prompt-box">${esc(data.prompt)}</div>` : ""}
              <div class="skin-swatches" id="sk-swatches">
                ${(data.palette?.length
                    ? data.palette.map((p) => [p.key, p.hex])
                    : Object.entries(data.recipe?.colors || {}))
                  .map(([k, v]) =>
                    `<button class="sw" data-hex="${v}" title="${COLOR_LABEL[k] || k} ${v}"><i style="background:${v}"></i><span>${COLOR_LABEL[k] || v}</span></button>`).join("")}
              </div>
            </div>
          </div>
        </aside>
      </div>`;

      this.initCanvas(data);
      this.bindEditor();
    },

    initCanvas(data) {
      this.canvas = $("#sk-canvas");
      this.ctx = this.canvas.getContext("2d");
      this.ctx.imageSmoothingEnabled = false;
      this.grid = $("#sk-grid-canvas");
      this.gctx = this.grid.getContext("2d");

      this.off = document.createElement("canvas");
      this.off.width = SIZE;
      this.off.height = SIZE;
      this.octx = this.off.getContext("2d", { willReadFrequently: true });
      this.octx.imageSmoothingEnabled = false;

      const img = new Image();
      img.onload = () => {
        if (!this.off) return;
        this.octx.clearRect(0, 0, SIZE, SIZE);
        this.octx.drawImage(img, 0, 0);
        this.repaint();
        const box3d = $("#sk-doll");
        if (box3d) {
          const url = this.off.toDataURL("image/png");
          if (!box3d._sk3d) Skin3D.build(box3d, url, { u: 5, spin: true });
          else Skin3D.update(box3d, url);
        }
        this.updateDoll();
        this.buildPalette();
      };
      img.onerror = () => toast("皮肤图片加载失败", "err");
      img.src = `${data.png}${data.png.includes("?") ? "&" : "?"}t=${Date.now()}`;
    },

    bindEditor() {
      const view = $("#view");
      const stage = $("#sk-stage");

      // 工具切换
      view.querySelectorAll("[data-tool]").forEach((btn) => {
        btn.addEventListener("click", () => {
          this.tool = btn.dataset.tool;
          view.querySelectorAll("[data-tool]").forEach((b) => b.classList.toggle("active", b === btn));
        });
      });

      view.querySelectorAll("[data-brush]").forEach((btn) => {
        btn.addEventListener("click", () => {
          this.brush = Number(btn.dataset.brush) || 1;
          view.querySelectorAll("[data-brush]").forEach((b) => b.classList.toggle("active", b === btn));
        });
      });

      $("#sk-undo")?.addEventListener("click", () => this.doUndo());
      $("#sk-redo")?.addEventListener("click", () => this.doRedo());

      $("#sk-grid")?.addEventListener("click", (e) => {
        this.showGrid = !this.showGrid;
        e.currentTarget.classList.toggle("active", this.showGrid);
        this.grid.style.display = this.showGrid ? "" : "none";
      });

      const colorInput = $("#sk-color");
      colorInput?.addEventListener("input", () => {
        this.color = colorInput.value;
        const label = $("#sk-color-hex");
        if (label) label.textContent = this.color.toUpperCase();
      });

      // 调色板 / 色卡
      if (this._palClick) view.removeEventListener("click", this._palClick);
      this._palClick = (e) => {
        const sw = e.target.closest("[data-hex]");
        if (!sw) return;
        this.color = sw.dataset.hex;
        if (colorInput) colorInput.value = this.color;
        const label = $("#sk-color-hex");
        if (label) label.textContent = this.color.toUpperCase();
        if (window.Skin._rememberColor) window.Skin._rememberColor(this.color);
      };
      view.addEventListener("click", this._palClick);

      $("#sk-save")?.addEventListener("click", () => this.save(true));

      // AI 二次修改：提交后切到加载页轮询
      $("#sk-retouch-btn")?.addEventListener("click", async () => {
        const text = ($("#sk-retouch")?.value || "").trim();
        if (!text) { toast("写一句要改什么，例如：把外套改成酒红色", "warn"); return; }
        const btn = $("#sk-retouch-btn");
        const sid = this.sid;
        btn.disabled = true;
        btn.innerHTML = `<span class="spinner"></span> 提交中…`;
        try {
          await API.post(`/api/skins/${sid}/retouch`, { text });
          this.cleanup();
          await this.renderEditor(sid);
        } catch (e) {
          toast(e.message, "err");
          btn.disabled = false;
          btn.innerHTML = `${icon("wand")} 让 AI 改`;
        }
      });

      $("#sk-export")?.addEventListener("click", () => {
        const a = $("#sk-export");
        if (a) a.href = `/api/skins/${this.sid}/png?download=1&v=${this.data?.version || 1}`;
      });

      // 画布事件
      if (stage) {
        stage.addEventListener("contextmenu", (e) => e.preventDefault());
        stage.addEventListener("pointerdown", (e) => this.onDown(e));
        stage.addEventListener("pointermove", (e) => this.onMove(e));
        stage.addEventListener("pointerup", (e) => this.onUp(e));
        stage.addEventListener("pointercancel", (e) => this.onUp(e));
      }

      // 键盘
      if (this._key) window.removeEventListener("keydown", this._key);
      this._key = (e) => {
        if (!this.sid) return;
        const mod = e.ctrlKey || e.metaKey;
        if (mod && e.key.toLowerCase() === "s") {
          e.preventDefault();
          this.save(true);
        } else if (mod && e.key.toLowerCase() === "z") {
          e.preventDefault();
          if (e.shiftKey) this.doRedo(); else this.doUndo();
        } else if (!mod && e.key === "b") this.pickTool("pen");
        else if (!mod && e.key === "e") this.pickTool("eraser");
        else if (!mod && e.key === "i") this.pickTool("picker");
        else if (!mod && e.key === "g") this.pickTool("fill");
      };
      window.addEventListener("keydown", this._key);

      // 离开页面前兜底保存
      if (this._ctx) view.removeEventListener("contextmenu", this._ctx);
      this._ctx = null;

      this.repaint();
    },

    pickTool(tool) {
      this.tool = tool;
      $$("#view [data-tool]").forEach((b) => b.classList.toggle("active", b.dataset.tool === tool));
    },

    // ---------------------------------------------------------------- 绘制

    pos(e) {
      const rect = this.canvas.getBoundingClientRect();
      const x = Math.floor(((e.clientX - rect.left) / rect.width) * SIZE);
      const y = Math.floor(((e.clientY - rect.top) / rect.height) * SIZE);
      return [Math.max(0, Math.min(SIZE - 1, x)), Math.max(0, Math.min(SIZE - 1, y))];
    },

    onDown(e) {
      if (!this.off) return;
      if (e.button === 2) {
        // 右键：临时橡皮（按住拖动全程擦除，不改当前工具）
        e.preventDefault();
        this.drawing = true;
        this._eraseDrag = true;
        this.pushUndo();
        const [x, y] = this.pos(e);
        this.lastPaint = [x, y];
        this.paint("eraser", x, y);
        return;
      }
      if (e.button !== 0) return;
      e.preventDefault();
      const [x, y] = this.pos(e);
      if (this.tool === "picker") {
        this.pickColor(x, y);
        return;
      }
      this.drawing = true;
      this._eraseDrag = false;
      this.pushUndo();
      this.lastPaint = [x, y];
      if (this.tool === "fill") {
        this.floodFill(x, y);
        this.drawing = false;
        return;
      }
      this.paint(this.tool, x, y);
    },

    onMove(e) {
      if (!this.drawing || !this.off) return;
      if (this.tool === "picker" && !this._eraseDrag) return;
      const [x, y] = this.pos(e);
      if (this.lastPaint && this.lastPaint[0] === x && this.lastPaint[1] === y) return;
      this.lastPaint = [x, y];
      this.paint(this._eraseDrag ? "eraser" : this.tool, x, y);
    },

    onUp() {
      if (!this.drawing) return;
      this.drawing = false;
      this._eraseDrag = false;
      this.lastPaint = null;
      if (this.tool !== "eraser" && window.Skin._rememberColor) {
        window.Skin._rememberColor(this.color);
      }
      this.scheduleSave();
      this.dollSoon();
    },

    paint(tool, x, y) {
      const b = this.brush;
      const half = Math.floor((b - 1) / 2);
      const x0 = x - half;
      const y0 = y - half;
      if (tool === "eraser") {
        this.octx.clearRect(x0, y0, b, b);
      } else {
        this.octx.fillStyle = this.color;
        this.octx.fillRect(x0, y0, b, b);
      }
      this.repaint();
    },

    pickColor(x, y) {
      const d = this.octx.getImageData(x, y, 1, 1).data;
      if (d[3] === 0) {
        toast("这里是透明像素", "info");
        return;
      }
      const hex = "#" + [d[0], d[1], d[2]].map((v) => v.toString(16).padStart(2, "0")).join("");
      this.color = hex;
      const input = $("#sk-color");
      if (input) input.value = hex;
      const label = $("#sk-color-hex");
      if (label) label.textContent = hex.toUpperCase();
      toast(`已取色 ${hex.toUpperCase()}`, "ok", 1600);
    },

    floodFill(x, y) {
      const img = this.octx.getImageData(0, 0, SIZE, SIZE);
      const d = img.data;
      const start = (y * SIZE + x) * 4;
      const target = [d[start], d[start + 1], d[start + 2], d[start + 3]];
      const fill = this.hexToRgba(this.color);
      if (target[0] === fill[0] && target[1] === fill[1] && target[2] === fill[2] && target[3] === fill[3]) return;

      const stack = [[x, y]];
      const seen = new Uint8Array(SIZE * SIZE);
      while (stack.length) {
        const [cx, cy] = stack.pop();
        if (cx < 0 || cy < 0 || cx >= SIZE || cy >= SIZE) continue;
        const idx = cy * SIZE + cx;
        if (seen[idx]) continue;
        seen[idx] = 1;
        const p = idx * 4;
        if (d[p] !== target[0] || d[p + 1] !== target[1] || d[p + 2] !== target[2] || d[p + 3] !== target[3]) continue;
        d[p] = fill[0]; d[p + 1] = fill[1]; d[p + 2] = fill[2]; d[p + 3] = fill[3];
        stack.push([cx + 1, cy], [cx - 1, cy], [cx, cy + 1], [cx, cy - 1]);
      }
      this.octx.putImageData(img, 0, 0);
      this.repaint();
      this.scheduleSave();
      this.dollSoon();
    },

    hexToRgba(hex) {
      const t = String(hex).replace("#", "");
      return [
        parseInt(t.slice(0, 2), 16) || 0,
        parseInt(t.slice(2, 4), 16) || 0,
        parseInt(t.slice(4, 6), 16) || 0,
        255,
      ];
    },

    repaint() {
      if (!this.ctx || !this.off) return;
      this.ctx.clearRect(0, 0, SIZE * SCALE, SIZE * SCALE);
      this.ctx.imageSmoothingEnabled = false;
      this.ctx.drawImage(this.off, 0, 0, SIZE * SCALE, SIZE * SCALE);
      this.drawGrid();
    },

    drawGrid() {
      if (!this.gctx) return;
      const g = this.gctx;
      g.clearRect(0, 0, SIZE * SCALE, SIZE * SCALE);
      if (!this.showGrid) return;
      g.strokeStyle = "rgba(180, 200, 160, 0.09)";
      g.lineWidth = 1;
      for (let i = 1; i < SIZE; i++) {
        const p = i * SCALE + 0.5;
        g.beginPath();
        g.moveTo(p, 0); g.lineTo(p, SIZE * SCALE);
        g.stroke();
        g.beginPath();
        g.moveTo(0, p); g.lineTo(SIZE * SCALE, p);
        g.stroke();
      }
      // 每 8 像素一条稍亮的参考线（头/身/四肢边界）
      g.strokeStyle = "rgba(224, 168, 60, 0.16)";
      for (let i = 8; i < SIZE; i += 8) {
        const p = i * SCALE + 0.5;
        g.beginPath();
        g.moveTo(p, 0); g.lineTo(p, SIZE * SCALE);
        g.stroke();
        g.beginPath();
        g.moveTo(0, p); g.lineTo(SIZE * SCALE, p);
        g.stroke();
      }
    },

    // ---------------------------------------------------------------- 撤销

    pushUndo() {
      if (!this.octx) return;
      try {
        this.undo.push(this.octx.getImageData(0, 0, SIZE, SIZE));
        if (this.undo.length > 40) this.undo.shift();
        this.redo = [];
        this.dirty = true;
      } catch (e) { /* ignore */ }
    },

    doUndo() {
      if (!this.undo.length || !this.octx) return;
      this.redo.push(this.octx.getImageData(0, 0, SIZE, SIZE));
      this.octx.putImageData(this.undo.pop(), 0, 0);
      this.repaint();
      this.dollSoon();
      this.scheduleSave();
    },

    doRedo() {
      if (!this.redo.length || !this.octx) return;
      this.undo.push(this.octx.getImageData(0, 0, SIZE, SIZE));
      this.octx.putImageData(this.redo.pop(), 0, 0);
      this.repaint();
      this.dollSoon();
      this.scheduleSave();
    },

    // ---------------------------------------------------------------- 预览 / 保存

    updateDoll() {
      if (!this.off) return;
      const doll = $("#sk-doll");
      if (!doll) return;
      const url = this.off.toDataURL("image/png");
      if (!doll._sk3d) Skin3D.build(doll, url, { u: 5, spin: true });
      else Skin3D.update(doll, url);
    },

    dollSoon() {
      clearTimeout(this.dollTimer);
      this.dollTimer = setTimeout(() => this.updateDoll(), 180);
    },

    scheduleSave() {
      this.dirty = true;
      this.mut += 1;
      this.setState("未保存");
      clearTimeout(this.saveTimer);
      this.saveTimer = setTimeout(() => this.save(false), 1000);
    },

    /** 切页 / 退后台时立刻发一次，不等防抖，也不依赖 fetch 能不能活着回来 */
    flush() {
      if (!this.dirty || !this.sid || !this.off) return;
      let image = "";
      try {
        image = this.off.toDataURL("image/png");
      } catch (e) { return; }
      API.flush(`/api/skins/${this.sid}/png`, { image }, "PUT");
      this.dirty = false;
      clearTimeout(this.saveTimer);
    },

    setState(text) {
      const el = $("#sk-save-state");
      if (el) {
        el.textContent = text;
        el.className = "skin-save-state" + (text === "已保存" ? " ok" : text === "保存中…" ? " busy" : " dirty");
      }
    },

    async save(manual) {
      if (!this.sid || !this.off) return;
      if (this.saving) {
        // 正在存上一版，先记一笔，存完立刻再存一次
        this._again = true;
        return;
      }
      this.saving = true;
      clearTimeout(this.saveTimer);
      this.setState("保存中…");
      const mut = this.mut;
      const sid = this.sid;
      let image = "";
      try {
        image = this.off.toDataURL("image/png");
      } catch (e) {
        this.saving = false;
        return;
      }
      try {
        const res = await API.put(`/api/skins/${sid}/png`, { image });
        if (sid !== this.sid) return; // 已经切走了，别再动新页面
        if (this.data) this.data.version = res.version;
        if (this.mut === mut) {
          this.dirty = false;
          this.setState("已保存");
        } else {
          // 保存过程中又画了，保持 dirty，继续排一次
          this.scheduleSave();
        }
        const ver = $("#sk-version");
        if (ver) ver.textContent = `v${res.version}`;
        const up = $("#sk-updated");
        if (up) up.textContent = fmtTime(res.updated_at);
        const a = $("#sk-export");
        if (a) a.href = `/api/skins/${sid}/png?download=1&v=${res.version}`;
        if (manual) toast("已保存", "ok", 1600);
      } catch (e) {
        this.setState("保存失败");
        if (manual) toast(e.message, "err");
      } finally {
        this.saving = false;
        if (this._again) {
          this._again = false;
          this.save(false);
        }
      }
    },

    // ---------------------------------------------------------------- 调色板

    buildPalette() {
      const host = $("#sk-palette");
      if (!host) return;
      let recent = [];
      try {
        recent = JSON.parse(localStorage.getItem(RECENT_KEY) || "[]");
      } catch (e) { recent = []; }
      const base = (this.data?.palette || []).map((p) => p.hex)
        .concat(Object.values(this.data?.recipe?.colors || {}));
      const fixed = ["#ffffff", "#000000", "#e0ac7e", "#8a5a48", "#3e7c59", "#4e6e9e",
                     "#c94f6d", "#d9b45b", "#7ec8e3", "#b07be8"];
      const colors = Array.from(new Set([...recent, ...base, ...fixed])).slice(0, 24);
      host.innerHTML = colors.map((c) =>
        `<button class="pal" data-hex="${c}" title="${c}" style="--c:${c}"></button>`).join("");
    },
  };

  window.Skin = Skin;
  window.Skin._rememberColor = (hex) => {
    try {
      const list = JSON.parse(localStorage.getItem(RECENT_KEY) || "[]");
      const next = [hex, ...list.filter((x) => x !== hex)].slice(0, 12);
      localStorage.setItem(RECENT_KEY, JSON.stringify(next));
    } catch (e) { /* ignore */ }
  };
})();
