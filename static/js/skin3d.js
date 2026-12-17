/* 皮肤 3D 预览：纯 CSS 3D，把 64×64 皮肤切成 6 个部位 × 6 面，双层贴图叠加。
   不依赖任何 3D 库，离线可用；拖动旋转、滚轮缩放、闲置自动转。 */
(function () {
  "use strict";

  // 模型尺寸：1 单位 = 1 个皮肤像素；y 以人物中心为 0，向上为负
  const PARTS = [
    { k: "head", w: 8, h: 8, d: 8, x: 0, y: -12, base: [0, 0], over: [32, 0] },
    { k: "body", w: 8, h: 12, d: 4, x: 0, y: -2, base: [16, 16], over: [16, 32] },
    { k: "rightArm", w: 4, h: 12, d: 4, x: -6, y: -2, base: [40, 16], over: [40, 32] },
    { k: "leftArm", w: 4, h: 12, d: 4, x: 6, y: -2, base: [32, 48], over: [48, 48] },
    { k: "rightLeg", w: 4, h: 12, d: 4, x: -2, y: 10, base: [0, 16], over: [0, 32] },
    { k: "leftLeg", w: 4, h: 12, d: 4, x: 2, y: 10, base: [16, 48], over: [0, 48] },
  ];

  // 每个部位 6 个面的 UV 偏移（相对部位原点）与朝向
  const FACES = [
    { f: "front", dx: (p) => p.d, dy: (p) => p.d, w: (p) => p.w, h: (p) => p.h, t: (p) => `translateZ(calc(var(--u) * ${p.d / 2}))` },
    { f: "back", dx: (p) => p.d * 2 + p.w, dy: (p) => p.d, w: (p) => p.w, h: (p) => p.h, t: (p) => `rotateY(180deg) translateZ(calc(var(--u) * ${p.d / 2}))` },
    // 角色面朝 +Z：它的右侧在 -X（rightArm x=-6），所以 right 面贴 -X、left 面贴 +X
    { f: "right", dx: () => 0, dy: (p) => p.d, w: (p) => p.d, h: (p) => p.h, t: (p) => `rotateY(-90deg) translateZ(calc(var(--u) * ${p.w / 2}))` },
    { f: "left", dx: (p) => p.d + p.w, dy: (p) => p.d, w: (p) => p.d, h: (p) => p.h, t: (p) => `rotateY(90deg) translateZ(calc(var(--u) * ${p.w / 2}))` },
    { f: "top", dx: (p) => p.d, dy: () => 0, w: (p) => p.w, h: (p) => p.d, t: (p) => `rotateX(90deg) translateZ(calc(var(--u) * ${p.h / 2}))` },
    { f: "bottom", dx: (p) => p.d + p.w, dy: () => 0, w: (p) => p.w, h: (p) => p.d, t: (p) => `rotateX(-90deg) translateZ(calc(var(--u) * ${p.h / 2}))` },
  ];

  function makeLayer(url, p, origin, over) {
    const layer = document.createElement("div");
    layer.className = "sk3d-layer" + (over ? " over" : "");
    for (const face of FACES) {
      const el = document.createElement("i");
      el.className = "sk3d-face f-" + face.f;
      const w = face.w(p);
      const h = face.h(p);
      const u = origin[0] + face.dx(p);
      const v = origin[1] + face.dy(p);
      el.style.width = `calc(var(--u) * ${w})`;
      el.style.height = `calc(var(--u) * ${h})`;
      el.style.marginLeft = `calc(var(--u) * ${-w / 2})`;
      el.style.marginTop = `calc(var(--u) * ${-h / 2})`;
      el.style.backgroundImage = `url("${url}")`;
      el.style.backgroundSize = "calc(var(--u) * 64) calc(var(--u) * 64)";
      el.style.backgroundPosition = `calc(var(--u) * ${-u}) calc(var(--u) * ${-v})`;
      el.style.transform = face.t(p);
      layer.appendChild(el);
    }
    return layer;
  }

  function build(root, url, opts) {
    const interactive = opts.interactive !== false;
    root.classList.add("sk3d");
    if (opts.interactive === false) root.classList.add("static");
    root.style.setProperty("--u", (opts.u || 4) + "px");
    root.innerHTML = "";

    const shadow = document.createElement("div");
    shadow.className = "sk3d-shadow";
    const rotor = document.createElement("div");
    rotor.className = "sk3d-rotor";

    const faces = [];
    for (const p of PARTS) {
      const part = document.createElement("div");
      part.className = "sk3d-part";
      part.style.transform = `translate3d(calc(var(--u) * ${p.x}), calc(var(--u) * ${p.y}), 0)`;
      part.appendChild(makeLayer(url, p, p.base, false));
      part.appendChild(makeLayer(url, p, p.over, true));
      rotor.appendChild(part);
      faces.push(part);
    }
    root.append(shadow, rotor);

    const state = {
      rotor, faces, url,
      rx: -6, ry: 24, zoom: 1,
      spin: opts.spin !== false,
      idle: 0,
      bound: false,
      drag: null,
    };
    root._sk3d = state;
    apply(root);
    if (interactive) bind(root);
    resize(root);
    if (typeof ResizeObserver !== "undefined") {
      if (root._sk3dObserver) root._sk3dObserver.disconnect();
      root._sk3dObserver = new ResizeObserver(() => resize(root));
      root._sk3dObserver.observe(root);
    }
    return state;
  }

  function apply(root) {
    const s = root._sk3d;
    if (!s) return;
    s.rotor.style.transform =
      `scale(${s.zoom}) rotateX(${s.rx}deg) rotateY(${s.ry}deg)`;
  }

  function resize(root) {
    const s = root._sk3d;
    if (!s || root.dataset.fixedU === "1") return;
    const h = root.clientHeight || 220;
    const u = Math.max(1.6, Math.min(9, h / 40));
    root.style.setProperty("--u", u.toFixed(2) + "px");
  }

  function bind(root) {
    const s = root._sk3d;
    if (!s || s.bound) return;
    s.bound = true;

    root.addEventListener("pointerdown", (e) => {
      s.drag = { x: e.clientX, y: e.clientY, rx: s.rx, ry: s.ry };
      s.spin = false;
      s.idle = 0;
      root.classList.add("grabbing");
      try { root.setPointerCapture(e.pointerId); } catch (_) { /* ignore */ }
    });
    root.addEventListener("pointermove", (e) => {
      if (!s.drag) return;
      const dx = e.clientX - s.drag.x;
      const dy = e.clientY - s.drag.y;
      s.ry = s.drag.ry + dx * 0.55;
      s.rx = Math.max(-70, Math.min(55, s.drag.rx - dy * 0.4));
      apply(root);
    });
    const stop = () => {
      s.drag = null;
      root.classList.remove("grabbing");
    };
    root.addEventListener("pointerup", stop);
    root.addEventListener("pointercancel", stop);
    root.addEventListener("pointerleave", stop);
    root.addEventListener("wheel", (e) => {
      if (!e.deltaY) return;
      e.preventDefault();
      s.zoom = Math.max(0.55, Math.min(1.9, s.zoom * (e.deltaY > 0 ? 0.92 : 1.08)));
      apply(root);
    }, { passive: false });
    root.addEventListener("dblclick", () => {
      s.rx = -6; s.ry = 24; s.zoom = 1; s.spin = true;
      apply(root);
    });

    let last = performance.now();
    const tick = (now) => {
      const dt = Math.min(64, now - last);
      last = now;
      if (!document.hidden && s.spin && !s.drag) {
        s.ry += dt * 0.016;
        apply(root);
      }
      if (root.isConnected) requestAnimationFrame(tick);
    };
    requestAnimationFrame(tick);
  }

  function mountAll(scope) {
    const list = (scope || document).querySelectorAll(".sk3d[data-skin3d]");
    list.forEach((el) => {
      const url = el.dataset.skin3d;
      if (!url) return;
      const small = el.dataset.size === "sm";
      el.dataset.fixedU = "0";
      if (!el._sk3d) {
        build(el, url, { u: small ? 2.6 : 4, spin: el.dataset.spin !== "0", interactive: el.dataset.live !== "0" });
      } else if (el._sk3d.url !== url) {
        update(el, url);
      }
    });
  }

  function update(root, url) {
    const s = root._sk3d;
    if (!s) return;
    s.url = url;
    root.querySelectorAll(".sk3d-face").forEach((f) => {
      f.style.backgroundImage = `url("${url}")`;
    });
  }

  function html(url, cls, opts) {
    const o = opts || {};
    return `<div class="sk3d ${cls || ""}" data-skin3d="${url}" data-size="${o.size || ""}"
      data-spin="${o.spin === false ? "0" : "1"}" data-live="${o.live === false ? "0" : "1"}"></div>`;
  }

  window.Skin3D = { mountAll, update, html, build };
})();
