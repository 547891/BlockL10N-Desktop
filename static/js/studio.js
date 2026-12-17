/* 创作工坊：规划 → 构建 → 蓝图 → 版本 → 贴图 → 打包
   信息架构参考 autoforged.cn 的工作台：左侧对话、右侧功能卡片、按钮确认构建 */
(function () {
  const { $, $$ } = Q;
  const { escapeHtml: esc, icon, toast, fmtBytes, fmtTime, confirmBox } = UI;

  const KINDS = {
    java_mod: { label: "Java 模组", short: "模组", icon: "cube" },
    java_resourcepack: { label: "Java 资源包", short: "资源包", icon: "image" },
    java_datapack: { label: "Java 数据包", short: "数据包", icon: "code" },
    bedrock_addon: { label: "基岩版附加包", short: "附加包", icon: "cube" },
    bedrock_resourcepack: { label: "基岩版资源包", short: "基岩资源包", icon: "image" },
    bedrock_behaviorpack: { label: "基岩版行为包", short: "基岩行为包", icon: "cube" },
  };

  const LOADERS = [["neoforge", "NeoForge"], ["fabric", "Fabric"], ["forge", "Forge"]];

  // Java 资源包 / 数据包各版本的格式号（区间包含两端）
  // [最小版本, 最大版本, 推荐填入版本, 资源包格式, 数据包格式]
  // 1.21.9 起格式号改为主.次版本形式，pack.mcmeta 用 min_format / max_format；
  // 1.13 之前没有数据包，数据包列用 "—" 占位。
  const PACK_FORMATS = [
    ["26.4", "26.4", "26.4", "104.0", "129.0"],
    ["26.3", "26.3", "26.3", "97.1", "121.0"],
    ["26.2", "26.2", "26.2", "88.0", "107.1"],
    ["26.1", "26.1.2", "26.1.2", "84.0", "101.1"],
    ["1.21.11", "1.21.11", "1.21.11", "75.0", "94.1"],
    ["1.21.9", "1.21.10", "1.21.10", "69.0", "88.0"],
    ["1.21.7", "1.21.8", "1.21.8", "64", "81"],
    ["1.21.6", "1.21.6", "1.21.6", "63", "80"],
    ["1.21.5", "1.21.5", "1.21.5", "55", "71"],
    ["1.21.4", "1.21.4", "1.21.4", "46", "61"],
    ["1.21.2", "1.21.3", "1.21.3", "42", "57"],
    ["1.21", "1.21.1", "1.21.1", "34", "48"],
    ["1.20.5", "1.20.6", "1.20.6", "32", "41"],
    ["1.20.3", "1.20.4", "1.20.4", "22", "26"],
    ["1.20.2", "1.20.2", "1.20.2", "18", "18"],
    ["1.20", "1.20.1", "1.20.1", "15", "15"],
    ["1.19.4", "1.19.4", "1.19.4", "13", "12"],
    ["1.19.3", "1.19.3", "1.19.3", "12", "10"],
    ["1.19", "1.19.2", "1.19.2", "9", "10"],
    ["1.18.2", "1.18.2", "1.18.2", "8", "9"],
    ["1.18", "1.18.1", "1.18.1", "8", "8"],
    ["1.17", "1.17.1", "1.17.1", "7", "7"],
    ["1.16.2", "1.16.5", "1.16.5", "6", "6"],
    ["1.15", "1.16.1", "1.16.1", "5", "5"],
    ["1.13", "1.14.4", "1.14.4", "4", "4"],
    ["1.11", "1.12.2", "1.12.2", "3", "—"],
    ["1.9", "1.10.2", "1.10.2", "2", "—"],
    ["1.6", "1.8.9", "1.8.9", "1", "—"],
  ];

  function verParts(s) {
    const m = String(s || "").trim().match(/^(\d+)(?:\.(\d+))?(?:\.(\d+))?/);
    if (!m) return null;
    return [Number(m[1]), Number(m[2] || 0), Number(m[3] || 0)];
  }

  function verCmp(a, b) {
    for (let i = 0; i < 3; i++) if (a[i] !== b[i]) return a[i] - b[i];
    return 0;
  }

  function packIsDataPack() {
    if (Studio.tab === "mod") return false;
    const k = ($("#gen-kind")?.value) || Studio.kind || "java_resourcepack";
    return k === "java_datapack";
  }

  function packFmtFor(version) {
    const v = verParts(version);
    if (!v) return null;
    const data = packIsDataPack();
    for (const [lo, hi, rep, rp, dp] of PACK_FORMATS) {
      if (verCmp(v, verParts(lo)) >= 0 && verCmp(v, verParts(hi)) <= 0) {
        const fmt = data ? dp : rp;
        if (!fmt || fmt === "—") return null;
        return { rep, fmt, range: lo === hi ? lo : `${lo} – ${hi}`, data };
      }
    }
    return null;
  }

  function isNewFormat(version) {
    const v = verParts(version);
    return !!v && verCmp(v, [1, 21, 9]) >= 0;
  }

  const IDEAS = [
    "让三叉戟落进水里时，把周围 9×9 的水面冻成冰，30 秒后化开",
    "加一只穴居龟，驮着灯，能带我走到最近的矿洞口",
    "聊天栏每隔 10 秒冒一句随机台词，按键能打开设置改内容",
    "沙滩退潮时露出贝壳路，沿着走能找到一艘沉船",
    "做一盏萤火罐，夜里自动亮，白天熄灭，可以用红石调暗",
    "让拴绳能连起四辆矿车，车头一动整列跟着走",
    "三种蘑菇混着炖汤，蓝蘑菇越多夜视越久",
    "给纸地图加雨水效果，淋雨后逐格变模糊，烘干就复原",
  ];

  const STAGES = {
    planning: "AI 正在拆解你的想法",
    plan: "规划完成，等你确认",
    building: "正在写代码、画贴图",
    ready: "构建完成",
    error: "构建失败",
  };

  function loaderLabel(p) {
    if (p.kind === "java_mod") {
      const fw = LOADERS.find((x) => x[0] === (p.framework || "fabric"));
      return `${fw ? fw[1] : p.framework} ${p.mc_version || ""}`.trim();
    }
    return `${KINDS[p.kind]?.short || "工程"} ${p.mc_version || ""}`.trim();
  }

  function stageOf(p) {
    if (p.stage) return p.stage;
    if (p.status === "ready") return "ready";
    if (p.status === "error") return "error";
    if (p.status === "building" || p.status === "generating") return "building";
    return "planning";
  }

  function ago(ts) {
    if (!ts) return "";
    const d = Date.now() / 1000 - ts;
    if (d < 60) return "刚刚";
    if (d < 3600) return `${Math.floor(d / 60)} 分钟前`;
    if (d < 86400) return `${Math.floor(d / 3600)} 小时前`;
    if (d < 86400 * 30) return `${Math.floor(d / 86400)} 天前`;
    const t = new Date(ts * 1000);
    return `${t.getMonth() + 1}/${t.getDate()}`;
  }

  function logHtml(log) {
    return (log || []).map((l) => {
      const cls = l.level === "ok" ? "ok" : l.level === "error" ? "error" : "";
      const t = new Date((l.t || 0) * 1000);
      const hh = String(t.getHours()).padStart(2, "0") + ":" + String(t.getMinutes()).padStart(2, "0");
      return `<div class="${cls}">${hh} ${esc(l.msg)}</div>`;
    }).join("");
  }

  /* ------------------------------------------------------------ 弹层 */
  function sModal({ title, body, okText = "确定", cancelText = "取消", onOk }) {
    return new Promise((resolve) => {
      const wrap = document.createElement("div");
      wrap.className = "studio s-mask";
      wrap.innerHTML = `<div class="s-modal">
        <div class="mh"><b>${esc(title)}</b><button class="x" data-close>×</button></div>
        <div class="mb">${body}</div>
        <div class="mf">
          ${cancelText ? `<button class="mbtn" data-close>${esc(cancelText)}</button>` : ""}
          ${okText ? `<button class="mbtn pri" data-ok>${esc(okText)}</button>` : ""}
        </div></div>`;
      document.body.appendChild(wrap);
      const done = (val) => { wrap.remove(); resolve(val); };
      wrap.addEventListener("click", async (e) => {
        if (e.target === wrap || e.target.closest("[data-close]")) return done(null);
        if (e.target.closest("[data-ok]")) {
          let val = true;
          if (onOk) {
            try { val = await onOk(wrap); } catch (err) { toast(err.message, "err", 5000); return; }
            if (val === false) return;
          }
          done(val || true);
        }
      });
    });
  }

  const Studio = {
    pid: null,
    sub: "",
    p: null,
    plan: null,
    tab: "mod",
    kind: "java_mod",
    busy: false,
    files: [],
    active: null,
    cm: null,
    dirty: false,
    rev: 0,
    autoTimer: null,
    planTimer: null,
    suppress: false,
    attach: [],
    collapsed: new Set(),
    poll: null,
    _listTimer: null,

    cleanup() {
      try { this.flush(); } catch (e) { /* ignore */ }
      clearInterval(this.poll);
      this.poll = null;
      clearTimeout(this._listTimer);
      clearTimeout(this.autoTimer);
      clearTimeout(this.planTimer);
      this.autoTimer = null;
      this.planTimer = null;
      if (this._key) { window.removeEventListener("keydown", this._key); this._key = null; }
      if (this._click) {
        const v = $("#view");
        if (v) v.removeEventListener("click", this._click);
        this._click = null;
      }
      if (this._docClick) { document.removeEventListener("click", this._docClick); this._docClick = null; }
      document.body.classList.remove("studio-page");
    },

    flush() {
      if (this.planTimer) { clearTimeout(this.planTimer); this.planTimer = null; this.savePlan(true).catch(() => {}); }
      if (!this.dirty || !this.pid || !this.active || !this.cm) return;
      const f = this.files.find((x) => x.path === this.active);
      if (!f?.text) return;
      API.flush(`/api/projects/${this.pid}/file`, { path: this.active, content: this.cm.getValue() }, "PUT");
      this.markDirty(false);
    },

    async render(id) {
      this.cleanup();
      if (this.cm) { try { this.cm.toTextArea?.(); } catch (e) {} this.cm = null; }
      document.body.classList.add("studio-page");
      const parts = location.hash.replace(/^#\/?/, "").split("/").filter(Boolean);
      this.pid = id || parts[1] || null;
      this.sub = parts[2] || "";
      this.active = null;
      this.files = [];
      this.dirty = false;
      if (!this.pid) return this.renderHome();
      return this.renderProject();
    },

    /* ============================================================ 首页 */
    async renderHome() {
      const list = await API.get("/api/projects");
      const view = $("#view");
      const items = list.items || [];
      view.innerHTML = `<div class="studio">
        <div class="s-wrap">
          <div class="s-hero">
            <div class="kicker"><i></i><span class="s-mono">AI MOD WORKBENCH</span></div>
            <h2>一句话，<em>做出你的模组</em></h2>
            <p>先和 AI 把玩法拆成可调的规划，再让它从零写代码、逐像素画贴图。蓝图能改，参数能调，版本能回。</p>
            <div class="s-stats">
              <div><b>${items.length}</b>活跃项目</div>
              <div><b>3</b>加载器</div>
              <div><b>6</b>内容类型</div>
              <div><b>${items.reduce((n, x) => n + (x.versions?.length || 0), 0)}</b>历史版本</div>
            </div>
          </div>

          <div class="s-compose">
            <div class="s-tabs">
              <button data-tab="mod" class="${this.tab === "mod" ? "on" : ""}">做模组</button>
              <button data-tab="pack" class="${this.tab === "pack" ? "on" : ""}">资源包 / 数据包 / 附加包</button>
              <div class="grow"><a href="#/skin">去做皮肤页 →</a></div>
            </div>
            <textarea id="gen-prompt" placeholder="描述你想要的玩法。比如：三叉戟落进水里时，把周围 9×9 的水面冻成冰，30 秒后自己化开，冻结瞬间要有雪花粒子。"></textarea>
            <div class="s-attach" id="gen-attach" hidden></div>
            <div class="s-compose-bar" id="gen-bar">
              ${this.tab === "mod" ? `
                <div class="seg" id="seg-loader">
                  ${LOADERS.map(([v, t]) => `<button data-loader="${v}" class="${v === "fabric" ? "on" : ""}">${t}</button>`).join("")}
                </div>
                <input id="gen-version" value="1.21.1" title="Minecraft 版本" style="width:84px">
              ` : `
                <select id="gen-kind">
                  ${["java_resourcepack", "java_datapack", "bedrock_addon", "bedrock_resourcepack", "bedrock_behaviorpack"]
                    .map((k) => `<option value="${k}">${KINDS[k].label}</option>`).join("")}
                </select>
                <input id="gen-version" value="1.21.1" title="Minecraft 版本" style="width:84px">
                <span class="fmt-wrap" title="资源包 / 数据包的格式号不同（1.21.1：资源包 34、数据包 48）；1.21.9 起以 min_format / max_format 填写，格式号可带小数。不确定就保持默认">
                  <span class="fmt-lab">格式号</span>
                  <input id="gen-packformat" value="34" style="width:56px">
                </span>
              `}
              <button type="button" class="att-btn" id="btn-attach" title="上传图片/音效/模型素材">${icon("upload")}</button>
              <input type="file" id="gen-files" multiple hidden accept=".png,.jpg,.jpeg,.webp,.ogg,.mp3,.wav,.json,.bbmodel,.txt">
              <button class="send" id="btn-create" title="开始">${icon("play")}</button>
            </div>
            ${this.tab === "mod" ? `<div class="hint" style="padding:0 14px 10px">Fabric 模组优先用纯数据实现，打包后得到可安装的 .jar（需要先安装 Fabric API，再丢进 mods 文件夹）；Forge / NeoForge 输出源码工程，需要自行编译。点回形针可以上传图片/音效/模型素材，AI 生成时会直接拿来用。</div>` : `<div class="hint" style="padding:0 14px 10px">「格式号」是 Minecraft 识别资源包/数据包版本的编号（资源包与数据包的编号不同），下面汇总了各版本对应的格式号，点一下会自动填入版本和格式号。点回形针可上传图片/音效/模型素材，AI 会直接拿来用。</div>
            <div class="ver-ref" id="ver-ref">
              <div class="ver-ref-h"><span>各版本格式号</span><span class="ver-ref-tip" id="ver-ref-tip">点击一键填入 · Java 资源包格式号</span></div>
              <div class="ver-ref-list">
                ${PACK_FORMATS.map(([lo, hi, rep, rp, dp]) => `<button type="button" class="ver-chip" data-ver="${rep}" data-range="${lo === hi ? lo : `${lo}–${hi}`}" data-rp="${rp}" data-dp="${dp}" data-fmt="${rp}"><span>${lo === hi ? lo : `${lo}–${hi}`}</span><b>${rp}</b></button>`).join("")}
              </div>
              <div class="ver-ref-new" id="ver-ref-new">Minecraft 1.21.9 起 <code>pack.mcmeta</code> 改用 <code>min_format</code> 与 <code>max_format</code>（都填上面的格式号），不再使用旧的 <code>pack_format</code> 字段；格式号带小数时表示次版本（如 97.1）。</div>
              <div class="ver-ref-bed">基岩版由 manifest.json 的 format_version 控制，不使用 pack_format。</div>
            </div>`}
          </div>

          <div class="s-ideas" id="ideas">
            ${IDEAS.map((t) => `<button data-idea="${esc(t)}">${esc(t)}</button>`).join("")}
          </div>

          <div class="s-list-h"><b>活跃项目</b><span class="s-mono">${items.length}</span></div>
          <div id="proj-list">${this.listHtml(items)}</div>
          <div style="height:50px"></div>
        </div>
      </div>`;

      this.bindHome();
    },

    listHtml(items) {
      if (!items.length) {
        return `<div class="s-card" style="padding:26px;text-align:center;color:#9a9c93;font-size:12px">
          还没有项目。上面写一句你想做的玩法，AI 会先给你一份可调的规划。</div>`;
      }
      return items.map((p) => {
        const st = stageOf(p);
        const chip = st === "ready" ? `<span class="s-chip green">完成</span>`
          : st === "error" ? `<span class="s-chip red">失败</span>`
          : st === "plan" ? `<span class="s-chip">待构建</span>`
          : `<span class="s-chip amber">进行中</span>`;
        const v = p.current_version ? `v${p.current_version}` : "";
        return `<div class="s-proj" data-pid="${p.id}">
          <span class="ico">${icon(KINDS[p.kind]?.icon || "cube")}</span>
          <div class="mid">
            <div class="nm">${esc(p.name)}</div>
            <div class="mt"><span>${esc(loaderLabel(p))}</span>${v ? `<span>${v}</span>` : ""}
              <span>${p.files_count || 0} 文件</span><span>${ago(p.updated_at || p.created_at)}</span></div>
          </div>
          ${chip}
          <button class="del" data-del="${p.id}" title="删除">${icon("trash")}</button>
        </div>`;
      }).join("");
    },

    bindHome() {
      $$("[data-tab]").forEach((b) => b.addEventListener("click", () => {
        Studio.tab = b.dataset.tab;
        Studio.kind = Studio.tab === "mod" ? "java_mod" : "java_resourcepack";
        Studio.renderHome();
      }));

      const renderAttach = () => {
        const box = $("#gen-attach");
        if (!box) return;
        const list = Studio.attach || [];
        box.hidden = !list.length;
        box.innerHTML = list.map((a, i) => a.isImage
          ? `<span class="att-chip img" title="${esc(a.name)}">
               <img src="${a.url}" alt="">
               <span class="nm">${esc(a.name)}</span>
               <button type="button" data-rm-att="${i}" title="移除">×</button>
             </span>`
          : `<span class="att-chip" title="${esc(a.name)}">
               <span class="k">${esc(a.kind || "文件")}</span>
               <span class="nm">${esc(a.name)}</span>
               <button type="button" data-rm-att="${i}" title="移除">×</button>
             </span>`).join("");
        $$("#gen-attach [data-rm-att]").forEach((b) => b.addEventListener("click", () => {
          const idx = Number(b.dataset.rmAtt);
          const it = Studio.attach[idx];
          if (it?.url) { try { URL.revokeObjectURL(it.url); } catch (e) {} }
          Studio.attach.splice(idx, 1);
          renderAttach();
        }));
      };
      renderAttach();

      $("#btn-attach")?.addEventListener("click", () => $("#gen-files")?.click());
      $("#gen-files")?.addEventListener("change", (e) => {
        const files = Array.from(e.target.files || []);
        e.target.value = "";
        const ALLOW = /\.(png|jpe?g|webp|ogg|mp3|wav|json|bbmodel|txt)$/i;
        for (const f of files) {
          if (!ALLOW.test(f.name)) { toast(`不支持的文件类型：${f.name}`, "err"); continue; }
          if (f.size > 20 * 1024 * 1024) { toast(`${f.name} 超过 20MB`, "err"); continue; }
          if ((Studio.attach?.length || 0) >= 20) { toast("最多上传 20 个素材", "err"); break; }
          const ext = (f.name.split(".").pop() || "").toLowerCase();
          const isImage = ["png", "jpg", "jpeg", "webp"].includes(ext);
          const kind = isImage ? "图片" : ["ogg", "mp3", "wav"].includes(ext) ? "音频"
            : ["bbmodel", "json"].includes(ext) ? "模型" : "文件";
          Studio.attach = Studio.attach || [];
          Studio.attach.push({ file: f, name: f.name, kind, isImage, url: isImage ? URL.createObjectURL(f) : null });
        }
        renderAttach();
      });

      let loader = "fabric";
      const seg = $("#seg-loader");
      if (seg) seg.addEventListener("click", (e) => {
        const b = e.target.closest("[data-loader]");
        if (!b) return;
        loader = b.dataset.loader;
        $$("#seg-loader button").forEach((x) => x.classList.toggle("on", x === b));
      });

      const verRef = $("#ver-ref");
      const verInput = $("#gen-version");
      const fmtInput = $("#gen-packformat");
      const kindSel = $("#gen-kind");
      const paintVerRef = () => {
        if (!verRef) return;
        const bedrock = (kindSel?.value || Studio.kind || "").startsWith("bedrock");
        verRef.classList.toggle("is-bedrock", bedrock);
        if (bedrock) return;
        const data = packIsDataPack();
        const curVer = verInput?.value.trim() || "";
        const curFmt = fmtInput?.value.trim() || "";
        const hit = packFmtFor(curVer);
        const tip = $("#ver-ref-tip");
        if (tip) tip.textContent = `点击一键填入 · Java ${data ? "数据包" : "资源包"}格式号`;
        const note = $("#ver-ref-new");
        if (note) note.classList.toggle("on", isNewFormat(curVer));
        $$("#ver-ref .ver-chip").forEach((c) => {
          const raw = data ? c.dataset.dp : c.dataset.rp;
          const fmt = raw && raw !== "—" ? raw : "";
          c.dataset.fmt = fmt;
          c.disabled = !fmt;
          const b = c.querySelector("b");
          if (b) b.textContent = fmt || "—";
          const range = c.dataset.range || c.dataset.ver;
          c.title = `${range} → ${data ? "数据包" : "资源包"}格式号 ${fmt || "（该版本还没有数据包）"}`;
          const on = hit ? c.dataset.ver === hit.rep : (!!fmt && fmt === curFmt);
          c.classList.toggle("on", !!on);
        });
      };

      if (kindSel) kindSel.addEventListener("change", () => {
        Studio.kind = kindSel.value;
        const bedrock = Studio.kind.startsWith("bedrock");
        const v = $("#gen-version");
        if (v) v.value = bedrock ? "1.21.0" : "1.21.1";
        const f = $("#gen-packformat");
        if (f) {
          const hit = bedrock ? null : packFmtFor("1.21.1");
          f.value = hit ? String(hit.fmt) : "34";
        }
        paintVerRef();
      });

      if (verRef) {
        verRef.addEventListener("click", (e) => {
          const b = e.target.closest(".ver-chip");
          if (!b || b.disabled || !b.dataset.fmt) return;
          if (verInput) verInput.value = b.dataset.ver;
          if (fmtInput) fmtInput.value = b.dataset.fmt;
          paintVerRef();
        });
        verInput?.addEventListener("input", () => {
          const hit = packFmtFor(verInput.value);
          if (hit && fmtInput) fmtInput.value = String(hit.fmt);
          paintVerRef();
        });
        verInput?.addEventListener("change", paintVerRef);
        fmtInput?.addEventListener("input", paintVerRef);
        paintVerRef();
      }

      $$("#ideas [data-idea]").forEach((b) => b.addEventListener("click", () => {
        const ta = $("#gen-prompt");
        ta.value = b.dataset.idea;
        ta.focus();
      }));

      const create = async () => {
        const prompt = $("#gen-prompt").value.trim();
        if (prompt.length < 4) return toast("先写几句你想做的玩法", "err");
        if (!App.settings?.api_key_set) return toast("请先在设置页填写 API Key", "err");
        const btn = $("#btn-create");
        btn.disabled = true;
        btn.innerHTML = `<span class="spinner"></span>`;
        const atts = (Studio.attach || []).slice();
        try {
          const payload = {
            kind: Studio.tab === "mod" ? "java_mod" : ($("#gen-kind")?.value || "java_resourcepack"),
            prompt,
            name: "",
            mc_version: $("#gen-version")?.value.trim() || "1.21.1",
            pack_format: Number($("#gen-packformat")?.value || 34),
            framework: loader,
            defer_plan: atts.length > 0,
          };
          const p = await API.post("/api/projects", payload);
          if (atts.length) {
            let okCount = 0;
            for (let i = 0; i < atts.length; i++) {
              btn.innerHTML = `<span class="spinner"></span>`;
              const fd = new FormData();
              fd.append("file", atts[i].file, atts[i].name);
              try {
                await API.upload(`/api/projects/${p.id}/material`, fd);
                okCount += 1;
              } catch (err) {
                toast(`${atts[i].name} 上传失败：${err.message}`, "err", 5000);
              }
            }
            await API.post(`/api/projects/${p.id}/begin`, {});
            if (okCount < atts.length) toast(`已上传 ${okCount}/${atts.length} 个素材，继续规划`, "info");
            atts.forEach((a) => { if (a.url) { try { URL.revokeObjectURL(a.url); } catch (e) {} } });
            Studio.attach = [];
          }
          location.hash = `#/studio/${p.id}`;
        } catch (e) {
          toast(e.message, "err", 6000);
          btn.disabled = false;
          btn.innerHTML = icon("play");
        }
      };
      $("#btn-create").addEventListener("click", create);
      $("#gen-prompt").addEventListener("keydown", (e) => {
        if ((e.ctrlKey || e.metaKey) && e.key === "Enter") create();
      });

      $$("#proj-list .s-proj").forEach((el) => el.addEventListener("click", (e) => {
        if (e.target.closest("[data-del]")) return;
        location.hash = `#/studio/${el.dataset.pid}`;
      }));
      $$("#proj-list [data-del]").forEach((b) => b.addEventListener("click", async (e) => {
        e.stopPropagation();
        if (!(await confirmBox("删除项目", "工程文件、版本快照与输出包会一并删除。", "删除", true))) return;
        await API.del(`/api/projects/${b.dataset.del}`);
        toast("已删除", "ok");
        Studio.renderHome();
      }));
    },

    /* ============================================================ 路由 */
    async renderProject() {
      let p;
      try { p = await API.get(`/api/projects/${this.pid}`); }
      catch (e) {
        $("#view").innerHTML = `<div class="studio"><div class="s-wrap" style="padding-top:50px">
          <div class="s-card" style="padding:24px">${esc(e.message)}</div></div></div>`;
        return;
      }
      this.p = p;
      this.plan = p.plan || { chat: [], notes: [], features: [], requires: [], blueprint: {} };

      if (this.sub === "files") return this.renderFiles(p);
      if (this.sub === "textures") return this.renderTextures(p);
      if (this.sub === "plan") return this.renderPlan(p);

      const st = stageOf(p);
      if (st === "planning" || st === "building") return this.renderBuild(p);
      if (st === "plan") return this.renderPlan(p);
      return this.renderBlueprint(p);
    },

    bar(p, right = "", chip = "", title = "") {
      return `<div class="s-bar">
        <a class="back" href="#/studio">${icon("chevron")}</a>
        <h1>${esc(title || p.name)}</h1>
        ${chip}
        <span class="s-chip load-chip">&nbsp;${esc(loaderLabel(p))}&nbsp;</span>
        <div class="spacer"></div>
        <div class="acts">${right}</div>
      </div>`;
    },

    /* ============================================================ 规划模式 */
    renderPlan(p) {
      const plan = this.plan;
      const notes = plan.notes || [];
      const feats = plan.features || [];
      $("#view").innerHTML = `<div class="studio">
        ${this.bar(p, `<span class="s-chip">草稿 · v${(p.versions || []).length + 1}</span>`, `<span class="s-chip plain">规划模式</span>`)}
        <div class="s-plan">
          <div class="s-chat">
            <div class="s-chat-flow" id="chat-flow">${this.chatHtml(plan.chat)}</div>
            <div class="s-chat-input">
              <textarea id="chat-text" placeholder="描述你的想法，或回复 Steve 的问题…"></textarea>
              <div class="row">
                <span class="hint">Enter 发送 · Shift+Enter 换行</span>
                <button class="send" id="chat-send" title="发送">${icon("play")}</button>
              </div>
            </div>
          </div>
          <div class="s-side">
            <div class="s-side-head">
              <span>${feats.length} 个功能</span>
              <div class="right">
                <button class="s-btn sm" id="btn-req">＋ 添加前置</button>
                <button class="s-btn sm" id="btn-mat">项目素材</button>
              </div>
            </div>
            <div class="s-side-body" id="side-body">
              ${this.reqHtml(plan.requires)}
              ${this.notesHtml(notes)}
              ${feats.map((f, i) => this.featHtml(f, i)).join("") || `<div class="s-card"><div class="s-empty">还没有功能卡片，左边跟 Steve 说一句</div></div>`}
            </div>
            <div class="s-side-foot">
              <span class="hint">确认参数后，AI 开始写代码和画贴图</span>
              <button class="s-btn primary" id="btn-build" ${feats.length ? "" : "disabled"}>确认并构建</button>
            </div>
          </div>
        </div>
      </div>`;

      this.bindPlan(p);
      const flow = $("#chat-flow");
      if (flow) flow.scrollTop = flow.scrollHeight;
    },

    chatHtml(chat) {
      if (!chat || !chat.length) {
        const hasFeat = (this.plan?.features || []).length > 0;
        return `<div class="s-msg agent">${hasFeat
          ? "你好！我是 Steve。可以继续改卡片上的参数，也可以直接说想加什么。"
          : "你好！我是 Steve。先说说你想做的玩法，越具体越好：对象、触发条件、想要的效果。"}</div>`;
      }
      return chat.map((m) => `<div class="s-msg ${m.role === "user" ? "user" : "agent"}">${esc(m.text)}</div>`).join("");
    },

    reqHtml(reqs) {
      if (!reqs || !reqs.length) return "";
      return `<div class="s-notes" style="margin-bottom:10px">
        <div class="s-notes-h"><b>前置 Mod</b><span class="n">${reqs.length}</span></div>
        <div class="s-notes-body">
          ${reqs.map((r, i) => `<div class="s-note">
            <span class="tag 机制" style="flex:0 0 auto">前置</span>
            <span>${esc(r.name)} · ${esc(r.id || "")}</span>
            <span class="x" data-delreq="${i}">×</span>
          </div>`).join("")}
        </div>
      </div>`;
    },

    notesHtml(notes) {
      return `<div class="s-notes">
        <div class="s-notes-h" id="notes-toggle">
          <b>设计备注</b><span class="n">${notes.length}</span>
          <span class="plus" id="note-add">＋ 添加</span>
        </div>
        <div class="s-notes-body" id="notes-body">
          ${notes.map((n, i) => `<div class="s-note">
            <span class="tag ${esc(n.kind)}" data-kind="${i}" title="点击切换分类">${esc(n.kind)}</span>
            <span>${esc(n.text)}</span>
            <span class="x" data-delnode="${i}">×</span>
          </div>`).join("") || `<div class="hint">还没有备注</div>`}
        </div>
      </div>`;
    },

    featHtml(f, i) {
      return `<div class="s-feat" data-feat="${i}">
        <div class="s-feat-h">
          <b>${esc(f.name)}</b>
          <span class="x" data-delfeat="${i}" title="删除功能">${icon("trash")}</span>
        </div>
        ${f.desc ? `<div style="padding:0 12px 8px;font-size:11.5px;color:#8a8c83;line-height:1.6">${esc(f.desc)}</div>` : ""}
        ${(f.fields || []).map((fd, j) => this.fieldHtml(fd, i, j)).join("")}
        <details class="s-adv">
          <summary>▸ 高级详情</summary>
          ${(f.fields || []).map((fd) => `<div class="kv"><span>${esc(fd.key)}</span><b>${esc(String(fd.value))}</b></div>`).join("")}
          <div class="kv"><span>受约束控制</span><b>字段值会写进生成规格</b></div>
        </details>
      </div>`;
    },

    fieldHtml(fd, i, j) {
      let ctrl = "";
      if (fd.type === "switch") {
        ctrl = `<div class="s-switch ${fd.value === "on" ? "on" : ""}" data-sw="${i}:${j}"><i></i></div>`;
      } else if (fd.type === "choice" && fd.options?.length) {
        ctrl = `<div class="opts ${fd.options.length <= 2 ? "one" : ""}">
          ${fd.options.map((o) => `<button class="opt ${o === fd.value ? "on" : ""}" data-opt="${i}:${j}" data-val="${esc(o)}">${esc(o)}</button>`).join("")}
        </div>`;
      } else if (fd.type === "number") {
        ctrl = `<div class="numrow"><input class="num" data-num="${i}:${j}" value="${esc(String(fd.value))}" inputmode="decimal">
          <span class="unit">${esc(fd.unit || "")}</span></div>`;
      } else {
        ctrl = `<input class="txt" data-txt="${i}:${j}" value="${esc(String(fd.value))}">`;
      }
      return `<div class="s-field">
        <div class="s-field-h">
          <label>${esc(fd.label)}</label>
          <button class="send" data-ask="${i}:${j}" title="把这个字段交给 AI 改">${icon("chevron")}</button>
        </div>
        ${ctrl}
        ${fd.note ? `<div class="hint" style="margin-top:5px;font-size:10.5px">${esc(fd.note)}</div>` : ""}
      </div>`;
    },

    bindPlan(p) {
      const flow = $("#chat-flow");
      const ta = $("#chat-text");
      const send = async () => {
        const text = ta.value.trim();
        if (!text || this.busy) return;
        this.busy = true;
        ta.value = "";
        flow.insertAdjacentHTML("beforeend",
          `<div class="s-msg user">${esc(text)}</div><div class="s-msg agent typing" id="typing">Steve 正在想…</div>`);
        flow.scrollTop = flow.scrollHeight;
        try {
          const np = await API.post(`/api/projects/${this.pid}/plan/chat`, { text });
          this.p = np;
          this.plan = np.plan;
          this.busy = false;
          this.renderPlan(np);
        } catch (e) {
          this.busy = false;
          $("#typing")?.remove();
          toast(e.message, "err", 7000);
          const flow2 = $("#chat-flow");
          if (flow2) flow2.insertAdjacentHTML("beforeend", `<div class="s-msg agent">${esc("刚才那步没成功：" + e.message)}</div>`);
        }
      };
      $("#chat-send").addEventListener("click", send);
      ta.addEventListener("keydown", (e) => {
        if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); send(); }
      });

      const body = $("#side-body");
      body.addEventListener("click", async (e) => {
        const sw = e.target.closest("[data-sw]");
        if (sw) {
          const [i, j] = sw.dataset.sw.split(":").map(Number);
          const f = this.plan.features[i].fields[j];
          f.value = f.value === "on" ? "off" : "on";
          sw.classList.toggle("on", f.value === "on");
          this.savePlanSoon();
          return;
        }
        const opt = e.target.closest("[data-opt]");
        if (opt) {
          const [i, j] = opt.dataset.opt.split(":").map(Number);
          this.plan.features[i].fields[j].value = opt.dataset.val;
          $$(`[data-opt="${i}:${j}"]`, body).forEach((b) => b.classList.toggle("on", b === opt));
          this.savePlanSoon();
          return;
        }
        const ask = e.target.closest("[data-ask]");
        if (ask) {
          const [i, j] = ask.dataset.ask.split(":").map(Number);
          const fd = this.plan.features[i].fields[j];
          ta.value = `把「${fd.label}」改成 `;
          ta.focus();
          ta.setSelectionRange(ta.value.length, ta.value.length);
          return;
        }
        const dn = e.target.closest("[data-delnode]");
        if (dn) {
          this.plan.notes.splice(Number(dn.dataset.delnode), 1);
          this.renderPlan(this.p);
          this.savePlanSoon();
          return;
        }
        const dr = e.target.closest("[data-delreq]");
        if (dr) {
          this.plan.requires.splice(Number(dr.dataset.delreq), 1);
          this.renderPlan(this.p);
          this.savePlanSoon();
          return;
        }
        const dk = e.target.closest("[data-kind]");
        if (dk) {
          const order = ["视觉", "手感", "机制", "反馈", "平衡"];
          const n = this.plan.notes[Number(dk.dataset.kind)];
          n.kind = order[(order.indexOf(n.kind) + 1) % order.length];
          this.renderPlan(this.p);
          this.savePlanSoon();
          return;
        }
        const df = e.target.closest("[data-delfeat]");
        if (df) {
          this.plan.features.splice(Number(df.dataset.delfeat), 1);
          this.renderPlan(this.p);
          this.savePlanSoon();
          return;
        }
        if (e.target.closest("#note-add")) {
          const val = await sModal({
            title: "添加设计备注",
            body: `<div class="fld"><label>内容</label><input type="text" id="modal-note" placeholder="例如：冻结时要有雪花粒子和玻璃碎裂声"></div>
                   <div class="fld"><label>分类</label><select id="modal-kind">
                     ${["机制", "视觉", "手感", "反馈", "平衡"].map((k) => `<option>${k}</option>`).join("")}
                   </select></div>`,
            okText: "添加",
            onOk: (w) => {
              const text = w.querySelector("#modal-note").value.trim();
              if (!text) throw new Error("写点内容");
              return { text, kind: w.querySelector("#modal-kind").value };
            },
          });
          if (val) {
            this.plan.notes.push(val);
            this.renderPlan(this.p);
            this.savePlanSoon();
          }
        }
      });

      body.addEventListener("change", (e) => {
        const t = e.target.closest("[data-txt]");
        const n = e.target.closest("[data-num]");
        if (!t && !n) return;
        const key = (t || n).dataset.txt || (t || n).dataset.num;
        const [i, j] = key.split(":").map(Number);
        this.plan.features[i].fields[j].value = (t || n).value;
        this.savePlanSoon();
      });

      $("#btn-req").addEventListener("click", async () => {
        const val = await sModal({
          title: "添加前置 Mod（做附属）",
          body: `<div class="hint" style="margin-bottom:10px">填一个已有 mod，生成的工程会作为它的附属。没有前置就留空。</div>
            <div class="fld"><label>名称</label><input type="text" id="m-req-name" placeholder="Create"></div>
            <div class="fld"><label>MOD ID</label><input type="text" id="m-req-id" placeholder="create"></div>
            <div class="fld"><label>来源</label><select id="m-req-src"><option>Modrinth</option><option>CurseForge</option><option>本地</option></select></div>`,
          okText: "添加",
          onOk: (w) => {
            const name = w.querySelector("#m-req-name").value.trim();
            if (!name) throw new Error("至少写个名称");
            return {
              name,
              id: w.querySelector("#m-req-id").value.trim() || name.toLowerCase().replace(/[^a-z0-9]+/g, "_"),
              source: w.querySelector("#m-req-src").value,
            };
          },
        });
        if (val) {
          this.plan.requires = this.plan.requires || [];
          this.plan.requires.push(val);
          this.renderPlan(this.p);
          this.savePlanSoon();
          toast("已添加前置：" + val.name, "ok");
        }
      });

      $("#btn-mat").addEventListener("click", () => this.openMaterials());

      $("#btn-build").addEventListener("click", async () => {
        const btn = $("#btn-build");
        btn.disabled = true;
        btn.innerHTML = `<span class="spinner"></span> 提交`;
        try {
          if (this.planTimer) { clearTimeout(this.planTimer); this.planTimer = null; }
          await this.savePlan(true);
          await API.post(`/api/projects/${this.pid}/build`, { mode: "fast" });
          this.p.stage = "building";
          this.renderProject();
        } catch (e) {
          toast(e.message, "err", 7000);
          btn.disabled = false;
          btn.textContent = "确认并构建";
        }
      });
    },

    savePlanSoon() {
      clearTimeout(this.planTimer);
      this.planTimer = setTimeout(() => { this.planTimer = null; this.savePlan(true).catch(() => {}); }, 700);
    },

    async savePlan(silent) {
      if (!this.plan) return;
      try {
        const p = await API.put(`/api/projects/${this.pid}/plan`, {
          notes: this.plan.notes, features: this.plan.features,
          requires: this.plan.requires, blueprint: this.plan.blueprint,
        });
        this.p = p;
        if (!silent) toast("规划已保存", "ok");
      } catch (e) {
        if (!silent) toast(e.message, "err");
        throw e;
      }
    },

    async openMaterials() {
      const data = await API.get(`/api/projects/${this.pid}/materials`);
      const items = data.items || [];
      await sModal({
        title: "项目素材",
        body: `<div class="hint" style="margin-bottom:10px">上传贴图 / 音效 / 模型，AI 生成和之后每次修改都会直接引用（把图片原样复制进工程，不会重画走样）。</div>
          <div class="drop" id="mat-drop">点击选择文件<br><span style="font-size:10.5px">png/jpg、ogg/mp3/wav、json/.bbmodel，单个 20MB</span></div>
          <div id="mat-list" style="margin-top:10px">
            ${items.length ? items.map((m) => `<div class="mat" data-m="${esc(m.name)}">
              <span class="k">${m.kind}</span><span class="n">${esc(m.name)}</span>
              <span style="font-family:var(--s-mono);font-size:9px;color:#9a9c93">${fmtBytes(m.size)}</span>
              <span class="d" data-delmat="${esc(m.name)}">×</span></div>`).join("")
              : `<div class="hint">还没有上传素材</div>`}
          </div>`,
        okText: "关闭",
        cancelText: "",
        onOk: () => true,
      });
      setTimeout(() => {
        const drop = document.querySelector("#mat-drop");
        if (drop) drop.addEventListener("click", async () => {
          const file = await UI.pickFile();
          if (!file) return;
          const fd = new FormData();
          fd.append("file", file);
          try {
            await API.upload(`/api/projects/${this.pid}/material`, fd);
            document.querySelector(".s-mask [data-close]")?.click();
            toast("素材已上传", "ok");
            this.openMaterials();
          } catch (e) { toast(e.message, "err"); }
        });
        document.querySelectorAll("[data-delmat]").forEach((b) => b.addEventListener("click", async () => {
          try {
            await API.del(`/api/projects/${this.pid}/material?name=${encodeURIComponent(b.dataset.delmat)}`);
            document.querySelector(".s-mask [data-close]")?.click();
            this.openMaterials();
          } catch (e) { toast(e.message, "err"); }
        }));
      }, 40);
    },

    /* ============================================================ 构建中 */
    renderBuild(p) {
      const st = stageOf(p);
      const planning = st === "planning";
      $("#view").innerHTML = `<div class="studio">
        ${this.bar(p, `<span class="s-chip amber">${planning ? "拆解中" : "构建中"}</span>`)}
        <div class="s-build">
          <div class="blk"><i></i><i></i><i></i></div>
          <h3>${planning ? "正在拆解你的想法" : "正在生成工程"}</h3>
          <div class="stage" id="stage-txt">${planning ? "Steve 正在读你的描述，拆成设计备注和可调功能…" : "先写代码，再逐像素画贴图，最后静态自检。"}</div>
          <div class="s-log" id="gen-log">${logHtml(p.log)}</div>
          <div style="margin-top:14px;display:flex;gap:8px;justify-content:center">
            <a class="s-btn" href="#/studio">${icon("home")} 回工坊</a>
            <button class="s-btn" id="btn-refresh">刷新进度</button>
          </div>
        </div>
      </div>`;
      $("#btn-refresh").addEventListener("click", () => this.renderProject());
      const log = $("#gen-log");
      if (log) log.scrollTop = log.scrollHeight;

      clearInterval(this.poll);
      this.poll = setInterval(async () => {
        try {
          const np = await API.get(`/api/projects/${this.pid}`);
          const box = $("#gen-log");
          if (box) { box.innerHTML = logHtml(np.log); box.scrollTop = box.scrollHeight; }
          const st2 = stageOf(np);
          const txt = $("#stage-txt");
          if (txt && !planning) {
            const last = (np.log || []).slice(-1)[0];
            if (last) txt.textContent = last.msg;
          }
          if (st2 !== "planning" && st2 !== "building") {
            clearInterval(this.poll);
            this.poll = null;
            this.p = np;
            this.plan = np.plan || this.plan;
            if (st2 === "plan") toast("规划好了，右边可以调参数", "ok");
            this.renderProject();
          }
        } catch (e) { /* 忽略偶发错误 */ }
      }, 1600);
    },

    /* ============================================================ 蓝图 */
    renderBlueprint(p) {
      const plan = p.plan || {};
      const notes = plan.notes || [];
      const feats = plan.features || [];
      const bp = plan.blueprint || {};
      const reqs = plan.requires || [];
      const versions = p.versions || [];
      const st = stageOf(p);
      const failed = st === "error";
      const ready = st === "ready";
      const isJar = (p.output_name || "").toLowerCase().endsWith(".jar");
      const dlLabel = isJar ? "下载 .jar" : p.kind === "java_mod" ? "下载 Mod" : "下载工程";

      $("#view").innerHTML = `<div class="studio">
        ${this.bar(p,
          `${failed ? `<span class="s-chip red">失败</span>` : ready ? `<span class="s-chip green">Mod 就绪</span>` : `<span class="s-chip">未构建</span>`}
           <button class="s-btn ${ready ? "primary" : ""}" id="btn-dl" ${ready ? "" : "disabled"}>${icon("download")} ${dlLabel}</button>
           <div style="position:relative">
             <button class="s-btn" id="btn-more" title="更多">···</button>
             <div id="more-menu"></div>
           </div>`,
          `<span class="s-chip green">${esc(bp.version || "1.0.0")}</span>`, "Mod 蓝图")}
        <div class="s-wrap s-bp">
          ${p.summary ? `<div class="s-bp-head"><div class="row1"><h2>${esc(bp.mod_name || p.name)}</h2>
            <span class="s-chip">${esc(bp.mod_id || "")}</span></div>
            <div class="desc">${esc(p.summary)}</div></div>` : ""}

          ${failed ? `<div class="s-notice err">${icon("alert")}
            <div><b>这一版没构建成功</b><p>${esc(p.error || "未知错误")}</p>
            <p class="muted" style="margin-top:6px">这是上次构建的报错；已在新版本修复的问题，重新构建一次即可。</p>
            <p style="margin-top:8px"><button class="s-btn sm" id="btn-retry"><span class="spinner" style="display:none"></span>重新构建</button></p>
            </div></div>` : ""}

          ${ready && p.kind === "java_mod" ? (isJar
            ? `<div class="s-notice">${icon("check")}
            <div><b>这一版是可直接安装的 .jar</b>
              <p>纯数据 Fabric 模组，需要先安装 Fabric API；下载后把 .jar 放进服务端/客户端的 mods 文件夹即可使用，无需编译。</p></div></div>`
            : `<div class="s-notice err">${icon("alert")}
            <div><b>这一版是 Java 源码，打不出能用的 .jar</b>
              <p>AI 把功能写成了 Java 源码工程，这种工程需要 JDK + Gradle 完整编译（电脑上也编不了，它依赖整个 Minecraft 映射环境）。点下面的按钮让 AI 改成纯数据实现——功能效果一样，但重新生成后直接就是可安装的 .jar。</p>
              <p style="margin-top:8px"><button class="s-btn primary sm" id="btn-pure">转成纯数据（重新生成）</button></p>
            </div></div>`) : ""}

          <div class="s-mod-box">
            <div class="s-card">
              <div class="s-mod-h">
                <b>修改这个 Mod</b>
                <div class="modes" id="mod-modes">
                  <button data-mode="fast" class="on">快速模式</button>
                  <button data-mode="pro">超级模式</button>
                </div>
                <span class="hint" id="mode-hint">只改相关文件，省时间</span>
              </div>
              <div class="s-mod-body">
                <textarea id="mod-text" placeholder="想改什么直接说。比如：让它可以无限使用，不消耗耐久；再把冷却改成 5 秒。"></textarea>
                <div class="s-mod-foot">
                  <button class="s-btn sm" id="btn-mat2">${icon("upload")} 上传素材</button>
                  <span class="count" id="mod-count">0 / 2000</span>
                  <button class="s-btn primary" id="btn-modify" ${ready ? "" : "disabled"}>提交修改</button>
                </div>
              </div>
            </div>
          </div>

          <div class="s-sec">
            <div class="s-sec-title">${icon("book")}<b>版本历史</b>
              <span class="right">${versions.length} 个版本</span></div>
            ${versions.length ? versions.slice().reverse().map((v) => `
              <div class="s-ver ${v.v === p.current_version ? "cur" : ""}" data-ver="${v.v}">
                <span class="no">v${v.v}</span>
                <span class="lbl ${v.v === p.current_version ? "now" : "ok"}">${v.label || "版本"}</span>
                <span class="txt">${esc(v.prompt || "")}</span>
                <span class="date">${ago(v.created_at)}</span>
              </div>`).join("")
              : `<div class="s-card"><div class="s-empty">还没有版本快照。点右上角「···」→「按当前规划重建」会生成 v1。</div></div>`}
          </div>

          <div class="s-sec">
            <div class="s-sec-title">${icon("cube")}<b>蓝图内容</b>
              <span class="right">功能列表（${feats.length}）</span></div>
            <div class="s-bpcard">
              <div class="part">
                <div class="plabel">前置 MOD</div>
                ${reqs.length ? reqs.map((r) => `<div class="s-req" style="margin-bottom:6px">
                  <div><b>${esc(r.name)}</b><span>${esc(r.id || "")}</span></div>
                  <select disabled><option>${esc(r.source || "Modrinth")}</option></select>
                </div>`).join("")
                : `<div class="hint">没有前置，这是一个独立工程</div>`}
              </div>
              <div class="part">
                <div class="plabel">设计备注</div>
                ${notes.length ? `<div class="s-special">
                  <div class="h">${icon("help")} 这些约束会写进生成规格</div>
                  ${notes.map((n) => `<div class="row"><span class="tag ${esc(n.kind)}" style="flex:0 0 auto;font-size:10px;padding:1px 5px;border-radius:2px">${esc(n.kind)}</span><span>${esc(n.text)}</span></div>`).join("")}
                </div>` : `<div class="hint">没有备注</div>`}
              </div>
              <div class="part s-spec">
                <div class="plabel">功能规格</div>
                <div style="font-size:12.5px;color:#4a4c45;line-height:1.7">${esc(bp.summary || p.summary || "")}</div>
                <div class="meta">
                  <span>Mod Id <b>${esc(bp.mod_id || "-")}</b></span>
                  <span>Mod Name <b>${esc(bp.mod_name || p.name)}</b></span>
                  <span>版本 <b>${esc(bp.version || "1.0.0")}</b></span>
                </div>
                <div style="margin-top:10px">
                  ${feats.length ? feats.map((f) => `<details class="s-adv" style="border-top:1px solid #f2f2ee">
                    <summary>▸ ${esc(f.name)}</summary>
                    ${(f.fields || []).map((fd) => `<div class="kv"><span>${esc(fd.label)}</span><b>${esc(fd.type === "switch" ? (fd.value === "on" ? "开启" : "关闭") : String(fd.value))}${esc(fd.unit || "")}</b></div>`).join("")}
                  </details>`).join("") : `<div class="s-empty">这个版本没有功能项</div>`}
                </div>
              </div>
              <div class="part">
                <div class="plabel">静态自检</div>
                <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">
                  <button class="s-btn sm" id="btn-check">${icon("check")} 跑一遍检查</button>
                  <span class="hint">查 JSON 语法、必需文件、贴图引用；不跑 Gradle，也不开服</span>
                </div>
                <div class="s-check" id="check-box" style="margin-top:8px"></div>
              </div>
            </div>
          </div>

          <details class="s-flow">
            <summary>对话全流程（${(plan.chat || []).length}）</summary>
            <div class="s-flow-body">${(plan.chat || []).map((m) => `<div class="s-msg ${m.role === "user" ? "user" : "agent"}">${esc(m.text)}</div>`).join("")}</div>
          </details>
          <div style="height:40px"></div>
        </div>
      </div>`;

      this.bindBlueprint(p, ready);
    },

    bindBlueprint(p, ready) {
      const ta = $("#mod-text");
      if (ta) ta.addEventListener("input", () => {
        $("#mod-count").textContent = `${ta.value.length} / 2000`;
      });

      let mode = "fast";
      $("#mod-modes")?.addEventListener("click", (e) => {
        const b = e.target.closest("[data-mode]");
        if (!b) return;
        mode = b.dataset.mode;
        $$("#mod-modes button").forEach((x) => x.classList.toggle("on", x === b));
        $("#mode-hint").textContent = mode === "pro" ? "允许重构受影响文件，更慢更彻底" : "只改相关文件，省时间";
      });

      $("#btn-modify")?.addEventListener("click", async () => {
        const text = ta.value.trim();
        if (text.length < 2) return toast("说说想改什么", "err");
        const btn = $("#btn-modify");
        btn.disabled = true;
        btn.innerHTML = `<span class="spinner"></span> 提交`;
        try {
          await API.post(`/api/projects/${this.pid}/modify`, { text, mode });
          this.p.stage = "building";
          this.renderProject();
        } catch (e) {
          toast(e.message, "err", 7000);
          btn.disabled = false;
          btn.textContent = "提交修改";
        }
      });

      $("#btn-retry")?.addEventListener("click", async () => {
        const btn = $("#btn-retry");
        btn.disabled = true;
        btn.innerHTML = `<span class="spinner"></span> 构建中`;
        try {
          await API.post(`/api/projects/${this.pid}/build`, { mode: "fast" });
          this.p.stage = "building";
          this.renderProject();
        } catch (e) {
          toast(e.message, "err", 7000);
          btn.disabled = false;
          btn.textContent = "重新构建";
        }
      });

      $("#btn-pure")?.addEventListener("click", async () => {
        const btn = $("#btn-pure");
        btn.disabled = true;
        btn.innerHTML = `<span class="spinner"></span> 转换中`;
        try {
          await API.post(`/api/projects/${this.pid}/modify`, {
            text: "改成纯数据 Fabric 模组实现：删除所有 .java、build.gradle、settings.gradle、gradle.properties，"
                + "所有功能改用 mcfunction、进度触发、配方、战利品表、标签实现；"
                + "fabric.mod.json 放工程根目录，不要 entrypoints。",
            mode: "pro",
          });
          this.p.stage = "building";
          this.renderProject();
        } catch (e) {
          toast(e.message, "err", 7000);
          btn.disabled = false;
          btn.textContent = "转成纯数据（重新生成）";
        }
      });

      $("#btn-dl")?.addEventListener("click", async () => {
        try {
          const packed = await API.post(`/api/projects/${this.pid}/pack`);
          API.saveFile(`/api/projects/${this.pid}/download`, packed.output_name || "mod.zip");
        } catch (e) { toast(e.message, "err", 7000); }
      });

      $("#btn-mat2")?.addEventListener("click", () => this.openMaterials());

      $("#btn-check")?.addEventListener("click", async () => {
        const box = $("#check-box");
        box.innerHTML = `<div class="item warn">检查中…</div>`;
        try {
          const r = await API.get(`/api/projects/${this.pid}/validate`);
          box.innerHTML = (r.issues || []).map((i) =>
            `<div class="item ${i.level}">${esc(i.text)}</div>`).join("")
            + `<div class="hint" style="margin-top:4px">${esc(r.note || "")}</div>`;
        } catch (e) {
          box.innerHTML = `<div class="item error">${esc(e.message)}</div>`;
        }
      });

      $$("[data-ver]").forEach((el) => el.addEventListener("click", async () => {
        const v = Number(el.dataset.ver);
        if (v === p.current_version) return;
        if (!(await confirmBox(`切到 v${v}`, "当前文件会被这个版本的快照替换，之后仍可切回来。", "切换", false))) return;
        try {
          await API.post(`/api/projects/${this.pid}/version`, { v });
          toast(`已切到 v${v}`, "ok");
          this.renderProject();
        } catch (e) { toast(e.message, "err"); }
      }));

      $("#btn-more")?.addEventListener("click", (e) => {
        e.stopPropagation();
        const box = $("#more-menu");
        if (box.innerHTML) { box.innerHTML = ""; return; }
        box.innerHTML = `<div class="s-menu">
          <button data-m="source">下载源码</button>
          <button data-m="textures">自定义贴图</button>
          <button data-m="files">文件与代码</button>
          <div class="sep"></div>
          <button data-m="retarget">换版本再生成</button>
          <button data-m="plan">回到规划改参数</button>
          <button data-m="rebuild">按当前规划重建</button>
        </div>`;
        const close = () => { box.innerHTML = ""; document.removeEventListener("click", close); this._docClick = null; };
        this._docClick = close;
        setTimeout(() => document.addEventListener("click", close), 0);
      });
      $("#more-menu")?.addEventListener("click", async (e) => {
        const b = e.target.closest("[data-m]");
        if (!b) return;
        const act = b.dataset.m;
        $("#more-menu").innerHTML = "";
        if (act === "source") location.href = `/api/projects/${this.pid}/source`;
        if (act === "textures") location.hash = `#/studio/${this.pid}/textures`;
        if (act === "files") location.hash = `#/studio/${this.pid}/files`;
        if (act === "plan") location.hash = `#/studio/${this.pid}/plan`;
        if (act === "retarget") {
          const cur = p.mc_version || "1.21.1";
          const fw = p.framework || "neoforge";
          const val = await sModal({
            title: "换版本再生成",
            body: `<div class="hint" style="margin-bottom:10px">会按新的目标环境重出一版，旧版本仍然保留在历史里。</div>
              <div class="fld"><label>Minecraft 版本</label><input type="text" id="m-mc" value="${esc(cur)}"></div>
              ${p.kind === "java_mod" ? `<div class="fld"><label>加载器</label><select id="m-fw">
                ${LOADERS.map(([v, t]) => `<option value="${v}" ${v === fw ? "selected" : ""}>${t}</option>`).join("")}
              </select></div>` : ""}`,
            okText: "开始重生成",
            onOk: (w) => ({
              mc_version: w.querySelector("#m-mc").value.trim(),
              framework: w.querySelector("#m-fw")?.value,
            }),
          });
          if (val) {
            try {
              await API.post(`/api/projects/${this.pid}/retarget`, val);
              this.p.stage = "building";
              this.renderProject();
            } catch (err) { toast(err.message, "err", 6000); }
          }
          return;
        }
        if (act === "rebuild") {
          try {
            await API.post(`/api/projects/${this.pid}/build`, { mode: "fast" });
            this.p.stage = "building";
            this.renderProject();
          } catch (err) { toast(err.message, "err"); }
        }
      });
    },

    /* ============================================================ 贴图 */
    async renderTextures(p) {
      const data = await API.get(`/api/projects/${p.id}/files`);
      const imgs = (data.items || []).filter((f) => f.image);
      $("#view").innerHTML = `<div class="studio">
        ${this.bar(p, `<button class="s-btn" id="btn-back-bp">${icon("chevron")} 回蓝图</button>`,
          `<span class="s-chip green">贴图替换</span>`)}
        <div class="s-wrap s-tex">
          <div class="s-notice">${icon("image")}
            <div><b>上传 PNG 替换工程里的贴图</b>
              <p>替换后需要回蓝图页重新打包，才会进入下载的 zip。${imgs.length} 张贴图，版本 v${p.current_version || 1}。</p></div>
          </div>
          ${imgs.length ? `<div class="s-tex-grid">
            ${imgs.map((f) => `<div class="s-tex-card">
              <div class="im"><img src="/api/projects/${p.id}/raw?path=${encodeURIComponent(f.path)}&t=${Date.now()}" alt=""></div>
              <div class="bd">
                <div class="nm">${esc(f.path.split("/").pop())}</div>
                <div class="pt">${esc(f.path)}</div>
                <div class="acts">
                  <button class="s-btn sm" data-replace="${esc(f.path)}">${icon("upload")} 替换</button>
                </div>
              </div>
            </div>`).join("")}
          </div>` : `<div class="s-card" style="margin-top:14px"><div class="s-empty">这个工程还没有 PNG 贴图</div></div>`}
        </div>
      </div>`;
      $("#btn-back-bp").addEventListener("click", () => { location.hash = `#/studio/${p.id}`; });
      $$("[data-replace]").forEach((b) => b.addEventListener("click", async () => {
        const path = b.dataset.replace;
        const file = await UI.pickFile();
        if (!file) return;
        const fd = new FormData();
        fd.append("path", path);
        fd.append("file", file);
        try {
          await API.upload(`/api/projects/${p.id}/asset`, fd);
          toast("已替换 " + path.split("/").pop(), "ok");
          this.renderTextures(p);
        } catch (e) { toast(e.message, "err"); }
      }));
    },

    /* ============================================================ 文件编辑 */
    async renderFiles(p) {
      const data = await API.get(`/api/projects/${p.id}/files`);
      this.files = data.items || [];
      $("#view").innerHTML = `<div class="studio">
        ${this.bar(p, `
          <button class="s-btn sm" data-act="new">${icon("plus")} 新建文件</button>
          <button class="s-btn sm" data-act="asset">${icon("upload")} 上传素材</button>
          <button class="s-btn sm" data-act="pack">${icon("download")} 打包下载</button>
          <button class="s-btn sm" id="btn-back-bp2">${icon("chevron")} 回蓝图</button>`,
          `<span class="s-chip">文件 · ${this.files.length}</span>`)}
        ${p.summary ? `<div class="gen-summary">${esc(p.summary)}</div>` : ""}
        <div class="workspace">
          <div class="tree-pane">
            <div class="tree-head"><span>FILES · ${this.files.length}</span><span>${esc(loaderLabel(p).toUpperCase())}</span></div>
            <div class="tree" id="file-tree"></div>
          </div>
          <div class="editor-pane">
            <div class="editor-bar">
              <span class="dirty-dot" id="dirty-dot"></span>
              <span class="fpath" id="active-path">未选择文件</span>
              <button class="s-btn sm ghost" data-act="save">${icon("save")} 保存</button>
              <button class="s-btn sm ghost" data-act="delete" title="删除当前文件">${icon("trash")}</button>
            </div>
            <div class="editor-host">
              <div id="cm-host" style="height:100%;display:none"></div>
              <div id="asset-host" style="position:absolute;inset:0;display:none"></div>
              <div class="editor-empty" id="editor-empty">${icon("code")}<b>从左侧选择一个文件</b>
                <span class="tiny">可以改 JSON、Java、mcfunction，也可以替换 PNG</span></div>
            </div>
          </div>
        </div>
      </div>`;
      this.p = p;
      this.renderTree();
      this.bindWorkspace();
      const first = this.files.find((f) => f.text) || this.files[0];
      if (first) this.openFile(first.path);
      $("#btn-back-bp2")?.addEventListener("click", () => { location.hash = `#/studio/${p.id}`; });
    },

    buildTree() {
      const root = { dirs: new Map(), files: [] };
      for (const f of this.files) {
        const parts = f.path.split("/");
        let node = root;
        for (let i = 0; i < parts.length - 1; i++) {
          const name = parts[i];
          if (!node.dirs.has(name)) node.dirs.set(name, { dirs: new Map(), files: [], path: parts.slice(0, i + 1).join("/") });
          node = node.dirs.get(name);
        }
        node.files.push(f);
      }
      return root;
    },

    renderTree() {
      const box = $("#file-tree");
      if (!box) return;
      const root = this.buildTree();
      const rows = [];
      const walk = (node, depth) => {
        const dirs = Array.from(node.dirs.entries()).sort((a, b) => a[0].localeCompare(b[0]));
        const files = node.files.slice().sort((a, b) => a.path.localeCompare(b.path));
        for (const [name, child] of dirs) {
          const collapsed = this.collapsed.has(child.path);
          rows.push(`<div class="tnode folder ${collapsed ? "collapsed" : ""}" data-folder="${esc(child.path)}" style="padding-left:${8 + depth * 11}px">
            <span class="caret">▾</span>${icon("folder")}<span class="tname">${esc(name)}</span></div>`);
          if (!collapsed) walk(child, depth + 1);
        }
        for (const f of files) {
          rows.push(`<div class="tnode ${this.active === f.path ? "active" : ""}" data-file="${esc(f.path)}" style="padding-left:${8 + depth * 11 + 14}px">
            ${icon(f.image ? "image" : "file")}<span class="tname">${esc(f.path.split("/").pop())}</span></div>`);
        }
      };
      walk(root, 0);
      box.innerHTML = rows.join("") || `<div class="tree-empty">还没有文件</div>`;

      $$(".tnode[data-folder]", box).forEach((el) => el.addEventListener("click", () => {
        const p = el.dataset.folder;
        if (this.collapsed.has(p)) this.collapsed.delete(p); else this.collapsed.add(p);
        this.renderTree();
      }));
      $$(".tnode[data-file]", box).forEach((el) => el.addEventListener("click", () => this.openFile(el.dataset.file)));
    },

    bindWorkspace() {
      const view = $("#view");
      if (this._click) view.removeEventListener("click", this._click);
      this._click = (e) => {
        const btn = e.target.closest("[data-act]");
        if (!btn) return;
        const act = btn.dataset.act;
        if (act === "save") this.saveFile().catch(() => {});
        if (act === "new") this.newFile();
        if (act === "asset") this.uploadAsset();
        if (act === "delete") this.deleteFile();
        if (act === "pack") this.pack();
      };
      view.addEventListener("click", this._click);
      if (this._key) window.removeEventListener("keydown", this._key);
      this._key = (e) => {
        if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "s") {
          if (document.getElementById("cm-host") && this.pid) { e.preventDefault(); this.saveFile().catch(() => {}); }
        }
      };
      window.addEventListener("keydown", this._key);
    },

    ensureEditor() {
      const host = $("#cm-host");
      if (!host) return null;
      if (!window.CodeMirror) {
        host.innerHTML = `<textarea id="fallback-editor" style="width:100%;height:100%;background:#fff;color:#222;border:0;padding:12px;font-family:var(--mono);font-size:12.5px;resize:none"></textarea>`;
        const ta = $("#fallback-editor");
        ta.addEventListener("input", () => this.markDirty(true));
        this.cm = {
          getValue: () => ta.value, setValue: (v) => { ta.value = v; },
          setOption: () => {}, refresh: () => {}, focus: () => ta.focus(),
          clearHistory: () => {}, on: () => {},
        };
        return this.cm;
      }
      if (!this.cm) {
        this.cm = CodeMirror(host, {
          value: "", lineNumbers: true, mode: "application/json", theme: "default",
          styleActiveLine: true, indentUnit: 2, tabSize: 2, lineWrapping: true,
          extraKeys: {
            "Ctrl-S": () => this.saveFile().catch(() => {}),
            "Cmd-S": () => this.saveFile().catch(() => {}),
            Tab: (cm) => cm.replaceSelection("  ", "end"),
          },
        });
        this.cm.on("change", () => { if (!this.suppress) this.markDirty(true); });
      }
      return this.cm;
    },

    modeFor(path) {
      const ext = (path.split(".").pop() || "").toLowerCase();
      if (["java", "gradle"].includes(ext)) return "text/x-java";
      if (ext === "json" || ext === "mcmeta") return "application/json";
      if (["yml", "yaml"].includes(ext)) return "text/x-yaml";
      if (["xml", "html"].includes(ext)) return "application/xml";
      if (["js", "ts"].includes(ext)) return "text/javascript";
      return "text/plain";
    },

    async openFile(path) {
      if (this.dirty) {
        try { await this.saveFile(true); }
        catch (e) { toast("上一个文件保存失败：" + e.message, "err", 6000); return; }
      }
      const f = this.files.find((x) => x.path === path);
      if (!f) return;
      this.active = path;
      this.renderTree();
      $("#active-path").textContent = path;
      $("#dirty-dot").classList.remove("on");
      $("#editor-empty").style.display = "none";
      $("#asset-host").style.display = "none";
      $("#cm-host").style.display = "none";

      if (f.image || !f.text) {
        $("#asset-host").style.display = "block";
        const url = `/api/projects/${this.pid}/raw?path=${encodeURIComponent(path)}&t=${Date.now()}`;
        if (f.image) {
          $("#asset-host").innerHTML = `<div class="asset-view">
            <img src="${url}" alt="" id="asset-img">
            <div class="aname">${esc(path)} · ${fmtBytes(f.size)}</div>
            <div class="aactions">
              <button class="s-btn sm" data-replace="${esc(path)}">${icon("upload")} 替换素材</button>
              <a class="s-btn sm" href="${url}" download>${icon("download")} 下载</a>
            </div></div>`;
          $("#asset-host [data-replace]").addEventListener("click", () => this.uploadAsset(path));
          const img = $("#asset-img");
          if (img) {
            const fit = () => {
              if (!img.naturalWidth) return;
              const base = Math.max(img.naturalWidth, img.naturalHeight);
              const scale = Math.min(16, Math.max(1, 320 / base));
              img.style.width = Math.round(img.naturalWidth * scale) + "px";
              img.style.height = Math.round(img.naturalHeight * scale) + "px";
            };
            if (img.complete) fit(); else img.addEventListener("load", fit);
          }
        } else {
          $("#asset-host").innerHTML = `<div class="editor-empty">${icon("file")}<b>二进制文件</b>
            <span class="tiny">${esc(path)} · ${fmtBytes(f.size)}</span>
            <div style="display:flex;gap:8px"><a class="s-btn sm" href="${url}" download>${icon("download")} 下载</a>
            <button class="s-btn sm" data-replace="${esc(path)}">${icon("upload")} 替换</button></div></div>`;
          $("#asset-host [data-replace]").addEventListener("click", () => this.uploadAsset(path));
        }
        return;
      }

      $("#cm-host").style.display = "block";
      const cm = this.ensureEditor();
      if (!cm) return;
      try {
        const data = await API.get(`/api/projects/${this.pid}/file?path=${encodeURIComponent(path)}`);
        this.suppress = true;
        cm.setOption("mode", this.modeFor(path));
        cm.setValue(data.content);
        cm.clearHistory?.();
        this.suppress = false;
        setTimeout(() => { cm.refresh(); cm.focus(); }, 30);
      } catch (e) {
        this.suppress = false;
        toast(e.message, "err");
      }
      this.markDirty(false);
    },

    markDirty(v) {
      this.dirty = v;
      this.rev += 1;
      $("#dirty-dot")?.classList.toggle("on", v);
      if (!v) return;
      clearTimeout(this.autoTimer);
      this.autoTimer = setTimeout(() => { this.autoTimer = null; this.saveFile(true).catch(() => {}); }, 1800);
    },

    async saveFile(quiet = false) {
      if (!this.active) {
        if (!quiet) toast("先选择一个文件", "err");
        return;
      }
      const f = this.files.find((x) => x.path === this.active);
      if (!f?.text) {
        if (!quiet) toast("二进制文件不能在这里保存", "err");
        return;
      }
      if (!this.cm) return;
      const rev = this.rev;
      const content = this.cm.getValue();
      try {
        await API.put(`/api/projects/${this.pid}/file`, { path: this.active, content });
        if (this.rev === rev) {
          this.dirty = false;
          $("#dirty-dot")?.classList.remove("on");
        } else {
          this.markDirty(true);
        }
        if (!quiet) toast("已保存 " + this.active.split("/").pop(), "ok");
      } catch (e) {
        if (!quiet) toast(e.message, "err");
        throw e;
      }
    },

    async newFile() {
      const dir = this.active ? this.active.split("/").slice(0, -1).join("/") : "";
      const path = await UI.promptBox("新建文件", "相对路径（含扩展名）", dir ? dir + "/" : "", "assets/minecraft/lang/zh_cn.json");
      if (!path) return;
      try {
        await API.put(`/api/projects/${this.pid}/file`, { path, content: "" });
        await this.reloadFiles();
        this.openFile(path);
        toast("文件已创建", "ok");
      } catch (e) { toast(e.message, "err"); }
    },

    async uploadAsset(fixedPath) {
      const file = await UI.pickFile();
      if (!file) return;
      let path = fixedPath;
      if (!path) {
        const dir = this.active ? this.active.split("/").slice(0, -1).join("/") : "";
        path = await UI.promptBox("上传素材", "保存到哪个路径", (dir ? dir + "/" : "") + file.name, file.name);
        if (!path) return;
      }
      const fd = new FormData();
      fd.append("path", path);
      fd.append("file", file);
      try {
        await API.upload(`/api/projects/${this.pid}/asset`, fd);
        await this.reloadFiles();
        await this.openFile(path);
        toast("素材已替换", "ok");
      } catch (e) { toast(e.message, "err"); }
    },

    async deleteFile() {
      if (!this.active) return;
      if (!(await confirmBox("删除文件", `确定删除 ${this.active}？`, "删除", true))) return;
      try {
        await API.del(`/api/projects/${this.pid}/file?path=${encodeURIComponent(this.active)}`);
        this.active = null;
        this.markDirty(false);
        $("#active-path").textContent = "未选择文件";
        $("#cm-host").style.display = "none";
        $("#asset-host").style.display = "none";
        $("#editor-empty").style.display = "flex";
        await this.reloadFiles();
        toast("已删除", "ok");
      } catch (e) { toast(e.message, "err"); }
    },

    async reloadFiles() {
      const data = await API.get(`/api/projects/${this.pid}/files`);
      this.files = data.items;
      this.renderTree();
    },

    async pack() {
      if (this.dirty) {
        try { await this.saveFile(true); }
        catch (e) { toast("保存失败，先处理一下再打包：" + e.message, "err", 6000); return; }
      }
      try {
        const p = await API.post(`/api/projects/${this.pid}/pack`);
        toast("打包完成：" + (p.output_name || ""), "ok");
        setTimeout(() => API.saveFile(`/api/projects/${this.pid}/download`, p.output_name || "mod.zip"), 300);
      } catch (e) { toast(e.message, "err", 5000); }
    },
  };

  window.Studio = Studio;
})();
