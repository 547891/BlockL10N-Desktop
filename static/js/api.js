/* 通用 API / UI 工具 */
(function () {
  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

  async function request(method, url, body, opts = {}) {
    const init = { method, headers: {}, ...opts };
    if (body instanceof FormData) {
      init.body = body;
    } else if (body !== undefined) {
      init.headers["Content-Type"] = "application/json";
      init.body = JSON.stringify(body);
    }
    const resp = await fetch(url, init);
    if (!resp.ok) {
      let msg = `请求失败（${resp.status}）`;
      try {
        const data = await resp.json();
        msg = data.detail || data.message || msg;
      } catch (e) { /* ignore */ }
      throw new Error(msg);
    }
    const ct = resp.headers.get("content-type") || "";
    return ct.includes("application/json") ? resp.json() : resp.text();
  }

  function upload(url, formData, onProgress) {
    return new Promise((resolve, reject) => {
      const xhr = new XMLHttpRequest();
      xhr.open("POST", url);
      xhr.upload.onprogress = (e) => {
        if (e.lengthComputable && onProgress) onProgress(Math.round(e.loaded / e.total * 100));
      };
      xhr.onload = () => {
        let data = null;
        try { data = JSON.parse(xhr.responseText); } catch (e) { data = { detail: xhr.responseText }; }
        if (xhr.status >= 200 && xhr.status < 300) resolve(data);
        else reject(new Error(data.detail || `上传失败（${xhr.status}）`));
      };
      xhr.onerror = () => reject(new Error("网络错误，上传失败"));
      xhr.send(formData);
    });
  }

  /** 页面要切走 / 应用退到后台时的兜底写盘：keepalive 请求，不等响应。 */
  function flush(url, body, method = "PATCH") {
    const text = typeof body === "string" ? body : JSON.stringify(body);
    const init = {
      method,
      headers: { "Content-Type": "application/json" },
      body: text,
      keepalive: true,
    };
    try {
      // keepalive 超限时 fetch 会异步 reject，必须自己吞掉，否则控制台报未处理异常
      fetch(url, init).catch(() => {});
      return true;
    } catch (e) {
      // 部分内核下 keepalive 请求体超过 64KB 会直接抛错，退回普通请求
      try {
        fetch(url, { ...init, keepalive: false }).catch(() => {});
        return true;
      } catch (err) {
        return false;
      }
    }
  }

  const API = {
    get: (u) => request("GET", u),
    post: (u, b) => request("POST", u, b),
    put: (u, b) => request("PUT", u, b),
    patch: (u, b) => request("PATCH", u, b),
    del: (u) => request("DELETE", u),
    upload,
    flush,
    /**
     * 触发下载：安卓壳里有原生桥就直通（不依赖 WebView 的下载监听去猜文件名），
     * 桌面浏览器回落到地址跳转（响应带 Content-Disposition，浏览器自己会命名）。
     */
    saveFile(path, name) {
      const bridge = window.BlockL10N;
      if (bridge && typeof bridge.saveFile === "function") {
        try {
          bridge.saveFile(path, name || (path.split("/").pop() || "output.zip"));
          return;
        } catch (e) { /* 桥不可用，走降级 */ }
      }
      location.href = path;
    },
  };

  function escapeHtml(s) {
    return String(s == null ? "" : s)
      .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
  }

  function icon(name, cls = "") {
    return `<svg class="icon ${cls}"><use href="#i-${name}"></use></svg>`;
  }

  function fmtBytes(n) {
    n = Number(n || 0);
    if (n < 1024) return n + " B";
    if (n < 1024 * 1024) return (n / 1024).toFixed(1) + " KB";
    if (n < 1024 * 1024 * 1024) return (n / 1048576).toFixed(1) + " MB";
    return (n / 1073741824).toFixed(2) + " GB";
  }

  function fmtTime(ts) {
    if (!ts) return "—";
    const d = new Date(ts * 1000);
    const p = (x) => String(x).padStart(2, "0");
    return `${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`;
  }

  function relTime(ts) {
    if (!ts) return "—";
    const diff = Date.now() / 1000 - ts;
    if (diff < 60) return "刚刚";
    if (diff < 3600) return `${Math.floor(diff / 60)} 分钟前`;
    if (diff < 86400) return `${Math.floor(diff / 3600)} 小时前`;
    return fmtTime(ts);
  }

  const STATUS = {
    ready: ["待翻译", "muted"],
    scanning: ["扫描中", "gold"],
    translating: ["翻译中", "gold"],
    translated: ["已翻译", "green"],
    packing: ["打包中", "gold"],
    done: ["已完成", "green"],
    error: ["出错", "red"],
    cancelled: ["已停止", "muted"],
    generating: ["生成中", "gold"],
  };

  function statusChip(status) {
    const [label, cls] = STATUS[status] || [status, "muted"];
    const pulse = ["translating", "generating", "packing"].includes(status) ? '<i class="dot warn"></i>' : "";
    return `<span class="badge ${cls}">${pulse}${label}</span>`;
  }

  function toast(msg, type = "info", ms = 3800) {
    const root = $("#toasts");
    const el = document.createElement("div");
    el.className = `toast ${type}`;
    el.innerHTML = `${icon(type === "ok" ? "check" : type === "err" ? "alert" : "help")}<div>${escapeHtml(msg)}</div>`;
    root.appendChild(el);
    setTimeout(() => {
      el.style.transition = "opacity .2s, transform .2s";
      el.style.opacity = "0";
      el.style.transform = "translateX(10px)";
      setTimeout(() => el.remove(), 220);
    }, ms);
  }

  function closeModal() {
    const root = $("#modal-root");
    root.classList.remove("on");
    root.innerHTML = "";
  }

  function dialog({ title, body, footer }) {
    const root = $("#modal-root");
    root.innerHTML = `
      <div class="modal" role="dialog" aria-modal="true">
        <div class="modal-head"><h3>${escapeHtml(title)}</h3>
          <button class="modal-close" data-close>${icon("x")}</button></div>
        <div class="modal-body">${body}</div>
        ${footer ? `<div class="modal-foot">${footer}</div>` : ""}
      </div>`;
    root.classList.add("on");
    root.querySelectorAll("[data-close]").forEach((b) => b.addEventListener("click", closeModal));
    root.addEventListener("mousedown", (e) => { if (e.target === root) closeModal(); }, { once: true });
    return root;
  }

  function confirmBox(title, text, okText = "确认", danger = false) {
    return new Promise((resolve) => {
      const root = dialog({
        title,
        body: `<p style="margin:0;line-height:1.75;white-space:pre-line">${escapeHtml(text)}</p>`,
        footer: `<button class="btn btn-ghost" data-no>取消</button>
                 <button class="btn ${danger ? "btn-danger" : "btn-primary"}" data-yes>${escapeHtml(okText)}</button>`,
      });
      root.querySelector("[data-no]").onclick = () => { closeModal(); resolve(false); };
      root.querySelector("[data-yes]").onclick = () => { closeModal(); resolve(true); };
      root.querySelector("[data-close]").onclick = () => resolve(false);
    });
  }

  function promptBox(title, label, value = "", placeholder = "") {
    return new Promise((resolve) => {
      const root = dialog({
        title,
        body: `<div class="field"><label>${escapeHtml(label)}</label>
               <input class="input" id="dlg-input" value="${escapeHtml(value)}" placeholder="${escapeHtml(placeholder)}" autocomplete="off"></div>`,
        footer: `<button class="btn btn-ghost" data-no>取消</button>
                 <button class="btn btn-primary" data-yes>确定</button>`,
      });
      const input = root.querySelector("#dlg-input");
      setTimeout(() => input.focus(), 30);
      const done = (val) => { closeModal(); resolve(val); };
      root.querySelector("[data-no]").onclick = () => done(null);
      root.querySelector("[data-close]").onclick = () => done(null);
      root.querySelector("[data-yes]").onclick = () => done(input.value.trim());
      input.addEventListener("keydown", (e) => { if (e.key === "Enter") done(input.value.trim()); });
    });
  }

  function debounce(fn, wait = 300) {
    let t;
    return (...args) => { clearTimeout(t); t = setTimeout(() => fn(...args), wait); };
  }

  function pickFile(accept = "") {
    return new Promise((resolve) => {
      const input = $("#file-picker");
      input.value = "";
      input.accept = accept;
      input.onchange = () => resolve(input.files[0] || null);
      input.click();
    });
  }

  function emptyState(iconName, title, sub = "") {
    return `<div class="empty">${icon(iconName)}<div><b>${escapeHtml(title)}</b>${sub ? `<div class="tiny" style="margin-top:4px">${escapeHtml(sub)}</div>` : ""}</div></div>`;
  }

  /** 把一次请求的诊断信息渲染成可复制的块 */
  function diagHtml(detail) {
    if (!detail || typeof detail !== "object") return "";
    const lines = [];
    if (detail.url) lines.push("POST " + detail.url);
    if (detail.status != null) {
      let head = "HTTP " + detail.status;
      if (detail.content_type) head += " · " + detail.content_type;
      if (detail.bytes != null) head += " · " + detail.bytes + " 字节";
      lines.push(head);
    }
    if (detail.encoding) lines.push("Content-Encoding: " + detail.encoding);
    if (detail.key) lines.push("Key: " + detail.key);
    if (detail.body_head) lines.push("响应开头：" + detail.body_head);
    if (!lines.length) return "";
    return `<div class="diag"><div class="diag-head"><span>请求诊断</span><button type="button" class="diag-copy">复制</button></div><pre>${escapeHtml(lines.join("\n"))}</pre></div>`;
  }

  async function copyText(text) {
    try {
      if (navigator.clipboard && window.isSecureContext) {
        await navigator.clipboard.writeText(text);
        return true;
      }
    } catch (e) { /* 走降级 */ }
    const ta = document.createElement("textarea");
    ta.value = text;
    ta.setAttribute("readonly", "");
    ta.style.cssText = "position:fixed;left:-9999px;top:0;opacity:0";
    document.body.appendChild(ta);
    ta.select();
    let ok = false;
    try { ok = document.execCommand("copy"); } catch (e) { ok = false; }
    ta.remove();
    return ok;
  }

  document.addEventListener("click", (e) => {
    const btn = e.target.closest(".diag-copy");
    if (!btn) return;
    const pre = btn.closest(".diag")?.querySelector("pre");
    if (!pre) return;
    copyText(pre.textContent).then((ok) => {
      btn.textContent = ok ? "已复制" : "复制失败";
      setTimeout(() => { btn.textContent = "复制"; }, 1600);
    });
  });

  window.Q = { $, $$ };
  window.API = API;
  window.UI = {
    escapeHtml, icon, toast, dialog, closeModal, confirmBox, promptBox,
    fmtBytes, fmtTime, relTime, statusChip, debounce, pickFile, emptyState,
    diagHtml, copyText,
  };
})();
