/* 主应用：路由 / 工作台 / 翻译任务 */
(function () {
  const { $, $$ } = Q;
  const { escapeHtml: esc, icon, toast, fmtBytes, fmtTime, statusChip, confirmBox, emptyState, debounce } = UI;

  const KIND_LABEL = {
    mod: "模组", world: "地图", template: "世界模板", resourcepack: "资源包", datapack: "数据包",
    addon: "附加包", pack: "资源包", modpack: "整合包",
  };
  const EDITION_LABEL = { java: "Java 版", bedrock: "基岩版" };

  const App = {
    meta: null,
    settings: null,
    route: { name: "home", id: null },
    poll: null,
    polling: false,
    entryState: { offset: 0, q: "", status: "", limit: 60, counts: {} },

    async boot() {
      try {
        const [meta, settings] = await Promise.all([API.get("/api/meta"), API.get("/api/settings")]);
        App.meta = meta;
        App.settings = settings;
      } catch (e) {
        document.getElementById("view").innerHTML =
          `<div class="panel"><div class="panel-body"><h2>无法连接本地服务</h2>
           <p class="muted" style="margin-top:8px">请确认 <code>python app.py</code> 仍在运行，然后刷新页面。</p></div></div>`;
        return;
      }
      App.syncApi();
      const verEl = document.querySelector(".ver");
      if (verEl && App.meta && App.meta.version) verEl.textContent = `v${App.meta.version} · LOCAL`;
      const boot = App.meta && App.meta.upgraded;
      if (boot && boot.created) {
        setTimeout(() => UI.toast(
          `已更新到 v${App.meta.version}：原有数据保留，升级前已自动备份一份`,
          "ok", 6500,
        ), 1200);
      }
      $("#btn-help").addEventListener("click", App.showHelp);
      window.addEventListener("hashchange", () => App.routeTo());
      // App 被切到后台 / 被系统回收前，再兜一次
      const flushAll = () => {
        try { App.flushEntries(); } catch (e) { /* ignore */ }
        try { window.Studio && Studio.flush(); } catch (e) { /* ignore */ }
        try { window.Skin && Skin.flush(); } catch (e) { /* ignore */ }
        try { window.Settings && Settings.flush(); } catch (e) { /* ignore */ }
      };
      window.addEventListener("pagehide", flushAll);
      document.addEventListener("visibilitychange", () => {
        if (document.visibilityState === "hidden") flushAll();
      });
      App.routeTo();
    },

    syncApi() {
      const on = !!App.settings?.api_key_set;
      const dot = $("#api-dot"), label = $("#api-label");
      if (dot) dot.className = "dot " + (on ? "on" : "warn");
      if (label) label.textContent = on ? `API 已连接 · ${App.settings.model || "未选模型"}` : "API 未配置";
    },

    routeTo() {
      clearInterval(App.poll);
      App.poll = null;
      // 离开当前页面前，把能存的全存掉：译文、代码、皮肤、设置
      App.flushEntries();
      if (window.Studio) Studio.cleanup();
      if (window.Skin) Skin.cleanup();
      if (window.Settings) Settings.cleanup();
      if (App._jobClick) {
        const v = $("#view");
        if (v) v.removeEventListener("click", App._jobClick);
        App._jobClick = null;
      }
      const hash = location.hash.replace(/^#\/?/, "") || "home";
      const parts = hash.split("/").filter(Boolean);
      let name = parts[0] || "home";
      let id = parts[1] || null;
      if (name === "studio") name = "studio";
      App.route = { name, id };
      $$("#nav a").forEach((a) => a.classList.toggle("active", a.dataset.route === name));
      App.setCrumbs(name);
      const view = $("#view");
      view.innerHTML = `<div class="loading-row"><span class="spinner"></span>加载中…</div>`;
      const fn = {
        home: App.renderHome,
        job: () => App.renderJob(id),
        studio: () => Studio.render(id),
        skin: () => Skin.render(id),
        glossary: () => Settings.renderGlossary(),
        settings: () => Settings.render(),
      }[name] || App.renderHome;
      Promise.resolve(fn()).catch((e) => {
        view.innerHTML = `<div class="panel"><div class="panel-body">
          <h2 style="font-size:16px">加载失败</h2>
          <p class="muted" style="margin-top:8px">${esc(e.message)}</p>
          <a class="btn btn-sm" href="#/home" style="margin-top:14px">${icon("home")} 返回工作台</a>
        </div></div>`;
      });
      view.scrollTop = 0;
      window.scrollTo(0, 0);
    },

    setCrumbs(name) {
      const map = {
        home: ["WORKBENCH", "工作台"],
        job: ["WORKBENCH", "翻译任务"],
        studio: ["STUDIO", "创作工坊"],
        skin: ["SKIN STUDIO", "皮肤工坊"],
        glossary: ["GLOSSARY", "术语表"],
        settings: ["CONFIG", "设置"],
      };
      const [a, b] = map[name] || map.home;
      $("#crumbs").innerHTML = `<span>${a}</span><em>/</em><span class="cur">${b}</span>`;
    },

    /* ============================================================ home */
    async renderHome() {
      const [{ items: jobs }, settings] = await Promise.all([API.get("/api/jobs"), API.get("/api/settings")]);
      App.settings = settings;
      App.syncApi();
      const view = $("#view");
      const recent = jobs.slice(0, 5);
      const totalEntries = jobs.reduce((a, j) => a + (j.stats?.total || 0), 0);
      const doneEntries = jobs.reduce((a, j) => a + (j.stats?.done || 0), 0);
      view.innerHTML = `
      <section class="hero">
        <div class="hero-top">
          <div class="hero-copy">
            <div class="eyebrow">MINECRAFT LOCALIZATION WORKBENCH</div>
            <h1 style="margin-top:14px">把整个方块世界，<br><span class="accent">翻成中文。</span></h1>
            <p class="lede">上传 <b>模组、地图、资源包</b>，AI 自动解包、逐条提取、精翻、回写、再打包。
            支持 Java 版与基岩版，保留占位符、颜色码和目录结构，一字不漏。</p>
            <div class="hero-meta">
              <span><i></i>JAVA + BEDROCK</span>
              <span><i></i>全量文本提取</span>
              <span><i></i>术语表 + 二次审校</span>
              <span><i></i>本地处理</span>
            </div>
          </div>

          <aside class="hero-aside tick-card">
            <div class="ha-head"><span>LOCAL WORKBENCH</span><span class="ha-live"><i></i>READY</span></div>
            <div class="ha-big"><b>${totalEntries.toLocaleString()}</b><span>累计提取文本 / 条</span></div>
            <div class="ha-two">
              <div><b>${jobs.length}</b><span>处理过的包</span></div>
              <div><b>${doneEntries.toLocaleString()}</b><span>已产出译文</span></div>
            </div>
            <div class="ha-pipe">
              <div class="hp on"><i></i><span>解包 · 结构识别</span><em>UNPACK</em></div>
              <div class="hp on"><i></i><span>全量文本提取</span><em>EXTRACT</em></div>
              <div class="hp on"><i></i><span>精翻 · 占位符校验</span><em>TRANSLATE</em></div>
              <div class="hp"><i></i><span>回写 · 重新打包</span><em>REPACK</em></div>
            </div>
            <div class="ha-foot">ZH_CN · JAVA + BEDROCK · OFFLINE</div>
          </aside>
        </div>
      </section>

      <div class="work-grid">
        <div class="drop tick-card" id="drop">
          <div class="cube">${icon("cube")}</div>
          <h3>把文件拖到这里</h3>
          <p>或点击选择文件。整个包会被扫描，语言文件、手册、进度、UI、地图名、对话全部提取。</p>
          <div class="formats"><span>.JAR</span><span>.ZIP</span><span>.MCPACK</span><span>.MCADDON</span><span>.MCWORLD</span><span>.MRPACK</span></div>
          <div class="hint">单个文件最大 1.2 GB · 不会上传到任何第三方</div>
          <div class="drop-progress" id="drop-progress"><i></i></div>
          <div class="dragover-note">松手开始扫描</div>
        </div>

        <div class="panel recent tick-card">
          <div class="panel-head"><h3>${icon("refresh")} 最近任务</h3><span class="badge">${jobs.length}</span></div>
          <div class="recent-list">
            ${recent.length ? recent.map((j) => `
              <a class="recent-item" href="#/job/${j.id}">
                <span class="ri-icon">${icon(j.kind === "world" ? "folder" : j.kind === "mod" ? "cube" : "image")}</span>
                <span class="ri-main">
                  <span class="ri-name">${esc(j.name)}</span>
                  <span class="ri-meta">${EDITION_LABEL[j.edition] || j.edition} · ${KIND_LABEL[j.kind] || j.kind} · ${fmtBytes(j.size)}</span>
                </span>
                ${statusChip(j.status)}
              </a>`).join("") : emptyState("cube", "还没有任务", "从左边拖一个文件进来开始")}
          </div>
        </div>
      </div>

      <div class="feature-row">
        <div class="feature">
          <span class="fno">01 / EXTRACT</span><span class="fico">${icon("code")}</span>
          <h4>全量文本提取</h4>
          <p>语言文件、Patchouli 手册、FTB 任务、进度、模组元数据、Bedrock UI 与对话、世界名——能读到的文字全部进表。</p>
        </div>
        <div class="feature">
          <span class="fno">02 / TRANSLATE</span><span class="fico">${icon("wand")}</span>
          <h4>精翻引擎</h4>
          <p>官方术语表 + AI 自动提取专名，占位符与 § 格式码保护，逐批校验、漏译补翻、二次审校。</p>
        </div>
        <div class="feature">
          <span class="fno">03 / CREATE</span><span class="fico">${icon("cube")}</span>
          <h4>AI 创作工坊</h4>
          <p>描述玩法，直接生成资源包 / 行为包 / 数据包 / 模组工程。代码和贴图都能在浏览器里改，再打包下载。</p>
        </div>
      </div>

      <div class="support-strip">
        <b>支持</b><span>JAVA 模组 .JAR</span><span>JAVA 地图</span><span>基岩 .MCPACK / .MCADDON</span><span>基岩 .MCWORLD</span><span>世界模板 .MCTEMPLATE</span><span>整合包 .MRPACK</span><span>通用资源包 .ZIP</span>
        <span style="margin-left:auto;color:var(--gold)">→ <a href="#/studio">去创作工坊</a></span>
      </div>`;

      const drop = $("#drop");
      const pick = async () => {
        const f = await UI.pickFile(".jar,.zip,.mcpack,.mcaddon,.mcworld,.mctemplate,.mrpack");
        if (f) App.upload(f);
      };
      drop.addEventListener("click", pick);
      ["dragenter", "dragover"].forEach((ev) => drop.addEventListener(ev, (e) => {
        e.preventDefault(); e.stopPropagation(); drop.classList.add("drag");
      }));
      ["dragleave", "drop"].forEach((ev) => drop.addEventListener(ev, (e) => {
        e.preventDefault(); e.stopPropagation();
        if (ev === "dragleave" && e.relatedTarget && drop.contains(e.relatedTarget)) return;
        drop.classList.remove("drag");
      }));
      drop.addEventListener("drop", (e) => {
        const f = e.dataTransfer.files?.[0];
        if (f) App.upload(f);
      });
    },

    async upload(file) {
      const ok = /\.(jar|zip|mcpack|mcaddon|mcworld|mctemplate|mrpack)$/i.test(file.name);
      if (!ok) return toast("请选择 .jar / .zip / .mcpack / .mcaddon / .mcworld / .mctemplate / .mrpack 文件", "err");
      if (file.size > 1.2e9) return toast("文件超过 1.2 GB", "err");
      const drop = $("#drop");
      const bar = $("#drop-progress");
      if (bar) { bar.classList.add("on"); bar.querySelector("i").style.width = "3%"; }
      const fd = new FormData();
      fd.append("file", file);
      fd.append("target_lang", "zh_CN");
      try {
        const job = await API.upload("/api/jobs", fd, (p) => {
          if (bar) bar.querySelector("i").style.width = Math.max(3, p * 0.92) + "%";
        });
        if (bar) bar.querySelector("i").style.width = "100%";
        toast(`已解包：提取 ${job.stats.total} 条文本`, "ok");
        location.hash = `#/job/${job.id}`;
      } catch (e) {
        toast(e.message, "err", 6000);
        if (bar) { bar.classList.remove("on"); bar.querySelector("i").style.width = "0"; }
      }
    },

    /* ============================================================ job */
    async renderJob(id) {
      if (!id) return App.renderHome();
      const job = await API.get(`/api/jobs/${id}`);
      App.job = job;
      App.entryState = { offset: 0, q: "", status: "", limit: 60, counts: {} };
      App.setJobView(job);
      App.bindJob(job);
      App.loadEntries(job);
      App.startPoll(job);
    },

    setJobView(job) {
      const view = $("#view");
      const stat = job.stats || {};
      const pct = job.progress || 0;
      const kindLabel = KIND_LABEL[job.kind] || job.kind;
      view.innerHTML = `
      <a class="back" href="#/home">${icon("chevron")} 返回工作台</a>
      <div class="job-head">
        <div style="min-width:0">
          <div class="job-title">
            <h1>${esc(job.name)}</h1>
            <span id="job-status">${statusChip(job.status)}</span>
          </div>
          <div class="tag-row">
            <span class="badge blue">${EDITION_LABEL[job.edition] || job.edition}</span>
            <span class="badge">${kindLabel}</span>
            <span class="badge muted">${esc(job.filename)}</span>
            <span class="badge muted">${fmtBytes(job.size)}</span>
          </div>
        </div>
        <div class="job-actions" id="job-actions">${App.jobActions(job)}</div>
      </div>

      <div class="job-grid">
        <div>
          <div class="panel progress-panel tick-card">
            <div class="progress-top">
              <div>
                <div class="eyebrow">TRANSLATION PROGRESS</div>
                <div class="pct" id="job-pct">${pct.toFixed(0)}<small>%</small></div>
              </div>
              <div class="mono tiny" style="color:var(--muted-2);text-align:right" id="job-state-text">
                ${App.stateText(job)}
              </div>
            </div>
            <div class="bar ${job.status === "done" || job.status === "translated" ? "done" : ""}" id="job-bar"><i style="width:${pct}%"></i></div>
            <div class="stats-grid">
              <div class="stat"><b id="st-total">${stat.total || 0}</b><span>总条目</span></div>
              <div class="stat green"><b id="st-done">${stat.done || 0}</b><span>已翻译</span></div>
              <div class="stat red"><b id="st-fail">${stat.failed || 0}</b><span>失败</span></div>
              <div class="stat gold"><b id="st-chars">${(stat.chars || 0).toLocaleString()}</b><span>字符</span></div>
            </div>
          </div>

          <div class="tabs">
            <button class="tab active" data-tab="entries">文本条目 <span class="cnt" id="cnt-all">${stat.total || 0}</span></button>
            <button class="tab" data-tab="files">文件清单 <span class="cnt">${job.files?.length || 0}</span></button>
            <button class="tab" data-tab="log">运行日志</button>
          </div>

          <div class="tab-body" id="tab-entries">
            <div class="entry-tools">
              <div class="search">${icon("code")}<input class="input" id="entry-search" placeholder="搜索原文 / 译文 / 键名…"></div>
              <div class="chips" id="entry-chips">
                <button class="chip active" data-s="">全部</button>
                <button class="chip" data-s="pending">待翻译</button>
                <button class="chip" data-s="done,edited">已翻译</button>
                <button class="chip" data-s="failed">失败</button>
              </div>
              <button class="btn btn-sm btn-ghost" id="btn-refresh-entries" title="刷新">${icon("refresh")}</button>
            </div>
            <div class="panel" style="overflow:auto">
              <table class="entry-table">
                <thead><tr><th class="c-status"></th><th class="c-src">原文</th><th class="c-dst">译文（可直接修改）</th><th class="c-loc">位置</th></tr></thead>
                <tbody id="entry-body"><tr><td colspan="4"><div class="loading-row"><span class="spinner"></span>载入条目…</div></td></tr></tbody>
              </table>
              <div class="pager" id="entry-pager"></div>
            </div>
          </div>

          <div class="tab-body" id="tab-files" style="display:none">
            <div class="panel" style="overflow:auto">
              <table class="file-table">
                <thead><tr><th>源文件</th><th>输出</th><th style="width:70px">条目</th><th style="width:110px">类型</th></tr></thead>
                <tbody>${(job.files || []).map((f) => `
                  <tr><td class="path">${esc(f.src)}</td><td class="path" style="color:var(--muted)">${esc(f.out)}</td>
                  <td class="mono">${f.count}</td><td class="ft">${esc(f.note || f.fmt)}</td></tr>`).join("") ||
                  `<tr><td colspan="4">${emptyState("file", "没有可翻译文件")}</td></tr>`}
                </tbody>
              </table>
            </div>
          </div>

          <div class="tab-body" id="tab-log" style="display:none">
            <div class="logbox" id="job-log">${App.logHtml(job.log || [])}</div>
          </div>
        </div>

        <aside class="side-stack">
          <div class="panel tick-card" id="job-side">
            <div class="panel-head"><h3>${icon("gear")} 翻译选项</h3></div>
            <div class="panel-body">
              <div class="opt-row">
                <div><div class="ol">二次审校</div><div class="od">逐条润色，更慢更准</div></div>
                <div class="switch ${App.settings?.review_pass ? "on" : ""}" data-opt="review_pass"></div>
              </div>
              <div class="opt-row">
                <div><div class="ol">自动提取术语</div><div class="od">先统一专有名词</div></div>
                <div class="switch ${App.settings?.auto_glossary ? "on" : ""}" data-opt="auto_glossary"></div>
              </div>
              <div class="opt-row">
                <div><div class="ol">并发批次</div><div class="od">接口限流时调低</div></div>
                <select class="select" id="opt-concurrency" style="width:70px;height:28px">
                  ${[1,2,3,4,6].map((n) => `<option value="${n}" ${(App.settings?.concurrency || 3) === n ? "selected" : ""}>${n}</option>`).join("")}
                </select>
              </div>
              <div class="notice" style="margin-top:10px">${icon("help")}
                <span>精翻流程：术语注入 → 分批判译 → 占位符校验 → 漏译补翻 → 二次审校。所有改动可再手动修改。</span>
              </div>
            </div>
          </div>

          ${(job.warnings || []).length ? `
          <div class="panel tick-card">
            <div class="panel-head"><h3>${icon("alert")} 扫描提示</h3></div>
            <div class="panel-body">${job.warnings.map((w) => `<div class="warnbox">${icon("alert")}<span>${esc(w)}</span></div>`).join("")}</div>
          </div>` : ""}

          <div class="panel tick-card">
            <div class="panel-head"><h3>${icon("file")} 任务信息</h3></div>
            <div class="panel-body">
              <div class="kv"><span>创建时间</span><b>${fmtTime(job.created_at)}</b></div>
              <div class="kv"><span>源文件</span><b>${esc(job.filename)}</b></div>
              <div class="kv"><span>大小</span><b>${fmtBytes(job.size)}</b></div>
              <div class="kv"><span>目标语言</span><b>简体中文</b></div>
              ${(job.auto_terms || []).length ? `<div class="kv"><span>AI 术语</span><b>${job.auto_terms.length} 条</b></div>` : ""}
              ${job.meta?.skipped ? `<div class="kv"><span>跳过非文本</span><b>${job.meta.skipped} 条</b></div>` : ""}
              <div class="kv"><span>输出</span><b>${job.output_name ? esc(job.output_name) : "尚未打包"}</b></div>
              <div class="kv"><span>项目目录</span><b class="mono" style="font-size:9px">data/jobs/${job.id}</b></div>
            </div>
          </div>
        </aside>
      </div>`;

    },

    stateText(job) {
      if (job.status === "ready") return `待开始 · ${job.stats?.total || 0} 条`;
      if (job.status === "translating") return `翻译中 · ${job.stats?.done || 0}/${job.stats?.total || 0}`;
      if (job.status === "translated") return `翻译完成 · 可校对后打包`;
      if (job.status === "packing") return `正在写入并重新打包…`;
      if (job.status === "done") return `已生成 ${esc(job.output_name || "")}`;
      if (job.status === "cancelled") return `已停止 · 可继续`;
      if (job.status === "error") return `出错 · 查看运行日志`;
      return job.status;
    },

    jobActions(job) {
      if (job.status === "translating") {
        return `<button class="btn btn-danger" data-act="cancel">${icon("stop")} 停止</button>`;
      }
      const done = job.stats?.done || 0;
      const total = job.stats?.total || 0;
      const disabled = job.status === "packing" ? "disabled" : "";
      const needMore = done < total || (job.stats?.failed || 0) > 0;
      const startLabel = done > 0 ? "继续翻译" : "开始翻译";
      const packBtn = done > 0
        ? `<button class="btn" data-act="pack" ${disabled} title="按当前译文重新打包">${icon("refresh")} 仅打包</button>`
        : "";
      const primary = job.output_name
        ? `<a class="btn btn-primary" href="/api/jobs/${job.id}/download/${encodeURIComponent(job.output_name)}">${icon("download")} 下载</a>`
        : done > 0
          ? `<button class="btn btn-primary" data-act="pack" ${disabled}>${icon("download")} 打包</button>`
          : "";
      return `
        ${packBtn}
        ${needMore ? `<button class="btn ${done ? "" : "btn-primary"}" data-act="translate" ${disabled}>${icon("play")} ${startLabel}</button>` : ""}
        ${primary}
        <button class="btn btn-ghost icon-only" data-act="delete" title="删除任务">${icon("trash")}</button>`;
    },

    bindJob(job) {
      const view = $("#view");
      $$(".tab", view).forEach((tab) => tab.addEventListener("click", () => {
        $$(".tab", view).forEach((t) => t.classList.toggle("active", t === tab));
        ["entries", "files", "log"].forEach((n) => {
          const el = $("#tab-" + n);
          if (el) el.style.display = n === tab.dataset.tab ? "" : "none";
        });
        if (tab.dataset.tab === "log") {
          const box = $("#job-log");
          if (box) box.scrollTop = box.scrollHeight;
        }
      }));

      $("#entry-chips").addEventListener("click", (e) => {
        const chip = e.target.closest(".chip");
        if (!chip) return;
        $$("#entry-chips .chip").forEach((c) => c.classList.toggle("active", c === chip));
        App.entryState.status = chip.dataset.s;
        App.entryState.offset = 0;
        App.loadEntries(App.job);
      });

      const search = $("#entry-search");
      search.addEventListener("input", debounce(() => {
        App.entryState.q = search.value.trim();
        App.entryState.offset = 0;
        App.loadEntries(App.job);
      }, 320));
      $("#btn-refresh-entries").addEventListener("click", () => App.loadEntries(App.job));

      if (App._jobClick) view.removeEventListener("click", App._jobClick);
      App._jobClick = async (e) => {
        const btn = e.target.closest("[data-act]");
        if (!btn) return;
        const act = btn.dataset.act;
        const id = App.job.id;
        if (act === "translate") {
          const payload = {
            review_pass: !!$('[data-opt="review_pass"]')?.classList.contains("on"),
            auto_glossary: !!$('[data-opt="auto_glossary"]')?.classList.contains("on"),
            concurrency: Number($("#opt-concurrency")?.value || 3),
          };
          if (!App.settings?.api_key_set) {
            toast("请先在设置页填写 API Key", "err");
            location.hash = "#/settings";
            return;
          }
          btn.disabled = true;
          btn.innerHTML = `<span class="spinner"></span> 启动中`;
          try {
            await API.post(`/api/jobs/${id}/translate`, payload);
            toast("翻译任务已启动", "ok");
            App.entryState.offset = 0;
            await App.renderJob(id);
          } catch (err) { toast(err.message, "err"); btn.disabled = false; }
        }
        if (act === "cancel") {
          if (!(await confirmBox("停止翻译", "当前批次结束后停止，已完成的译文会保留。"))) return;
          try { await API.post(`/api/jobs/${id}/cancel`); toast("已请求停止", "info"); } catch (err) { toast(err.message, "err"); }
        }
        if (act === "pack") {
          btn.disabled = true;
          btn.innerHTML = `<span class="spinner"></span> 打包中`;
          try {
            const updated = await API.post(`/api/jobs/${id}/pack`);
            await App.renderJob(id);
            if (updated.status === "done" && updated.output_name) {
              toast("打包完成", "ok");
              setTimeout(() => API.saveFile(
                `/api/jobs/${id}/download/${encodeURIComponent(updated.output_name)}`,
                updated.output_name), 400);
            } else {
              const errs = (updated.log || []).filter((l) => l.level === "error");
              toast(errs.length ? errs[errs.length - 1].msg : "打包失败，请查看运行日志", "err", 6500);
            }
          } catch (err) { toast(err.message, "err", 5000); btn.disabled = false; }
        }
        if (act === "delete") {
          if (!(await confirmBox("删除任务", "会删除解包文件、译文和输出包，且不可恢复。", "删除", true))) return;
          try { await API.del(`/api/jobs/${id}`); toast("已删除", "ok"); location.hash = "#/home"; } catch (err) { toast(err.message, "err"); }
        }
      };
      view.addEventListener("click", App._jobClick);

      $$(".switch", view).forEach((sw) => {
        if (job.status === "translating") return;
        sw.addEventListener("click", () => sw.classList.toggle("on"));
      });
    },

    logHtml(log) {
      if (!log || !log.length) return `<div class="muted tiny">暂无日志</div>`;
      return log.map((l) => {
        const d = new Date(l.t * 1000);
        const p = (x) => String(x).padStart(2, "0");
        return `<div class="logline ${l.level || "info"}"><span class="lt">${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}</span><span class="lm">${esc(l.msg)}</span></div>`;
      }).join("");
    },

    async loadEntries(job) {
      if (!job) return;
      const s = App.entryState;
      const body = $("#entry-body");
      if (!body) return;
      body.innerHTML = `<tr><td colspan="4"><div class="loading-row"><span class="spinner"></span>载入条目…</div></td></tr>`;
      try {
        const q = new URLSearchParams({ offset: s.offset, limit: s.limit, q: s.q, status: s.status });
        const data = await API.get(`/api/jobs/${job.id}/entries?${q}`);
        s.counts = data.counts || {};
        App.renderEntries(data);
        const all = Object.values(s.counts).reduce((a, b) => a + b, 0);
        const cAll = $("#cnt-all");
        if (cAll) cAll.textContent = all;
      } catch (e) {
        body.innerHTML = `<tr><td colspan="4"><div class="empty"><b>${esc(e.message)}</b></div></td></tr>`;
      }
    },

    renderEntries(data) {
      const body = $("#entry-body");
      const pager = $("#entry-pager");
      const s = App.entryState;
      if (!data.items.length) {
        body.innerHTML = `<tr><td colspan="4">${emptyState("book", "没有符合条件的条目", s.q ? "换个关键词试试" : "开始翻译后这里会显示结果")}</td></tr>`;
        pager.innerHTML = "";
        return;
      }
      body.innerHTML = data.items.map((e) => {
        const loc = `${e.file}${e.path != null && e.path !== "whole" ? " · " + (Array.isArray(e.path) ? e.path.join(" / ") : e.path) : ""}`;
        return `<tr>
          <td><span class="sdot ${e.status}" title="${esc(e.note || e.status)}"></span></td>
          <td><div class="src-text">${esc(e.src)}</div></td>
          <td><textarea class="cell-edit" data-eid="${e.id}" rows="1" spellcheck="false"
             placeholder="尚未翻译">${esc(e.dst || "")}</textarea></td>
          <td><div class="loc-text" title="${esc(loc)}">${esc(loc)}</div></td>
        </tr>`;
      }).join("");

      $$(".cell-edit", body).forEach((ta) => {
        App.autosize(ta);
        ta.addEventListener("input", () => {
          App.autosize(ta);
          ta.classList.add("dirty");
          App.queueEntrySave(ta);
        });
        ta.addEventListener("blur", () => {
          clearTimeout(ta._saveTimer);
          ta._saveTimer = null;
          if (ta.classList.contains("dirty")) App.saveEntry(ta);
        });
        ta.addEventListener("keydown", (e) => {
          if (e.key === "Escape") ta.blur();
          if ((e.ctrlKey || e.metaKey) && e.key === "Enter") ta.blur();
        });
      });

      const end = Math.min(data.offset + data.limit, data.total);
      pager.innerHTML = `
        <span>${data.total ? data.offset + 1 : 0}–${end} / ${data.total} 条</span>
        <div class="pg-btns">
          <button class="btn btn-sm btn-ghost" data-pg="-1" ${data.offset <= 0 ? "disabled" : ""}>上一页</button>
          <button class="btn btn-sm btn-ghost" data-pg="1" ${end >= data.total ? "disabled" : ""}>下一页</button>
        </div>`;
      $$("[data-pg]", pager).forEach((b) => b.addEventListener("click", () => {
        s.offset = Math.max(0, s.offset + Number(b.dataset.pg) * s.limit);
        App.loadEntries(App.job);
        window.scrollTo({ top: 260, behavior: "smooth" });
      }));
    },

    autosize(ta) {
      ta.style.height = "auto";
      ta.style.height = Math.min(ta.scrollHeight + 2, 220) + "px";
    },

    /** 译文边打边存：停止输入 0.9 秒就写盘，切页面前再兜一次 */
    queueEntrySave(ta) {
      clearTimeout(ta._saveTimer);
      ta._saveTimer = setTimeout(() => {
        ta._saveTimer = null;
        App.saveEntry(ta, true);
      }, 900);
    },

    async saveEntry(ta, quiet = false) {
      if (!App.job) return;
      const val = ta.value;
      try {
        await API.patch(`/api/jobs/${App.job.id}/entries/${ta.dataset.eid}`, { text: val });
        if (ta.value === val) ta.classList.remove("dirty");
        const dot = ta.closest("tr")?.querySelector(".sdot");
        if (dot) dot.className = "sdot " + (val.trim() ? "edited" : "pending");
      } catch (e) {
        if (!quiet) toast(e.message, "err");
      }
    },

    flushEntries() {
      if (!App.job) return;
      $$("#entry-body .cell-edit.dirty").forEach((ta) => {
        clearTimeout(ta._saveTimer);
        ta._saveTimer = null;
        API.flush(`/api/jobs/${App.job.id}/entries/${ta.dataset.eid}`, { text: ta.value }, "PATCH");
        ta.classList.remove("dirty");
      });
    },

    startPoll(job) {
      clearInterval(App.poll);
      if (!["translating", "packing"].includes(job.status)) return;
      App.poll = setInterval(async () => {
        if (App.polling) return;
        App.polling = true;
        const jobId = job.id;
        try {
          const j = await API.get(`/api/jobs/${jobId}`);
          // 已经离开这个任务页：丢弃这次轮询结果，别把别的页面顶掉
          if (App.route.name !== "job" || App.route.id !== jobId) return;
          App.updateJobDom(j);
          if (!["translating", "packing"].includes(j.status)) {
            clearInterval(App.poll);
            App.poll = null;
            await App.renderJob(j.id);
            if (j.status === "translated") toast("翻译完成，可以校对或打包了", "ok");
            if (j.status === "done") toast("打包完成", "ok");
            if (j.status === "error") toast("任务出错，请查看日志", "err", 6000);
          }
        } catch (e) { /* 轮询失败静默 */ } finally {
          App.polling = false;
        }
      }, 1500);
    },

    updateJobDom(job) {
      const st = $("#job-status");
      if (st) st.innerHTML = statusChip(job.status);
      const pct = job.progress || 0;
      const pctEl = $("#job-pct");
      if (pctEl) pctEl.innerHTML = `${pct.toFixed(0)}<small>%</small>`;
      const bar = $("#job-bar");
      if (bar) bar.querySelector("i").style.width = pct + "%";
      const map = { total: job.stats?.total, done: job.stats?.done, fail: job.stats?.failed };
      Object.entries(map).forEach(([k, v]) => {
        const el = $("#st-" + k);
        if (el) el.textContent = v || 0;
      });
      const chars = $("#st-chars");
      if (chars) chars.textContent = (job.stats?.chars || 0).toLocaleString();
      const stateText = $("#job-state-text");
      if (stateText) stateText.textContent = App.stateText(job);
      const actions = $("#job-actions");
      if (actions) actions.innerHTML = App.jobActions(job);
      const log = $("#job-log");
      if (log && $("#tab-log").style.display !== "none") {
        log.innerHTML = App.logHtml(job.log);
        log.scrollTop = log.scrollHeight;
      }
      if (job.stats) {
        const c = $("#cnt-all");
        if (c) c.textContent = job.stats.total || 0;
      }
    },

    showHelp() {
      UI.dialog({
        title: "怎么用",
        body: `
          <div style="display:flex;flex-direction:column;gap:12px">
            <div><b style="color:var(--gold-2)">1. 配置 AI</b><div>设置页填 OpenAI 兼容的 Base URL、API Key、模型名，点“测试连接”。</div></div>
            <div><b style="color:var(--gold-2)">2. 上传文件</b><div>把 .jar / .mcpack / .mcaddon / .mcworld / .mctemplate / .zip 拖进工作台，自动解包并列出所有文本。</div></div>
            <div><b style="color:var(--gold-2)">3. 翻译</b><div>开始翻译后可实时看进度；每条译文都能手动改，改完再打包。</div></div>
            <div><b style="color:var(--gold-2)">4. 下载</b><div>输出包会保留原目录结构，语言文件是新增的 zh_cn / zh_CN，原文件不覆盖。</div></div>
            <div class="notice" style="margin-top:4px">${icon("alert")}<span>区域文件（.mca）与基岩 LevelDB 里的告示牌/成书正文暂不改写，避免损坏存档；工具会在扫描提示里列出。</span></div>
          </div>`,
        footer: `<button class="btn btn-primary" data-close>知道了</button>`,
      });
    },
  };

  window.App = App;
})();
