/* 设置页 & 术语表 */
(function () {
  const { $, $$ } = Q;
  const { escapeHtml: esc, icon, toast, confirmBox, fmtBytes, fmtTime, dialog } = UI;

  const Settings = {
    _timer: null,
    _dirty: false,
    _saving: false,

    async render() {
      const [s, st] = await Promise.all([
        API.get("/api/settings"),
        API.get("/api/storage").catch(() => null),
      ]);
      App.settings = s;
      App.syncApi();
      const view = $("#view");
      const backups = st?.backups || [];
      const lastBackup = backups[0];
      view.innerHTML = `
      <div class="page-head">
        <div>
          <div class="eyebrow">CONFIGURATION</div>
          <h1 style="margin-top:10px">设置</h1>
          <p class="sub">填一个 OpenAI 兼容接口即可。密钥保存在本机 data/settings.json，不会上传。</p>
        </div>
        <div class="badge ${s.api_key_set ? "green" : "red"}">${s.api_key_set ? "API 已配置" : "API 未配置"}</div>
      </div>

      <div class="settings-grid">
        <div style="display:flex;flex-direction:column;gap:16px">
          <div class="panel tick-card">
            <div class="panel-head"><h3>${icon("wand")} AI 接口</h3><span class="badge gold">OPENAI COMPATIBLE</span></div>
            <div class="panel-body">
              <div class="field">
                <label>BASE URL</label>
                <input class="input" id="set-base_url" value="${esc(s.base_url)}" placeholder="https://api.openai.com/v1">
                <div class="hint">填到 /v1 即可，也支持完整的 /chat/completions 地址。DeepSeek、Moonshot、硅基流动、OneAPI 等都兼容。</div>
                <div class="hint warn-hint" id="base-warn" hidden></div>
              </div>
              <div class="field">
                <label>API KEY</label>
                <div class="field-inline">
                  <input class="input" id="set-api_key" type="password" placeholder="${s.api_key_set ? (String(s.api_key_hint).includes("…") ? "已保存（" + esc(s.api_key_hint) + "），留空不修改" : "已保存，留空不修改") : "sk-…"}">
                  ${s.api_key_set ? `<button class="btn btn-sm btn-ghost" id="btn-clear-key">清除</button>` : ""}
                </div>
              </div>
              <div class="form-row">
                <div class="field">
                  <label>模型</label>
                  <div class="field-inline">
                    <input class="input" id="set-model" list="model-options" value="${esc(s.model)}" placeholder="gpt-4o-mini / deepseek-chat">
                    <button class="btn btn-sm" id="btn-models" type="button">获取列表</button>
                  </div>
                  <datalist id="model-options"></datalist>
                  <div class="hint" id="model-hint">点「获取列表」读取接口可用模型，也可以直接手填。</div>
                </div>
                <div class="field"><label>并发批次</label>
                  <select class="select" id="set-concurrency">
                    ${[1, 2, 3, 4, 5, 6].map((n) => `<option value="${n}" ${n === s.concurrency ? "selected" : ""}>${n}</option>`).join("")}
                  </select>
                </div>
              </div>
              <div class="form-row">
                <div class="field"><label>温度 TEMPERATURE</label><input class="input" id="set-temperature" type="number" step="0.1" min="0" max="2" value="${s.temperature}"></div>
                <div class="field"><label>最大输出 TOKENS</label><input class="input" id="set-max_tokens" type="number" min="512" max="32000" value="${s.max_tokens}"></div>
              </div>
              <div class="form-row">
                <div class="field"><label>单批字符数</label><input class="input" id="set-batch_chars" type="number" min="600" max="12000" value="${s.batch_chars}"></div>
                <div class="field"><label>超时（秒）</label><input class="input" id="set-timeout" type="number" min="30" max="900" value="${s.timeout}"></div>
              </div>
              <div class="field">
                <label>附加提示词（可选）</label>
                <textarea class="textarea" id="set-extra_prompt" placeholder="例如：这是一款修仙主题模组，境界名保留意译，人名音译…">${esc(s.extra_prompt || "")}</textarea>
              </div>
              <div style="display:flex;gap:8px;margin-top:6px;align-items:center;flex-wrap:wrap">
                <button class="btn btn-primary" id="btn-save">${icon("save")} 保存</button>
                <button class="btn" id="btn-test">${icon("refresh")} 测试连接</button>
                <button class="btn" id="btn-diag">${icon("search")} 深度自检</button>
                <span class="skin-save-state" id="set-state">已保存</span>
                <span class="test-result" id="test-result"></span>
              </div>
              <div id="test-diag"></div>
              <div class="hint" style="margin-top:8px">改动会自动保存，切页面、退到后台也会先写盘，不用记着点「保存」。</div>
            </div>
          </div>

          <div class="panel tick-card">
            <div class="panel-head"><h3>${icon("gear")} 翻译默认行为</h3><span class="badge">AUTO SAVE</span></div>
            <div class="panel-body">
              <div class="opt-row">
                <div><div class="ol">二次审校</div><div class="od">译完再让模型逐条润色，质量更高，耗时约 ×1.6</div></div>
                <div class="switch ${s.review_pass ? "on" : ""}" data-set="review_pass"></div>
              </div>
              <div class="opt-row">
                <div><div class="ol">自动提取术语</div><div class="od">先扫一遍文本，提取专有名词并统一译名</div></div>
                <div class="switch ${s.auto_glossary ? "on" : ""}" data-set="auto_glossary"></div>
              </div>
              <div class="opt-row">
                <div><div class="ol">JSON 模式</div><div class="od">接口不支持 response_format 时可关闭</div></div>
                <div class="switch ${s.json_mode ? "on" : ""}" data-set="json_mode"></div>
              </div>
              <div class="notice" style="margin-top:10px">${icon("help")}
                <span>“精翻”依赖：官方术语表 + 项目术语提取 + 占位符校验 + 漏译补翻 + 二次审校。建议打开前两项，并使用能力较强的模型。</span>
              </div>
            </div>
          </div>
        </div>

        <div style="display:flex;flex-direction:column;gap:16px">
          <div class="panel tick-card">
            <div class="panel-head"><h3>${icon("save")} 数据与备份</h3><span class="badge ${lastBackup ? "green" : "muted"}">${lastBackup ? "已备份" : "未备份"}</span></div>
            <div class="panel-body">
              <div class="kv"><span>数据目录</span><b class="mono" style="font-size:9px;word-break:break-all">${st ? esc(st.data_dir) : "—"}</b></div>
              <div class="kv"><span>占用空间</span><b>${st ? fmtBytes(st.size) : "—"}</b></div>
              ${st?.sizes ? `
              <div class="kv"><span>· 任务解包缓存</span><b>${fmtBytes(st.sizes.jobs_work)}</b></div>
              <div class="kv"><span>· 任务源包</span><b>${fmtBytes(st.sizes.jobs_input)}</b></div>
              <div class="kv"><span>· 任务成品</span><b>${fmtBytes(st.sizes.jobs_out)}</b></div>
              <div class="kv"><span>· 创作工程</span><b>${fmtBytes(st.sizes.projects)}</b></div>
              <div class="kv"><span>· 皮肤</span><b>${fmtBytes(st.sizes.skins)}</b></div>
              <div class="kv"><span>· 自动备份</span><b>${fmtBytes(st.sizes.backups)}</b></div>` : ""}
              <div class="kv"><span>任务 / 工程 / 皮肤</span><b>${st ? `${st.jobs} / ${st.projects} / ${st.skins}` : "—"}</b></div>
              <div class="kv"><span>最近自动备份</span><b style="font-size:10px">${lastBackup ? `${fmtTime(lastBackup.time)} · ${fmtBytes(lastBackup.size)}` : "暂无"}</b></div>
              <div class="backup-actions">
                <a class="btn btn-sm" id="btn-backup" href="/api/backup">${icon("download")} 导出备份</a>
                <button class="btn btn-sm" id="btn-restore">${icon("upload")} 导入备份</button>
                <button class="btn btn-sm btn-ghost" id="btn-backup-list">${icon("folder")} 自动备份 ${backups.length}</button>
              </div>
              ${st?.sizes ? `
              <div class="backup-actions" style="margin-top:8px">
                <button class="btn btn-sm btn-ghost" id="btn-clean-work" ${st.sizes.jobs_work > 0 ? "" : "disabled"}>${icon("trash")} 清理解包缓存 ${st.sizes.jobs_work > 0 ? `(${fmtBytes(st.sizes.jobs_work)})` : ""}</button>
                <button class="btn btn-sm btn-ghost" id="btn-clean-backups" ${backups.length > 1 ? "" : "disabled"}>${icon("trash")} 旧备份只留 1 份</button>
                <button class="btn btn-sm btn-ghost" id="btn-clean-all">${icon("trash")} 一键清理</button>
              </div>
              <div class="hint" style="margin-top:8px">解包缓存删掉不影响译文和已下载成品，之后重新打包会自动从源包解包。手机系统设置里显示的「缓存」主要是 Python 运行环境解压出来的文件（约 150MB），系统清理缓存后下次启动会自动重建，不影响你的数据。</div>` : ""}
              <div class="notice" style="margin-top:10px">${icon("alert")}
                <span>覆盖安装会保留全部数据；只有<b>卸载</b>才会清空。换机、重装或换签名版本前，先导出一份备份，装好后导入即可。</span>
              </div>
            </div>
          </div>

          <div class="panel tick-card">
            <div class="panel-head"><h3>${icon("cube")} 运行信息</h3></div>
            <div class="panel-body">
              <div class="kv"><span>版本</span><b>v${esc(App.meta?.version || "1.2.0")}</b></div>
              <div class="kv"><span>处理方式</span><b>本机 · 127.0.0.1</b></div>
              <div class="kv"><span>任务目录</span><b class="mono" style="font-size:9px">data/jobs</b></div>
              <div class="kv"><span>工程目录</span><b class="mono" style="font-size:9px">data/projects</b></div>
              <div class="kv"><span>支持格式</span><b>.jar .zip .mcpack .mcaddon .mcworld .mctemplate .mrpack</b></div>
              <div class="kv"><span>目标语言</span><b>简体中文</b></div>
              <div class="kv"><span>下载位置</span><b class="mono" style="font-size:9px">内部存储/Download</b></div>
            </div>
          </div>

          <div class="panel tick-card">
            <div class="panel-head"><h3>${icon("download")} 下载的文件在哪</h3></div>
            <div class="panel-body" style="display:flex;flex-direction:column;gap:8px">
              <span>点「下载」后弹窗上可以直接<b>打开 / 分享</b>文件；文件固定保存在手机的
              <b>「下载」（内部存储 Download）目录</b>里，不套子文件夹，用任意文件管理器都能直接看到。
              系统的「下载」应用里也能看到。</span>
            </div>
          </div>

          <div class="panel tick-card">
            <div class="panel-head"><h3>${icon("alert")} 已知边界</h3></div>
            <div class="panel-body" style="display:flex;flex-direction:column;gap:8px">
              <div class="warnbox">${icon("alert")}<span>Java 地图的区域文件（region/*.mca）里的告示牌、成书正文不会被改写，避免损坏存档。</span></div>
              <div class="warnbox">${icon("alert")}<span>基岩版世界数据库（db/LevelDB）同理不处理；世界名、语言文件、UI、对话、清单会正常翻译。</span></div>
              <div class="warnbox">${icon("alert")}<span>已签名 JAR 会被移除签名文件后重打包，否则改包后无法加载。</span></div>
            </div>
          </div>
        </div>
      </div>`;

      this.bind(s, backups);
    },

    /* ------------------------------------------------------------ 自动保存 */

    collect() {
      const num = (sel, fallback) => {
        const v = Number($(sel)?.value);
        return Number.isFinite(v) && v > 0 ? v : fallback;
      };
      const payload = {
        base_url: $("#set-base_url")?.value.trim() || "",
        model: $("#set-model")?.value.trim() || "",
        concurrency: num("#set-concurrency", 3),
        temperature: Number($("#set-temperature")?.value) || 0,
        max_tokens: num("#set-max_tokens", 8192),
        batch_chars: num("#set-batch_chars", 2400),
        timeout: num("#set-timeout", 300),
        extra_prompt: $("#set-extra_prompt")?.value || "",
        review_pass: !!$('[data-set="review_pass"]')?.classList.contains("on"),
        auto_glossary: !!$('[data-set="auto_glossary"]')?.classList.contains("on"),
        json_mode: !!$('[data-set="json_mode"]')?.classList.contains("on"),
      };
      const key = $("#set-api_key")?.value.trim();
      if (key) payload.api_key = key;
      return payload;
    },

    setState(text) {
      const el = $("#set-state");
      if (!el) return;
      el.textContent = text;
      el.className = "skin-save-state" + (text === "已保存" ? " ok" : text === "保存中…" ? " busy" : " dirty");
    },

    markDirty() {
      this._dirty = true;
      this.setState("待保存");
      clearTimeout(this._timer);
      this._timer = setTimeout(() => this.save(false), 800);
    },

    async save(manual) {
      const payload = this.collect();
      if (this._saving) { this._again = true; return; }
      this._saving = true;
      clearTimeout(this._timer);
      this._timer = null;
      this.setState("保存中…");
      try {
        const next = await API.post("/api/settings", payload);
        App.settings = next;
        App.syncApi();
        this._dirty = false;
        if (payload.api_key) {
          const field = $("#set-api_key");
          if (field) {
            field.value = "";
            field.placeholder = "已保存（" + (next.api_key_hint || "已保存") + "），留空则不修改";
          }
        }
        this.setState("已保存");
        if (manual) toast("设置已保存", "ok");
      } catch (e) {
        this.setState("保存失败");
        if (manual) toast(e.message, "err");
      } finally {
        this._saving = false;
        if (this._again) { this._again = false; this.markDirty(); }
      }
    },

    /** 切页 / 退后台时同步兜底，不等防抖 */
    flush() {
      if (!this._dirty || !$("#set-base_url")) return;
      const payload = this.collect();
      API.flush("/api/settings", payload, "POST");
      if (payload.api_key) {
        const field = $("#set-api_key");
        if (field) field.value = "";
      }
      this._dirty = false;
    },

    cleanup() {
      clearTimeout(this._timer);
      this._timer = null;
      if ($("#term-body")) this.flushGlossary();
      this.flush();
    },

    /** 术语表没点保存就切页时，把表格内容直接写盘 */
    flushGlossary() {
      if (!this._termsDirty || !$("#term-body")) return;
      const items = [];
      $$("#term-body tr").forEach((tr) => {
        const obj = {};
        tr.querySelectorAll("input[data-k]").forEach((i) => { obj[i.dataset.k] = i.value.trim(); });
        if (obj.en && obj.zh) items.push(obj);
      });
      API.flush("/api/glossary", { items }, "POST");
      this._termsDirty = false;
    },

    bind(s, backups) {
      $$("[data-set]").forEach((sw) => sw.addEventListener("click", () => {
        sw.classList.toggle("on");
        this.markDirty();
      }));

      $$("#view #set-base_url, #view #set-model, #view #set-concurrency, #view #set-temperature, #view #set-max_tokens, #view #set-batch_chars, #view #set-timeout, #view #set-extra_prompt")
        .forEach((el) => {
          el.addEventListener("input", () => this.markDirty());
          el.addEventListener("change", () => this.markDirty());
        });

      // 密钥不逐字保存，离开输入框或切页面时才写
      const keyField = $("#set-api_key");
      if (keyField) {
        const push = () => {
          if (!keyField.value.trim()) return;
          this.save(true);
        };
        keyField.addEventListener("blur", push);
        keyField.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); push(); } });
      }

      $("#btn-save").addEventListener("click", () => this.save(true));

      $("#btn-models").addEventListener("click", async () => {
        const btn = $("#btn-models");
        const hint = $("#model-hint");
        const input = $("#set-model");
        btn.disabled = true;
        btn.textContent = "读取中…";
        hint.className = "hint";
        hint.textContent = "正在请求 /v1/models …";
        try {
          const res = await API.post("/api/models", {
            base_url: $("#set-base_url").value.trim(),
            api_key: $("#set-api_key").value.trim(),
          });
          const items = res.items || [];
          $("#model-options").innerHTML = items
            .map((m) => `<option value="${esc(m.id)}"></option>`).join("");
          hint.className = "hint ok";
          hint.textContent = `读取到 ${res.count} 个模型，点输入框可直接选。`;
          if (!input.value.trim() && items.length) {
            input.value = items[0].id;
            this.markDirty();
          }
          toast(`已获取 ${res.count} 个模型`, "ok");
        } catch (e) {
          hint.className = "hint err";
          hint.textContent = e.message + "（仍可手动填写）";
        } finally {
          btn.disabled = false;
          btn.textContent = "获取列表";
        }
      });

      $("#btn-test").addEventListener("click", async () => {
        const out = $("#test-result");
        const btn = $("#btn-test");
        const diag = $("#test-diag");
        out.className = "test-result";
        out.textContent = "连接中…";
        if (diag) diag.innerHTML = "";
        btn.disabled = true;
        try {
          const payload = {
            base_url: $("#set-base_url").value.trim(),
            model: $("#set-model").value.trim(),
            api_key: $("#set-api_key").value.trim() || undefined,
          };
          const r = await API.post("/api/settings/test", payload);
          if (r.ok) {
            out.className = "test-result ok";
            out.textContent = `连接成功 · ${r.model} · ${r.latency_ms}ms`;
          } else {
            out.className = "test-result err";
            out.textContent = r.message || "连接失败";
            if (diag) diag.innerHTML = UI.diagHtml(r.detail);
          }
        } catch (e) {
          out.className = "test-result err";
          out.textContent = e.message;
        }
        btn.disabled = false;
      });

      const diagBtn = $("#btn-diag");
      if (diagBtn) diagBtn.addEventListener("click", async () => {
        const box = $("#test-diag");
        const out = $("#test-result");
        out.className = "test-result";
        out.textContent = "逐层检查中…";
        box.innerHTML = "";
        diagBtn.disabled = true;
        try {
          const r = await API.post("/api/diagnose", {
            base_url: $("#set-base_url").value.trim(),
            model: $("#set-model").value.trim(),
            api_key: $("#set-api_key").value.trim() || undefined,
          });
          out.className = "test-result " + (r.ok ? "ok" : "err");
          out.textContent = r.ok ? "自检通过" : "自检发现问题";
          const rows = (r.steps || []).map((st) => `
            <li class="dstep ${st.ok ? "ok" : "bad"}">
              <i>${st.ok ? "✓" : "✕"}</i>
              <b>${esc(st.name)}</b>
              <span>${esc(st.note || "")}</span>
              ${st.ms ? `<em>${st.ms}ms</em>` : ""}
            </li>`).join("");
          box.innerHTML = `<div class="diag"><div class="diag-head"><span>逐层自检 · ${esc(r.endpoint || "")}</span>
            <button type="button" class="diag-copy">复制</button></div>
            <ul class="dsteps">${rows}</ul><pre class="dpre">${esc((r.steps || []).map(s2 => `${s2.ok ? "✓" : "✕"} ${s2.name}：${s2.note}`).join("\n"))}</pre></div>`;
        } catch (e) {
          out.className = "test-result err";
          out.textContent = e.message;
        }
        diagBtn.disabled = false;
      });

      // OpenAI / Anthropic 官方域名在境内基本连不通，填了先提醒一句
      const baseInput = $("#set-base_url");
      const baseWarn = $("#base-warn");
      const OFFICIAL = [
        ["api.openai.com", "api.openai.com 在中国大陆通常无法直连，直连会表现为超时或空响应。用中转地址，或确认当前网络环境可用。"],
        ["api.anthropic.com", "api.anthropic.com 在中国大陆通常无法直连，需要中转地址。"],
      ];
      const syncBaseWarn = () => {
        if (!baseInput || !baseWarn) return;
        const v = baseInput.value.trim().toLowerCase();
        const hit = OFFICIAL.find(([host]) => v.includes(host));
        baseWarn.hidden = !hit;
        baseWarn.textContent = hit ? hit[1] : "";
      };
      if (baseInput) {
        syncBaseWarn();
        baseInput.addEventListener("input", syncBaseWarn);
      }

      const clear = $("#btn-clear-key");
      if (clear) clear.addEventListener("click", async () => {
        if (!(await confirmBox("清除 API Key", "清除后需要重新填写才能翻译。", "清除", true))) return;
        await API.post("/api/settings", { clear_key: true });
        this._dirty = false;
        toast("已清除", "ok");
        this.render();
      });

      // ------------------------------------------------ 清理
      const clean = async (what, label) => {
        if (!(await confirmBox(label, "清理不会删掉任务译文、工程和成品文件，只删除可再生的缓存/旧备份。", "清理", true))) return;
        try {
          const r = await API.post("/api/storage/cleanup", { what });
          toast(r.freed > 0 ? `已释放 ${fmtBytes(r.freed)}` : "没有可清理的内容", "ok");
          this.render();
        } catch (e) {
          toast(e.message, "err", 6000);
        }
      };
      $("#btn-clean-work")?.addEventListener("click", () => clean("work", "清理解包缓存"));
      $("#btn-clean-backups")?.addEventListener("click", () => clean("backups", "清理旧自动备份"));
      $("#btn-clean-all")?.addEventListener("click", () => clean("all", "一键清理"));

      // ------------------------------------------------ 备份
      $("#btn-restore")?.addEventListener("click", () => this.restore(backups));
      $("#btn-backup-list")?.addEventListener("click", () => {
        if (!backups.length) return toast("还没有自动备份，升级一次版本后会出现", "info");
        dialog({
          title: "自动备份",
          body: `<div class="backup-list">${backups.map((b) => `
            <a class="backup-item" href="/api/backups/${encodeURIComponent(b.name)}">
              <span class="bi-name">${esc(b.name)}</span>
              <span class="bi-meta">${fmtTime(b.time)} · ${fmtBytes(b.size)}</span>
              <span class="bi-dl">${icon("download")}</span>
            </a>`).join("")}</div>
            <div class="hint" style="margin-top:10px">每次版本升级、首次以新版本启动时会自动留一份，最多保留 2 份。</div>`,
          footer: `<button class="btn btn-ghost" data-close>关闭</button>`,
        });
      });
    },

    async restore(backups = []) {
      const f = await UI.pickFile(".zip");
      if (!f) return;
      if (!(await confirmBox(
        "导入备份",
        "会用备份里的设置、术语表、任务译文、工程和皮肤覆盖同名条目（备份里没有的内容保持不动）。导入后页面会刷新。",
        "导入",
      ))) return;
      const fd = new FormData();
      fd.append("file", f);
      try {
        const r = await API.upload("/api/backup/restore", fd);
        toast(`已恢复 ${r.restored} 个文件，正在刷新…`, "ok", 4000);
        setTimeout(() => location.reload(), 800);
      } catch (e) {
        toast(e.message, "err", 7000);
      }
    },

    /* ============================================================ glossary */
    async renderGlossary() {
      const data = await API.get("/api/glossary");
      this.custom = data.custom || [];
      const view = $("#view");
      view.innerHTML = `
      <div class="page-head">
        <div>
          <div class="eyebrow">GLOSSARY</div>
          <h1 style="margin-top:10px">术语表</h1>
          <p class="sub">自定义术语优先于内置官方译名。翻译时只会注入当前批次实际出现的词条，不浪费 token。</p>
        </div>
        <button class="btn btn-primary" id="btn-add-term">${icon("plus")} 添加词条</button>
      </div>

      <div class="glossary-grid">
        <div class="panel tick-card">
          <div class="panel-head"><h3>${icon("book")} 自定义术语</h3><span class="badge" id="term-count">${this.custom.length}</span></div>
          <div class="panel-body" style="padding:8px 12px">
            <table class="term-table">
              <thead><tr><th style="width:38%">英文</th><th style="width:34%">中文</th><th>备注</th><th style="width:34px"></th></tr></thead>
              <tbody id="term-body">
                ${this.custom.map((t) => this.termRow(t)).join("")}
              </tbody>
            </table>
            <div id="term-empty" class="empty" style="${this.custom.length ? "display:none" : ""}">
              ${icon("book")}<div><b>还没有自定义术语</b><div class="tiny" style="margin-top:4px">比如把模组里的 “Aether” 固定译为“天境”</div></div>
            </div>
          </div>
          <div style="padding:12px 16px;border-top:1px solid var(--line);display:flex;gap:8px;align-items:center">
            <button class="btn btn-primary btn-sm" id="btn-save-terms">${icon("save")} 保存术语表</button>
            <span class="tiny muted">保存后对之后开始的翻译生效</span>
          </div>
        </div>

        <div class="panel tick-card">
          <div class="panel-head"><h3>${icon("check")} 内置官方译名</h3><span class="badge green">${data.builtin.length}</span></div>
          <div class="panel-body">
            <div class="search" style="max-width:none;margin-bottom:10px">
              ${icon("code")}<input class="input" id="builtin-search" placeholder="搜索内置术语…">
            </div>
            <div class="builtin-terms" id="builtin-terms">
              ${data.builtin.map((t) => `<span class="term-pill" data-en="${esc(t.en.toLowerCase())}"><b>${esc(t.en)}</b><i>${esc(t.zh)}</i></span>`).join("")}
            </div>
          </div>
        </div>
      </div>`;

      this.bindGlossary();
    },

    termRow(t) {
      return `<tr>
        <td><input class="input" data-k="en" value="${esc(t.en || "")}" placeholder="English"></td>
        <td><input class="input" data-k="zh" value="${esc(t.zh || "")}" placeholder="中文"></td>
        <td><input class="input" data-k="note" value="${esc(t.note || "")}" placeholder="可选"></td>
        <td><button class="term-del" data-del-term title="删除">${icon("x")}</button></td>
      </tr>`;
    },

    bindGlossary() {
      const body = $("#term-body");
      const addRow = (t = {}) => {
        body.insertAdjacentHTML("beforeend", this.termRow(t));
        $("#term-empty").style.display = "none";
        this.updateCount();
      };
      $("#btn-add-term").addEventListener("click", () => {
        addRow({});
        this._termsDirty = true;
        const inputs = body.querySelectorAll('tr:last-child input');
        if (inputs[0]) inputs[0].focus();
      });
      body.addEventListener("input", () => { this._termsDirty = true; });
      body.addEventListener("click", (e) => {
        const del = e.target.closest("[data-del-term]");
        if (del) { del.closest("tr").remove(); this._termsDirty = true; this.updateCount(); }
      });
      $("#btn-save-terms").addEventListener("click", async () => {
        const items = [];
        body.querySelectorAll("tr").forEach((tr) => {
          const obj = {};
          tr.querySelectorAll("input[data-k]").forEach((i) => { obj[i.dataset.k] = i.value.trim(); });
          if (obj.en && obj.zh) items.push(obj);
        });
        try {
          const r = await API.post("/api/glossary", { items });
          this.custom = r.custom;
          this._termsDirty = false;
          toast(`已保存 ${r.custom.length} 条术语`, "ok");
        } catch (e) { toast(e.message, "err"); }
      });

      const search = $("#builtin-search");
      search.addEventListener("input", () => {
        const q = search.value.trim().toLowerCase();
        $$("#builtin-terms .term-pill").forEach((el) => {
          el.style.display = !q || el.dataset.en.includes(q) || el.textContent.toLowerCase().includes(q) ? "" : "none";
        });
      });
    },

    updateCount() {
      const n = $("#term-body").querySelectorAll("tr").length;
      const c = $("#term-count");
      if (c) c.textContent = n;
      const empty = $("#term-empty");
      if (empty) empty.style.display = n ? "none" : "";
    },
  };

  window.Settings = Settings;
})();
