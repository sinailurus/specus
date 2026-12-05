/* Specus 前端：登录会话、视图切换、隧道/凭据/路由/日志/设置五页。
   API 错误 detail 为后端可直接展示的中文，统一走 toast/行内提示。 */

function $(sel) { return document.querySelector(sel); }
function $all(sel) { return [...document.querySelectorAll(sel)]; }

function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, c => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
  }[c]));
}

async function api(path, opts = {}) {
  const resp = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    credentials: "same-origin",
    ...opts,
  });
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok) {
    // 会话失效（改密/过期）统一回登录页；登录接口自身的 401 除外
    if (resp.status === 401 && path !== "/api/login") {
      $("#view-app").hidden = true;
      $("#view-login").hidden = false;
      $("#login-password").value = "";
    }
    const detail = data.detail;
    if (typeof detail === "string") throw new Error(detail);
    throw new Error("请求失败（HTTP " + resp.status + "）");
  }
  return data;
}

const state = { tunnels: [], currentTunnel: "", logOffset: 0, logTimer: null, logLive: true };

/* ---- 数据备份 ---- */
function refreshRollback() {
  api("/api/import-status").then(d => {
    $("#bk-rollback").hidden = !d.has_rollback;
  }).catch(() => {});
}

function initBackup() {
  // 导出走二次确认弹窗（仿 SubDeck）：避免误触直接下载
  $("#bk-export").addEventListener("click", () => {
    const sensitive = $("#bk-sensitive").checked;
    openConfirm("导出备份",
      sensitive
        ? "将下载包含凭据密文的备份包（仅本机密钥可解）。确定导出？"
        : "将下载不含凭据的备份包。确定导出？",
      async () => {
        window.open(`/api/export?sensitive=${sensitive ? 1 : 0}`);
      });
  });
  $("#bk-import").addEventListener("change", async e => {
    const file = e.target.files[0];
    e.target.value = "";
    if (!file) return;
    // 导入前二次确认（仿 SubDeck）：导入是覆盖式操作
    openConfirm("导入备份",
      `将用「${file.name}」覆盖当前数据（自动生成回滚存档）。确定导入？`,
      async () => { await doImport(file); });
  });

  async function doImport(file) {
    const msg = $("#bk-msg");
    msg.hidden = false;
    msg.textContent = "导入中…";
    try {
      const form = new FormData();
      form.append("file", file);
      const resp = await fetch("/api/import", {
        method: "POST", credentials: "same-origin", body: form });
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) throw new Error(typeof data.detail === "string" ? data.detail : "导入失败");
      msg.textContent = `导入完成：路由 ${data.routes} 条、设置 ${data.settings} 项；`
        + `凭据恢复 ${data.credentials_restored} 条`
        + (data.credentials_dropped ? `、${data.credentials_dropped} 条因本机密钥不匹配已置为待重新授权` : "")
        + `。连接器已停止，需要时请重新启动。`;
      refreshRollback();
    } catch (err) {
      msg.textContent = err.message;
    }
  }
  $("#bk-rollback").addEventListener("click", async () => {
    const msg = $("#bk-msg");
    try {
      const d = await api("/api/import/rollback", { method: "POST" });
      msg.textContent = "已回滚到导入前的状态。";
      refreshRollback();
    } catch (err) {
      msg.textContent = err.message;
    }
  });
}

/* ---- 登录 ---- */
async function doLogin() {
  const errEl = $("#login-error");
  errEl.hidden = true;
  $("#login-btn").disabled = true;
  try {
    await api("/api/login", { method: "POST", body: JSON.stringify({
      password: $("#login-password").value,
    })});
    enterApp();
  } catch (e) {
    errEl.textContent = e.message;
    errEl.hidden = false;
  } finally {
    $("#login-btn").disabled = false;
  }
}

async function enterApp() {
  $("#view-login").hidden = true;
  $("#view-app").hidden = false;
  const me = await api("/api/me");
  $("#app-version").textContent = "v" + me.version;
  $("#about-version").textContent = "v" + me.version;
  loadTunnels();
  renderCredentials();
  loadSettings();
  loadAppearanceUI();
  initAppearanceUI();
  initLoginAppearanceUI();
  initSettingsNav();
  focusSettingsAnchor();  // 带锚点进站（cookie 自动恢复路径）
}

/* 带锚点进站：URL 带 #sett-xxx 时切到设置视图并滚到对应组。
   覆盖三个入口：文档页「返回 Specus」按钮（replace 回 /#sett-about）、
   顶部设置锚链接（此前在非设置视图下点击只改 hash 滚不动的暗病一并修复）、
   直接带锚点 URL 访问。hashchange 持续接管；未登录时不动（登录后 enterApp 会补调）。 */
function focusSettingsAnchor() {
  if (!/^#sett-[a-z-]+$/.test(location.hash)) return;
  if ($("#view-app").hidden) return;
  switchView("settings");
  const el = document.querySelector(location.hash);
  if (el) requestAnimationFrame(() => el.scrollIntoView({ behavior: "smooth" }));
}
window.addEventListener("hashchange", focusSettingsAnchor);

/* ---- 弹窗 ---- */
async function _busyConfirm(maskId, okId, onOk) {
  /* 弹窗操作统一反馈：CF 握手需数秒，期间禁用按钮并显示「处理中…」，
     否则用户不知道是否按下了按钮（真机反馈）。 */
  const ok = $(okId), mask = $(maskId);
  const cancels = mask.querySelectorAll("[data-close]");
  ok.disabled = true;
  ok.dataset.origText = ok.textContent;
  ok.textContent = "处理中…";
  cancels.forEach(b => b.disabled = true);
  try {
    await onOk();
    mask.hidden = true;
  } catch (e) {
    appAlert(e.message);
  }
  ok.disabled = false;
  ok.textContent = ok.dataset.origText;
  cancels.forEach(b => b.disabled = false);
}

function openModal(title, bodyHTML, onOk) {
  $("#modal-title").textContent = title;
  $("#modal-body").innerHTML = bodyHTML;
  $("#modal-mask").hidden = false;
  $("#modal-ok").onclick = () => _busyConfirm("#modal-mask", "#modal-ok", onOk);
}
function openConfirm(title, text, onOk) {
  $("#confirm-title").textContent = title;
  $("#confirm-text").textContent = text;
  $("#confirm-mask").hidden = false;
  $("#confirm-mask").classList.add("modal-confirm-mask");
  $("#confirm-ok").onclick = () => _busyConfirm("#confirm-mask", "#confirm-ok", onOk);
}

/* 主题化提示弹窗：替代原生 alert（原生弹窗无法主题化，风格突兀） */
function appAlert(msg) {
  $("#confirm-title").textContent = "提示";
  $("#confirm-text").textContent = msg;
  $("#confirm-mask").hidden = false;
  $("#confirm-mask").classList.add("modal-confirm-mask");
  $("#confirm-ok").onclick = () => { $("#confirm-mask").hidden = true; };
}

/* 自建下拉组件：替代原生 select（弹层由系统渲染、不可主题化、无下拉提示）。
   options: [{val, label}]；返回 {get, set}；value 变更即时回调 onChange。 */
function buildSelect(container, opts) {
  const value0 = opts.value != null ? opts.value
                 : (opts.options[0] && opts.options[0].val);
  const api = { value: value0 };
  const label = v => {
    const o = opts.options.find(x => x.val === v);
    return o ? o.label : (v || "");
  };
  container.classList.add("select-wrap");
  container.innerHTML = `
    <button type="button" class="select-btn" aria-haspopup="listbox">${esc(label(api.value))}</button>
    <div class="select-pop suggest" role="listbox" hidden>${opts.options.map(o =>
      `<div class="suggest-item" data-val="${esc(o.val)}">${esc(o.label)}</div>`).join("")}</div>`;
  const btn = container.querySelector(".select-btn");
  const pop = container.querySelector(".select-pop");
  const set = v => {
    api.value = v;
    btn.textContent = label(v);
    if (opts.onChange) opts.onChange(v);
  };
  btn.addEventListener("click", () => { pop.hidden = !pop.hidden; });
  pop.querySelectorAll(".suggest-item").forEach(it => it.addEventListener("click", () => {
    set(it.dataset.val);
    pop.hidden = true;
  }));
  api.set = set;
  api.get = () => api.value;
  return api;
}
document.addEventListener("DOMContentLoaded", () => {
  $all("[data-close]").forEach(b => b.addEventListener("click", () => {
    $("#modal-mask").hidden = true;
    $("#confirm-mask").hidden = true;
  }));
});

/* ---- 凭据页 ---- */
async function renderCredentials() {
  const body = $("#cred-body");
  try {
    const c = await api("/api/credentials");
    if (!c.configured) {
      body.innerHTML = credFormHTML();
      $("#cred-save").onclick = saveCredentials;
      return;
    }
    const err = c.error ? `<p class="hint" style="color:var(--danger)">${esc(c.error)}</p>` : "";
    body.innerHTML = `
      <p class="hint">已配置凭据</p>
      ${c.account_id ? `<p class="hint">Account ID：<code>${esc(c.account_id)}</code></p>` : ""}
      ${c.token_tail ? `<p class="hint">Token 尾号：<code>…${esc(c.token_tail)}</code></p>` : ""}
      ${err}
      <p class="hint">API Token 保存在本地并已加密；导出备份不包含凭据。</p>
      <p class="hint">需要回顾创建步骤？<button type="button" class="doc-link" id="link-cred-guide-2">看图文教程</button></p>
      <div class="modal-actions" style="justify-content:flex-start">
        <button id="cred-replace" class="btn small">更换凭据</button>
        <button id="cred-remove" class="btn small danger-btn">删除凭据</button>
      </div>`;
    $("#cred-replace").onclick = () => {
      body.innerHTML = credFormHTML();
      $("#cred-save").onclick = saveCredentials;
    };
    $("#cred-remove").onclick = () => openConfirm("删除凭据", "删除后隧道列表与路由将不可用，连接器无法启动。确定删除？", async () => {
      await api("/api/credentials", { method: "DELETE" });
      renderCredentials();
    });
  } catch (e) {
    body.innerHTML = `<p class="hint">${esc(e.message)}</p>`;
  }
}

function credFormHTML() {
  return `
    <p class="hint">在 Cloudflare 控制台「我的个人资料 → API 令牌」创建令牌，
    权限需要：Account · Cloudflare Tunnel · 编辑，Zone · DNS · 编辑。
    不清楚怎么获取？<button type="button" class="doc-link" id="link-cred-guide">看图文教程</button></p>
    <div class="form-row">
      <label for="cred-account">Account ID（域概览页右栏可复制）</label>
      <input id="cred-account" type="text" placeholder="32 位十六进制">
    </div>
    <div class="form-row">
      <label for="cred-token">API Token</label>
      <input id="cred-token" type="password" placeholder="仅创建时可见，请粘贴完整 Token">
    </div>
    <button id="cred-save" class="btn primary small">保存并验证</button>
    <p id="cred-msg" class="hint" hidden style="color:var(--danger)"></p>
    <p class="hint">保存时会先向 Cloudflare 验证 Token 有效性（最长约 20 秒），再加密存入本地。</p>`;
}

/* ---- 凭据教程帮助页（仿 SubDeck：按需拉取一次） ---- */
let credGuideLoaded = false;
async function loadCredGuide() {
  const box = $("#cred-help-content");
  if (credGuideLoaded) return;
  box.textContent = "教程加载中…";
  try {
    const res = await fetch("/help/credentials", { cache: "no-cache" });
    if (!res.ok) throw new Error("HTTP " + res.status);
    box.innerHTML = await res.text();
    credGuideLoaded = true;
  } catch (e) {
    box.innerHTML = `<p class="hint">教程加载失败：${esc(e.message)}</p>`;
  }
}

async function saveCredentials() {
  const btn = $("#cred-save");
  const msg = $("#cred-msg");
  msg.hidden = true;
  btn.disabled = true;
  btn.textContent = "验证中…";
  try {
    await api("/api/credentials", { method: "POST", body: JSON.stringify({
      account_id: $("#cred-account").value.trim(),
      token: $("#cred-token").value.trim(),
    })});
    renderCredentials();
    loadTunnels();
  } catch (e) {
    msg.textContent = e.message;
    msg.hidden = false;
  } finally {
    btn.disabled = false;
    btn.textContent = "保存并验证";
  }
}

/* ---- 隧道页 ---- */
async function loadTunnels() {
  // 凭据未配置时不发 CF 请求，直接给引导文案（避免无谓的 400）
  try {
    const cred = await api("/api/credentials");
    if (!cred.configured) {
      $("#tunnel-list").innerHTML =
        `<div class="card"><span class="meta">还没有配置 Cloudflare 凭据。先到「凭据」页填入 Account ID 与 API Token。</span></div>`;
      return;
    }
    const data = await api("/api/tunnels");
    state.tunnels = data.items;
    renderTunnels(data.connector);
  } catch (e) {
    $("#tunnel-list").innerHTML = `<div class="card"><span class="meta">${esc(e.message)}</span></div>`;
  }
}

function renderTunnels(connector) {
  const list = $("#tunnel-list");
  if (!state.tunnels.length) {
    list.innerHTML = `<div class="card"><span class="meta">还没有隧道。先在「凭据」页配置 API Token，再点「新建隧道」。</span></div>`;
    return;
  }
  list.innerHTML = state.tunnels.map(t => {
    const running = connector.running && connector.tunnel_id === t.id;
    const statusBadge = running
      ? `<span class="badge ok">运行中</span>`
      : `<span class="badge off">已停止</span>`;
    const cfBadge = t.status === "healthy"
      ? `<span class="badge ok">CF 健康</span>`
      : `<span class="badge">CF ${esc(t.status || "unknown")}</span>`;
    const mainBtn = running
      ? `<button class="btn small" data-stop="${esc(t.id)}">停止</button>`
      : `<button class="btn small primary" data-start="${esc(t.id)}">启动</button>`;
    return `
      <div class="card">
        <div class="grow">
          <div class="name">${esc(t.name)} ${statusBadge} ${cfBadge}</div>
          <div class="meta">${t.routes} 条路由 · 创建于 ${esc((t.created_at || "").slice(0, 10))}</div>
        </div>
        <div class="ops">
          ${mainBtn}
          <button class="btn small" data-routes="${esc(t.id)}">管理路由</button>
          <button class="btn small danger-btn" data-del="${esc(t.id)}" data-name="${esc(t.name)}">删除</button>
        </div>
      </div>`;
  }).join("");
  $all("[data-start]").forEach(b => b.onclick = async () => {
    b.disabled = true;
    try { await api(`/api/tunnels/${b.dataset.start}/start`, { method: "POST" }); }
    catch (e) { appAlert(e.message); }
    loadTunnels();
  });
  $all("[data-stop]").forEach(b => b.onclick = async () => {
    b.disabled = true;
    b.textContent = "停止中…";
    try { await api(`/api/tunnels/${b.dataset.stop}/stop`, { method: "POST" }); }
    catch (e) { appAlert(e.message); }
    loadTunnels();
  });
  $all("[data-routes]").forEach(b => b.onclick = () => switchView("routes", b.dataset.routes));
  $all("[data-del]").forEach(b => b.onclick = () => openConfirm(
    "删除隧道", `删除「${b.dataset.name}」会同时删除本地路由记录，Cloudflare 侧隧道不可恢复。确定删除？`,
    async () => {
      await api(`/api/tunnels/${b.dataset.del}`, { method: "DELETE" });
      loadTunnels();
    }));
}

function openTunnelModal() {
  openModal("新建隧道", `
    <div class="form-row">
      <label for="nt-name">隧道名称（如 home / office）</label>
      <input id="nt-name" type="text" maxlength="40" placeholder="1-40 字符">
    </div>`, async () => {
    const name = $("#nt-name").value.trim();
    await api("/api/tunnels", { method: "POST", body: JSON.stringify({ name }) });
    loadTunnels();
  });
}

/* ---- 路由页 ---- */
async function loadRoutes() {
  const selBox = $("#route-tunnel-select");
  try {
    if (!state.tunnels.length) await api("/api/tunnels").then(d => state.tunnels = d.items);
  } catch (e) { /* 凭据未配置时隧道列表为空，下拉也留空 */ }
  const keep = state.currentTunnel;
  if (!state.currentTunnel && state.tunnels.length) state.currentTunnel = state.tunnels[0].id;
  if (!state.tunnels.length) {
    selBox.innerHTML = "";
    $("#route-list").innerHTML = `<div class="card"><span class="meta">没有可选隧道，请先在「隧道」页创建。</span></div>`;
    return;
  }
  // 自建下拉（buildSelect 组件）：随隧道列表变化整体重建，选中态跟 currentTunnel 走
  buildSelect(selBox, {
    options: state.tunnels.map(t => ({ val: t.id, label: t.name })),
    value: keep || (state.tunnels[0] && state.tunnels[0].id),
    onChange: v => { state.currentTunnel = v; loadRoutes(); },
  });
  const tid = state.currentTunnel;
  if (!tid) return;
  const data = await api(`/api/routes/${tid}`).catch(() => ({ items: [] }));
  const list = $("#route-list");
  list.innerHTML = data.items.length ? data.items.map(r => {
    const https = /^https:\/\//i.test(r.service);
    const addr = r.service.replace(/^https?:\/\//i, "");
    return `
    <div class="card route-card${r.paused ? " paused" : ""}">
      <div class="grow">
        <div class="name">${esc(r.hostname)}</div>
        ${r.note ? `<div class="route-note">${esc(r.note)}</div>` : ""}
        <div class="route-svc"><span class="svc-lead"><span class="svc-arrow">→</span>
          <span class="svc-chip mono"><span class="proto ${https ? "https" : "http"}">${https ? "HTTPS" : "HTTP"}</span>${esc(addr)}</span></span>
          ${r.no_tls_verify ? `<span class="route-tag">忽略上游自签证书校验</span>` : ""}
          <span class="route-date">添加于 ${(r.created_at || "").slice(0, 10)}</span>
        </div>
      </div>
      <div class="ops ops-col">
        <div class="toggle-row">
          <span class="state-word${r.paused ? "" : " on"}">${r.paused ? "已暂停" : "已启用"}</span>
          <button class="switch-btn${r.paused ? "" : " on"}" data-rpause="${r.id}" aria-pressed="${r.paused ? "false" : "true"}" title="暂停后 DNS 与配置保留，可随时恢复" aria-label="${r.paused ? "恢复路由" : "暂停路由"}"></button>
        </div>
        <div class="ops-btns">
          <button class="btn small" data-redit="${r.id}">编辑</button>
          <button class="btn small danger-btn" data-rdel="${r.id}">删除</button>
        </div>
      </div>
    </div>`;
  }).join("")
    : `<div class="card"><span class="meta">该隧道还没有路由。添加公网域名后会自动写入对应的 CNAME 记录。</span></div>`;
  $all("[data-rpause]").forEach(b => b.onclick = async () => {
    const paused = b.getAttribute("aria-pressed") === "true";
    await api(`/api/routes/${b.dataset.rpause}/pause`,
              { method: "POST", body: JSON.stringify({ paused }) });
    loadRoutes();
  });
  $all("[data-redit]").forEach(b => b.onclick = () => {
    const r = data.items.find(x => String(x.id) === b.dataset.redit);
    if (r) openRouteModal(r);
  });
  $all("[data-rdel]").forEach(b => b.onclick = () => openConfirm(
    "删除路由", "确定删除该路由？将同时删除 Cloudflare 上的 CNAME 解析记录；连接器运行中会自动热重启（约几秒）。",
    async () => {
      const d = await api(`/api/routes/${b.dataset.rdel}?dns=1`, { method: "DELETE" });
      if (d && d.dns_error) appAlert("路由已删除，但 DNS 记录删除失败：" + d.dns_error);
      loadRoutes();
    }));
}

async function openRouteModal(edit) {
  // 隧道列表未就绪时先补拉一次，避免网速慢时刚进路由页就点「添加路由」被误判「请先选择隧道」
  if (!state.tunnels.length) {
    try { const d = await api("/api/tunnels"); state.tunnels = d.items; } catch (e) { /* 保持为空 */ }
  }
  if (!state.currentTunnel && state.tunnels.length) state.currentTunnel = state.tunnels[0].id;
  if (!state.currentTunnel) { appAlert("请先选择隧道"); return; }
  const isEdit = !!edit;
  openModal(isEdit ? "编辑路由" : "添加路由", `
    <div class="form-row suggest-wrap">
      <label for="rt-host">公网域名（如 nas.example.com）</label>
      <input id="rt-host" type="text" autocomplete="off" placeholder="子域名必须属于账号内已有 Zone">
      <div class="suggest" id="rt-suggest" role="listbox"></div>
    </div>
    <div class="form-row">
      <label>内网服务协议</label>
      <div id="rt-type"></div>
    </div>
    <div class="form-row">
      <label for="rt-service">内网服务地址（如 127.0.0.1:8300）</label>
      <input id="rt-service" type="text" placeholder="127.0.0.1:8080">
    </div>
    <div class="form-row">
      <label for="rt-note">备注（可选，仅本机记录用，≤60 字）</label>
      <input id="rt-note" type="text" maxlength="60" placeholder="如：群晖 DSM / 相册服务">
    </div>
    <div class="form-row check-row" id="rt-notls-row">
      <input id="rt-notls" type="checkbox">
      <label for="rt-notls">忽略上游自签证书校验</label>
    </div>
    <p class="hint" id="rt-notls-hint"></p>
    <div class="doc-toggle" id="rt-doc-toggle" role="button" tabindex="0" aria-expanded="false">
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><path d="M6 9l6 6 6-6"/></svg>
      <span>详细信息（协议与证书说明 · DNS 写入状态）</span>
    </div>
    <div class="doc-body" id="rt-doc-body">
      <div class="doc-card"><b>证书与加密</b>：访客到 Cloudflare 的一段始终是 HTTPS（自动配证书），此处协议仅指 NAS 内部最后一跳。证书校验失败时可用上方开关忽略（仅自用场景建议保持校验）。</div>
      <div class="doc-card"><b>DNS 自动写入</b>：保存时自动匹配 DNS Zone 并写入 CNAME 记录${isEdit ? "；改动公网域名会同步更新解析记录" : ""}。连接器运行中会自动热重启使变更生效（约几秒）。</div>
      <div class="doc-card" style="margin-bottom:2px;"><b>服务地址写法</b>：IP:端口（按所选协议拼接）或完整 http(s):// 地址（透传到源站）。</div>
    </div>`,
    async () => {
      let svc = $("#rt-service").value.trim();
      if (!/^https?:\/\//i.test(svc)) svc = rtSel.get() + "://" + svc;
      const payload = JSON.stringify({
        hostname: $("#rt-host").value.trim(),
        service: svc,
        no_tls_verify: $("#rt-notls").checked,
        note: $("#rt-note").value.trim(),
      });
      if (isEdit) await api(`/api/routes/${edit.id}`, { method: "PUT", body: payload });
      else await api(`/api/routes/${state.currentTunnel}`, { method: "POST", body: payload });
      loadRoutes();
    });
  // 自建协议下拉（buildSelect 组件）：弃用原生 select（弹层不可主题化、无下拉提示）。
  const rtSel = buildSelect($("#rt-type"), {
    options: [
      { val: "http", label: "HTTP · 大多数 NAS 服务的默认状态" },
      { val: "https", label: "HTTPS · 服务本身开启了 TLS" },
    ],
    value: isEdit && /^https:\/\//i.test(edit.service) ? "https" : "http",
    onChange: syncNotls,
  });
  function syncNotls(v) {
    const https = v === "https";
    const cb = $("#rt-notls");
    cb.disabled = !https;
    $("#rt-notls-hint").textContent = https
      ? "内网服务用自签证书时必须勾选，否则无法连通。"
      : "仅 HTTPS 服务可用：当前协议为 HTTP，本身不涉及证书校验。";
    if (!https) cb.checked = false;
  }
  if (isEdit) {
    $("#rt-host").value = edit.hostname;
    $("#rt-service").value = edit.service.replace(/^https?:\/\//i, "");
    $("#rt-note").value = edit.note || "";
  }
  syncNotls(rtSel.get());
  if (isEdit && rtSel.get() === "https") {
    $("#rt-notls").checked = !!edit.no_tls_verify;
  }
  // 账号内已绑定域名提示（真机反馈：避免记错域名）。
  // 弃用原生 datalist（移动端全屏白板、不可样式化），自建主题建议下拉：
  // 聚焦/输入时按「最后一个点之后的前缀」过滤 zone，点选自动拼成 子域名.zone。
  const hostInput = $("#rt-host"), suggest = $("#rt-suggest");
  let zones = [], activeIdx = -1;
  const closeSuggest = () => { suggest.innerHTML = ""; activeIdx = -1; };
  const applyZone = zone => {
    if (!zone) return;
    const v = hostInput.value.trim();
    const dot = v.indexOf(".");
    hostInput.value = (dot > 0 ? v.slice(0, dot) + "." : "") + zone;
    closeSuggest();
    hostInput.focus();
  };
  const renderSuggest = () => {
    const v = hostInput.value.trim().toLowerCase();
    const dot = v.lastIndexOf(".");
    const token = dot >= 0 ? v.slice(dot + 1) : "";
    const matches = zones.filter(z => !token || z.includes(token));
    activeIdx = -1;
    suggest.innerHTML = matches.map(z =>
      `<div class="suggest-item" role="option" data-zone="${esc(z)}">${esc(z)}</div>`).join("");
    // 只挂本容器内的建议项：全局选会误伤页面其它 .suggest-item（如协议下拉，曾致主机名变 nas.undefined）
    suggest.querySelectorAll(".suggest-item").forEach(el => {
      el.onclick = () => applyZone(el.dataset.zone);
    });
  };
  hostInput.addEventListener("input", renderSuggest);
  hostInput.addEventListener("focus", renderSuggest);
  hostInput.addEventListener("keydown", e => {
    const items = [...suggest.querySelectorAll(".suggest-item")];
    if (!items.length) return;
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      activeIdx = (activeIdx + (e.key === "ArrowDown" ? 1 : -1) + items.length) % items.length;
      items.forEach((el, i) => el.classList.toggle("active", i === activeIdx));
    } else if (e.key === "Enter" && activeIdx >= 0) {
      e.preventDefault();
      applyZone(items[activeIdx].dataset.zone);
    } else if (e.key === "Escape") {
      closeSuggest();
    }
  });
  const zoneHint = document.createElement("p");
  zoneHint.className = "hint";
  zoneHint.id = "rt-zones";
  zoneHint.textContent = "正在读取账号内已绑定的域名…";
  /* 插在详细信息折叠行之前：动态提示属于表单区，不落到折叠区后面 */
  $("#modal-body").insertBefore(zoneHint, $("#rt-doc-toggle"));
  api("/api/zones").then(d => {
    const el = $("#rt-zones");
    zones = d.items.map(z => z.name);
    renderSuggest();
    if (el) el.textContent = zones.length
      ? `账号内已绑定的域名：${zones.join("、")}`
      : "账号内还没有已绑定的域名";
  }).catch(() => {
    const el = $("#rt-zones");
    if (el) el.textContent = "域名列表读取失败，可手动输入";
  });
  /* 详细信息折叠（C 案定稿）：默认收起，每次打开弹窗随 innerHTML 重建自动重置 */
  const docToggle = $("#rt-doc-toggle"), docBody = $("#rt-doc-body");
  const flipDoc = () => {
    const open = docBody.classList.toggle("open");
    docToggle.classList.toggle("open", open);
    docToggle.setAttribute("aria-expanded", String(open));
  };
  docToggle.addEventListener("click", flipDoc);
  docToggle.addEventListener("keydown", e => {
    if (e.key === "Enter" || e.key === " ") { e.preventDefault(); flipDoc(); }
  });
}

/* ---- 日志页 ---- */
async function pullLogs() {
  try {
    const data = await api(`/api/logs?offset=${state.logOffset}`);
    state.logOffset = data.offset;
    if (data.lines.length) {
      $("#log-box").textContent += data.lines.join("\n") + "\n";
      $("#log-box").scrollTop = $("#log-box").scrollHeight;
    }
    const c = data.connector;
    const el = $("#log-status");
    el.textContent = c.running ? "连接器运行中" : "连接器已停止";
    el.className = "badge " + (c.running ? "ok" : "off");
  } catch (e) { /* 轮询失败静默，下轮重试 */ }
}

function startLogPolling() {
  stopLogPolling();
  state.logOffset = 0;
  state.logLive = true;
  syncLogPill();
  $("#log-box").textContent = "";
  pullLogs();
  state.logTimer = setInterval(pullLogs, 2000);
}
function stopLogPolling() {
  if (state.logTimer) { clearInterval(state.logTimer); state.logTimer = null; }
}

function syncLogPill() {
  const el = $("#log-live");
  el.classList.toggle("on", state.logLive);
  el.setAttribute("aria-pressed", String(state.logLive));
  el.textContent = state.logLive ? "实时刷新 · 开" : "实时刷新 · 关";
}

function initLogsUI() {
  /* 实时刷新开关：关=暂停拉取与滚动（截图/定位用），重开会补齐期间日志 */
  $("#log-live").addEventListener("click", () => {
    state.logLive = !state.logLive;
    syncLogPill();
    const msg = $("#log-msg");
    if (state.logLive) {
      pullLogs();
      state.logTimer = setInterval(pullLogs, 2000);
      msg.textContent = "";
    } else {
      stopLogPolling();
      msg.textContent = "已暂停，重新打开会补齐期间日志";
    }
  });
  $("#log-copy").addEventListener("click", async () => {
    const msg = $("#log-msg");
    const text = $("#log-box").textContent;
    try {
      await navigator.clipboard.writeText(text);
      msg.textContent = "已复制到剪贴板";
    } catch (e) {
      /* 局域网 HTTP 环境无 Clipboard API，退回 execCommand */
      const ta = document.createElement("textarea");
      ta.value = text;
      ta.style.position = "fixed";
      ta.style.opacity = "0";
      document.body.appendChild(ta);
      ta.select();
      document.execCommand("copy");
      ta.remove();
      msg.textContent = "已复制到剪贴板";
    }
  });
  $("#log-export").addEventListener("click", () => {
    const text = $("#log-box").textContent || "(日志为空)";
    const d = new Date(), pad = n => String(n).padStart(2, "0");
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([text], { type: "text/plain;charset=utf-8" }));
    a.download = `specus-log-${d.getFullYear()}${pad(d.getMonth() + 1)}${pad(d.getDate())}-${pad(d.getHours())}${pad(d.getMinutes())}${pad(d.getSeconds())}.txt`;
    a.click();
    URL.revokeObjectURL(a.href);
  });
}

/* ---- 设置页 ---- */
let protocolSel = null, edgeSel = null;

async function loadSettings() {
  try {
    const s = await api("/api/settings");
    protocolSel.set(s.connector_protocol || "http2");
    edgeSel.set(s.edge_ip_version || "auto");
    $("#set-autostart").checked = s.auto_start === "1";
  } catch (e) { /* 保持默认值 */ }
}

/* ---- 外观（主题色 / 背景图 / 登录页设置）----
 * 主题色写入 :root 的 --accent 系列变量全 app 生效；背景走独立层 + 遮罩。
 * 预设背景与 SubDeck 同源素材；自定义图前端压缩为 JPEG（长边 ≤1920）后上传。 */
const DEFAULT_ACCENT = "#F6821F";
const THEME_PRESETS = ["#F6821F", "#4F8EF7", "#3FA66B", "#8B5CF6", "#E5484D"];

function _hexRgb(hex) {
  const m = hex.replace("#", "");
  return [parseInt(m.slice(0, 2), 16), parseInt(m.slice(2, 4), 16), parseInt(m.slice(4, 6), 16)];
}
function _mixHex(hex, ratio) {
  /* 向白色提亮：accent-strong 用 */
  const [r, g, b] = _hexRgb(hex);
  const f = v => Math.round(v + (255 - v) * ratio);
  return `#${[f(r), f(g), f(b)].map(v => v.toString(16).padStart(2, "0")).join("")}`;
}
function applyTheme(color) {
  const c = color || DEFAULT_ACCENT;
  const [r, g, b] = _hexRgb(c);
  const root = document.documentElement;
  root.style.setProperty("--accent", c);
  root.style.setProperty("--accent-strong", _mixHex(c, .35));
  root.style.setProperty("--accent-weak", `rgba(${r}, ${g}, ${b}, .12)`);
}

function _bgUrl(preset, scope) {
  if (preset === "custom") return `/api/bg-image/${scope}`;
  return "";
}

/* 光斑预设表（家族标准，Cuniculus 同构）：同一 CSS 渲染换配色变量；
 * color = 选预设时自动带出的配套主题色 */
const BLOB_THEMES = {
  "blob:brand": {
    name: "品牌光斑", color: "#F6821F",
    vars: "--blob-1:rgba(246,130,31,.34);--blob-2:rgba(96,165,250,.22);--blob-3:rgba(226,90,90,.18);--blob-4:rgba(250,180,90,.14);--blob-base-1:#241826;--blob-base-2:#180f16;--blob-base-3:#100b10",
  },
  "blob:aurora": {
    name: "光斑·极光", color: "#22A2AD",
    vars: "--blob-1:rgba(34,162,173,.30);--blob-2:rgba(96,165,250,.26);--blob-3:rgba(52,211,153,.24);--blob-4:rgba(129,201,149,.15);--blob-base-1:#0d1b3a;--blob-base-2:#0a1228;--blob-base-3:#070b18",
  },
  "blob:sunset": {
    name: "光斑·日落", color: "#E06A12",
    vars: "--blob-1:rgba(232,106,18,.34);--blob-2:rgba(226,90,90,.26);--blob-3:rgba(250,180,90,.20);--blob-4:rgba(224,106,90,.14);--blob-base-1:#2a1626;--blob-base-2:#1a0f1a;--blob-base-3:#120b12",
  },
  "blob:candy": {
    name: "光斑·糖果", color: "#C084FC",
    vars: "--blob-1:rgba(192,132,252,.32);--blob-2:rgba(244,114,182,.26);--blob-3:rgba(103,232,249,.18);--blob-4:rgba(167,139,250,.16);--blob-base-1:#241532;--blob-base-2:#160f22;--blob-base-3:#0f0c16",
  },
  "blob:pine": {
    name: "光斑·松林", color: "#3FBFA8",
    vars: "--blob-1:rgba(47,158,143,.30);--blob-2:rgba(82,194,173,.24);--blob-3:rgba(20,101,90,.28);--blob-4:rgba(102,212,180,.14);--blob-base-1:#0a1c20;--blob-base-2:#0b2019;--blob-base-3:#071310",
  },
  "blob:deepsea": {
    name: "光斑·深海", color: "#2B9FC7",
    vars: "--blob-1:rgba(30,143,176,.32);--blob-2:rgba(43,159,199,.26);--blob-3:rgba(25,192,200,.20);--blob-4:rgba(59,130,246,.16);--blob-base-1:#061a2e;--blob-base-2:#0a1226;--blob-base-3:#060a14",
  },
};

function _applyBlobVars(el, theme) {
  for (const decl of theme.vars.split(";")) {
    const i = decl.indexOf(":");
    el.style.setProperty(decl.slice(0, i).trim(), decl.slice(i + 1).trim());
  }
}

function applyBgLayer(el, preset, maskPct, scope, brightnessPct, resyncSlider) {
  el.classList.remove("bg-blob");
  el.style.filter = "";
  if (preset && preset.startsWith("blob:")) {
    const theme = BLOB_THEMES[preset] || BLOB_THEMES["blob:brand"];
    el.hidden = false;
    el.classList.add("bg-blob");       // 出厂光斑背景（同一渲染换配色变量）
    el.style.backgroundImage = "";
    _applyBlobVars(el, theme);
    el.style.filter = `brightness(${(brightnessPct || 100) / 100})`;
  } else {
    const url = _bgUrl(preset, scope);
    if (url) {
      const dark = (maskPct / 100).toFixed(2);
      el.hidden = false;
      el.style.backgroundImage =
        `linear-gradient(rgba(5, 8, 14, ${dark}), rgba(5, 8, 14, ${dark})), url('${url}')`;
    } else {
      el.hidden = true;
      el.style.backgroundImage = "";
    }
  }
  // 登录页场景（scope=login）无亮度概念：光斑固定原亮度；滑块语义切换仅主应用
  if (resyncSlider && scope === "main") syncBgSlider(preset);
}

/* 同一根滑块，语义随背景类型切换（家族标准方案 A）：
 * 自定义图片背景 = 遮罩浓度 0-85%；光斑预设 = 光斑亮度 60-140%；无背景 = 禁用 */
function syncBgSlider(preset) {
  const slider = $("#bg-mask");
  const label = $("#lbl-bg-slider");
  const val = $("#bg-mask-value");
  if (!slider) return;
  const isBlob = !!(preset && preset.startsWith("blob:"));
  const isImage = preset === "custom";
  slider.disabled = !(isBlob || isImage);
  if (isBlob) {
    label.textContent = "光斑亮度";
    slider.min = 60; slider.max = 140; slider.step = 5;
    slider.value = appearanceState.brightness;
    val.textContent = appearanceState.brightness + "%";
  } else if (isImage) {
    label.textContent = "遮罩浓度";
    slider.min = 0; slider.max = 85; slider.step = 1;
    slider.value = appearanceState.mask;
    val.textContent = appearanceState.mask + "%";
  } else {
    label.textContent = "背景调节";
    val.textContent = "—";
  }
}

/* 前端压缩：长边 ≤1920，输出 JPEG dataURL（服务端只收 JPEG，见 upload-bg 校验） */
function compressImage(file) {
  return new Promise((resolve, reject) => {
    const img = new Image();
    const url = URL.createObjectURL(file);
    img.onload = () => {
      URL.revokeObjectURL(url);
      const long = Math.max(img.width, img.height);
      const scale = long > 1920 ? 1920 / long : 1;
      const canvas = document.createElement("canvas");
      canvas.width = Math.round(img.width * scale);
      canvas.height = Math.round(img.height * scale);
      canvas.getContext("2d").drawImage(img, 0, 0, canvas.width, canvas.height);
      resolve(canvas.toDataURL("image/jpeg", .85));
    };
    img.onerror = () => { URL.revokeObjectURL(url); reject(new Error("图片读取失败")); };
    img.src = url;
  });
}

/* 外观面板状态：预览先行，点「保存外观」才落服务端 */
const appearanceState = { color: "", bg: "blob:brand", mask: 35, brightness: 100 };
const loginAppState = { title: "", welcome: "", bg: "", mask: 45, file: null };

function renderThemeSwatches() {
  const box = $("#theme-swatches");
  box.innerHTML = THEME_PRESETS.map(c =>
    `<button type="button" class="sw${appearanceState.color === c || (!appearanceState.color && c === DEFAULT_ACCENT) ? " on" : ""}" data-color="${c}" style="background:${c}" aria-label="主题色 ${c}"></button>`
  ).join("") + `<button type="button" class="sw-custom${THEME_PRESETS.includes(appearanceState.color) || !appearanceState.color ? "" : " on"}" title="自定义主题色（在下方输入色值）" aria-label="自定义主题色">+</button>`;
  $all("#theme-swatches .sw").forEach(b => b.onclick = () => {
    appearanceState.color = b.dataset.color;
    applyTheme(b.dataset.color);
    renderThemeSwatches();
  });
  $all("#theme-swatches .sw-custom").forEach(b => b.onclick = () => $("#theme-color-input").focus());
}

/* 预设背景行（JS 渲染，家族标准）：光斑变体缩略 + 配套主题色色点；
 * 末位自定义槽（有图显缩略图，无图显「自定义」字样）；「无背景」按钮保留在下方操作行 */
function renderBgPresets() {
  const row = $("#bg-presets");
  const items = [
    ...Object.entries(BLOB_THEMES).map(([key, t]) => ({
      key, name: t.name, color: t.color, cls: "blob-thumb",
      dot: t.color || DEFAULT_ACCENT, style: t.vars,
    })),
    appearanceState.hasCustom
      ? { key: "custom", name: "自定义", color: "", cls: "custom-thumb", dot: "",
          style: `background-image:url('/api/bg-image/main')` }
      : { key: "custom", name: "自定义", color: "", cls: "preset-none", dot: "", style: "", text: "自定义" },
  ];
  row.innerHTML = items.map(it =>
    `<button type="button" class="preset-swatch${it.cls ? " " + it.cls : ""}${appearanceState.bg === it.key ? " on" : ""}" data-key="${it.key}" data-color="${it.color}" ${it.style ? `style="${it.style}"` : ""} title="${it.name}" aria-label="${it.name}">` +
    (it.dot ? `<span class="preset-dot" style="background:${it.dot}"></span>` : (it.text || "")) +
    `</button>`).join("");
  for (const b of row.querySelectorAll(".preset-swatch")) {
    b.onclick = () => {
      const key = b.dataset.key;
      if (key === "custom") {
        if (appearanceState.hasCustom) {
          appearanceState.bg = "custom";
        } else {
          $("#set-bg-file").click();   // 没传过图：直接弹选图
          return;
        }
      } else {
        appearanceState.bg = key;
        if (key.startsWith("blob:")) {
          // 光斑预设自动带配套主题色（可再单独改主题色覆盖）
          appearanceState.color = b.dataset.color || "";
          applyTheme(appearanceState.color);
          $("#theme-color-input").value = appearanceState.color;
          renderThemeSwatches();
        }
      }
      applyBgLayer($("#bg-layer"), appearanceState.bg, appearanceState.mask, "main",
        appearanceState.brightness, true);
      renderBgPresets();
    };
  }
}

function initAppearanceUI() {
  const swatches = $("#theme-swatches");
  if (!swatches || swatches.dataset.wired) return;
  swatches.dataset.wired = "1";
  renderThemeSwatches();
  renderBgPresets();
  $("#theme-color-input").addEventListener("input", e => {
    const v = e.target.value.trim();
    if (/^#[0-9a-fA-F]{6}$/.test(v)) {
      appearanceState.color = v.toUpperCase();
      applyTheme(appearanceState.color);
      renderThemeSwatches();
    }
  });
  $("#btn-theme-reset").addEventListener("click", () => {
    appearanceState.color = "";
    applyTheme("");
    renderThemeSwatches();
    $("#theme-color-input").value = "";
  });
  $("#bg-mask").addEventListener("input", e => {
    if (appearanceState.bg.startsWith("blob:")) {
      appearanceState.brightness = +e.target.value;
    } else {
      appearanceState.mask = +e.target.value;
    }
    $("#bg-mask-value").textContent = e.target.value + "%";
    applyBgLayer($("#bg-layer"), appearanceState.bg, appearanceState.mask, "main",
      appearanceState.brightness, false);
  });
  $("#set-bg-file").addEventListener("change", async e => {
    const f = e.target.files[0];
    if (!f) return;
    try {
      const data = await compressImage(f);
      await api("/api/appearance/upload-bg", { method: "POST",
        body: JSON.stringify({ scope: "main", data }) });
      appearanceState.hasCustom = true;
      appearanceState.bg = "custom";
      applyBgLayer($("#bg-layer"), appearanceState.bg, appearanceState.mask, "main",
        appearanceState.brightness, true);
      renderBgPresets();
    } catch (err) { appAlert(err.message); }
    e.target.value = "";
  });
  $("#btn-bg-clear").addEventListener("click", () => {
    appearanceState.bg = "";
    applyBgLayer($("#bg-layer"), appearanceState.bg, appearanceState.mask, "main",
      appearanceState.brightness, true);
    renderBgPresets();
  });
  $("#appearance-save").addEventListener("click", async () => {
    const msg = $("#appearance-msg");
    try {
      await api("/api/appearance", { method: "PUT", body: JSON.stringify({
        theme_color: appearanceState.color,
        bg_preset: appearanceState.bg,
        bg_mask: appearanceState.mask,
        blob_brightness: appearanceState.brightness,
      })});
      msg.textContent = "已保存";
      msg.hidden = false;
      setTimeout(() => { msg.hidden = true; }, 2000);
    } catch (e) {
      msg.textContent = e.message;
      msg.hidden = false;
    }
  });
}

function renderBgPicker() {
  $all("#login-bg-picker .bg-card").forEach(c => {
    const val = c.classList.contains("bg-upload") ? "custom" : c.dataset.bg;
    c.classList.toggle("on", loginAppState.bg === val ||
      (!loginAppState.bg && val === ""));
  });
  // 登录页光斑固定原亮度（亮度在主应用外观调节）：光斑选中时滑块禁用
  const slider = $("#login-mask");
  const label = $("#lbl-login-slider");
  if (slider) {
    const isBlob = loginAppState.bg.startsWith("blob:");
    slider.disabled = isBlob;
    if (label) label.textContent = isBlob ? "遮罩浓度（光斑亮度在主应用调节）" : "遮罩浓度";
  }
}

function initLoginAppearanceUI() {
  const picker = $("#login-bg-picker");
  if (!picker || picker.dataset.wired) return;
  picker.dataset.wired = "1";
  $all("#login-bg-picker .bg-card").forEach(c => c.addEventListener("click", () => {
    if (c.classList.contains("bg-upload")) return; // 走文件选择
    loginAppState.bg = c.classList.contains("bg-upload") ? "custom" : c.dataset.bg;
    renderBgPicker();
  }));
  $("#login-bg-file").addEventListener("change", async e => {
    const f = e.target.files[0];
    if (!f) return;
    try {
      const data = await compressImage(f);
      await api("/api/appearance/upload-bg", { method: "POST",
        body: JSON.stringify({ scope: "login", data }) });
      loginAppState.bg = "custom";
      renderBgPicker();
    } catch (err) { appAlert(err.message); }
    e.target.value = "";
  });
  $("#login-mask").addEventListener("input", e => {
    loginAppState.mask = +e.target.value;
    $("#login-mask-value").textContent = loginAppState.mask + "%";
  });
  $("#login-appearance-save").addEventListener("click", async () => {
    const msg = $("#login-appearance-msg");
    try {
      await api("/api/login-appearance", { method: "PUT", body: JSON.stringify({
        login_title: $("#login-set-title").value.trim(),
        login_welcome: $("#login-set-welcome").value.trim(),
        login_bg: loginAppState.bg,
        login_mask: loginAppState.mask,
      })});
      msg.textContent = "已保存，退出登录即可查看";
      msg.hidden = false;
      setTimeout(() => { msg.hidden = true; }, 3000);
    } catch (e) {
      msg.textContent = e.message;
      msg.hidden = false;
    }
  });
}

/* ---- 登录密码卡片（生成 / 自定义 / 忘记密码帮助） ---- */
let pwHelpLoaded = false;

async function loadPwHelp() {
  const box = $("#pw-help-content");
  if (pwHelpLoaded) return;
  box.textContent = "加载中…";
  try {
    const res = await fetch("/help/password-reset", { cache: "no-cache" });
    if (!res.ok) throw new Error("HTTP " + res.status);
    box.innerHTML = await res.text();
    pwHelpLoaded = true;
  } catch (e) {
    box.innerHTML = `<p class="hint">加载失败：${esc(e.message)}</p>`;
  }
}

function pwStrengthLabel(pw) {
  /* 非阻断式强度提示：只给建议，不强拦 */
  const classes = /[a-z]/.test(pw) + /[A-Z]/.test(pw) + /\d/.test(pw) + /[^a-zA-Z0-9]/.test(pw);
  if (pw.length >= 12 && classes >= 3) return ["强", "var(--ok)"];
  if (pw.length >= 8 && classes >= 2) return ["中", "var(--warn, #c8a24a)"];
  return ["弱：建议 12 位以上，混合大小写、数字与符号", "var(--danger)"];
}

function generatePassword() {
  /* 系统密码学随机源；四类字符各至少一个，避免外观歧义字符 */
  const upper = "ABCDEFGHJKLMNPQRSTUVWXYZ", lower = "abcdefghijkmnpqrstuvwxyz";
  const digits = "23456789", symbols = "!@#$%^&*-_=+";
  const all = upper + lower + digits + symbols;
  const buf = new Uint32Array(48);
  crypto.getRandomValues(buf);
  let idx = 0;
  const pick = set => set[buf[idx++ % buf.length] % set.length];
  const chars = [pick(upper), pick(lower), pick(digits), pick(symbols)];
  for (let i = 4; i < 20; i++) chars.push(pick(all));
  /* Fisher-Yates 打乱（同一随机源），避免类字符位置固定 */
  for (let i = chars.length - 1; i > 0; i--) {
    const j = buf[idx++ % buf.length] % (i + 1);
    [chars[i], chars[j]] = [chars[j], chars[i]];
  }
  return chars.join("");
}

async function copyToClipboard(text) {
  /* 剪贴板写入三级策略（权限模型）：
     1) 安全上下文（HTTPS/localhost）用 Clipboard API——点击手势内 Chrome/Firefox/Safari 均允许；
     2) 非安全上下文（局域网 http 直连时 navigator.clipboard 不存在）、
        权限被拒、或 Safari 异步上下文抛 NotAllowedError 时，
        降级 execCommand("copy") + 移出视口的 textarea（iOS 需 setSelectionRange）；
     3) 均失败返回 false，由调用方提示手动复制。 */
  if (navigator.clipboard && window.isSecureContext) {
    try {
      await navigator.clipboard.writeText(text);
      return true;
    } catch (e) { /* 落到 fallback */ }
  }
  try {
    const ta = document.createElement("textarea");
    ta.value = text;
    ta.setAttribute("readonly", "");
    ta.style.position = "fixed";
    ta.style.left = "-9999px";
    ta.style.top = "0";
    document.body.appendChild(ta);
    ta.select();
    ta.setSelectionRange(0, text.length);
    const ok = document.execCommand("copy");
    document.body.removeChild(ta);
    return ok;
  } catch (e) {
    return false;
  }
}

async function loadPasswordUI() {
  try {
    const d = await api("/api/auth-password");
    const src = { custom: "面板设置（本机数据目录）", env: "环境变量 / 配置文件初始值", none: "未启用（仅限本机自用）" };
    $("#pw-source").textContent = src[d.source] || d.source;
    $("#pw-reset-warn").hidden = !d.reset_pending;
  } catch (e) {
    $("#pw-source").textContent = "读取失败";
  }
}

async function savePassword() {
  const pw = $("#pw-new").value;
  if (!pw || pw.length < 6) { appAlert("密码长度需在 6 到 128 位之间"); return; }
  openConfirm("修改登录密码",
    "保存后所有已登录设备（包括当前设备）将退出登录，需使用新密码重新登录。确定修改？",
    async () => {
      try {
        await api("/api/auth-password", { method: "PUT", body: JSON.stringify({ password: pw }) });
        // 行为统一：改密后当前设备也回登录页，当场用新密码验证
        await api("/api/logout", { method: "POST" });
        $("#view-app").hidden = true;
        $("#view-login").hidden = false;
        $("#login-password").value = "";
        appAlert("登录密码已更新，请使用新密码重新登录。");
      } catch (e) {
        const msg = $("#pw-msg");
        msg.textContent = "保存失败：" + (e.message || "请求失败");
        msg.hidden = false;
      }
    });
}

function initPasswordUI() {
  $("#pw-generate").addEventListener("click", () => {
    $("#pw-new").value = generatePassword();
    $("#pw-new").dispatchEvent(new Event("input"));
  });
  $("#pw-show").addEventListener("click", () => {
    const on = $("#pw-show").getAttribute("aria-pressed") !== "true";
    $("#pw-show").setAttribute("aria-pressed", String(on));
    $("#pw-show").classList.toggle("on", on);
    $("#pw-show").textContent = "明文 · " + (on ? "开" : "关");
    $("#pw-new").type = on ? "text" : "password";
  });
  $("#pw-copy").addEventListener("click", async () => {
    const pw = $("#pw-new").value;
    if (!pw) return;
    const ok = await copyToClipboard(pw);
    if (ok) {
      const btn = $("#pw-copy"), txt = $("#pw-copy-txt");
      btn.classList.add("ok");
      txt.textContent = "已复制";
      setTimeout(() => { btn.classList.remove("ok"); txt.textContent = "复制"; }, 1500);
      appAlert("密码已复制到剪贴板，请立即粘贴保存。生成的随机密码只会显示一次，保存后无法查看。");
    } else {
      appAlert("复制失败：当前浏览器未授权剪贴板写入。请先打开「明文」开关，手动全选密码复制。");
    }
  });
  $("#pw-copy").disabled = !$("#pw-new").value;
  $("#link-proto-guide").addEventListener("click", () => switchView("proto-help"));
  $("#btn-proto-back").addEventListener("click", () => switchView("settings"));
  $("#pw-new").addEventListener("input", () => {
    $("#pw-copy").disabled = !$("#pw-new").value;
    const st = $("#pw-strength"), pw = $("#pw-new").value;
    if (!pw) { st.hidden = true; return; }
    const [label, color] = pwStrengthLabel(pw);
    st.textContent = "强度：" + label;
    st.style.color = color;
    st.hidden = false;
  });
  $("#pw-save").addEventListener("click", savePassword);
  $("#link-pw-help").addEventListener("click", () => switchView("pw-help"));
  $("#btn-pw-back").addEventListener("click", () => switchView("settings"));
}

/* ---- 传输协议介绍帮助页（按需拉取一次） ---- */
let protoGuideLoaded = false;

async function loadProtoGuide() {
  const box = $("#proto-help-content");
  if (protoGuideLoaded) return;
  box.textContent = "加载中…";
  try {
    const res = await fetch("/help/protocol", { cache: "no-cache" });
    if (!res.ok) throw new Error("HTTP " + res.status);
    box.innerHTML = await res.text();
    protoGuideLoaded = true;
  } catch (e) {
    box.innerHTML = `<p class="hint">加载失败：${esc(e.message)}</p>`;
  }
}

async function loadAppearanceUI() {
  /* 主应用外观（登录后）：拉取 → 应用主题与背景 → 刷新面板选中态 */
  try {
    const d = await api("/api/appearance");
    appearanceState.color = d.theme_color || "";
    appearanceState.bg = d.bg_preset || "";
    appearanceState.mask = +d.bg_mask || 35;
    appearanceState.brightness = +d.blob_brightness || 100;
    appearanceState.hasCustom = !!d.has_custom_bg;
    applyTheme(appearanceState.color);
    applyBgLayer($("#bg-layer"), appearanceState.bg, appearanceState.mask, "main",
      appearanceState.brightness, true);
    if (typeof renderBgPresets === "function") renderBgPresets();
    renderThemeSwatches();
    $("#theme-color-input").value = appearanceState.color;
  } catch (e) { /* 未登录或读取失败保持默认 */ }
}

function loadLoginAppearance() {
  /* 登录页外观：公开端点，进页面就渲染（未登录状态可见） */
  api("/api/login-appearance").then(d => {
    loginAppState.title = d.login_title || "";
    loginAppState.welcome = d.login_welcome || "";
    loginAppState.bg = d.login_bg || "";
    loginAppState.mask = +d.login_mask || 45;
    $("#login-title").textContent = loginAppState.title || "Specus";
    const w = $("#login-welcome");
    if (loginAppState.welcome) { w.textContent = loginAppState.welcome; w.hidden = false; }
    else w.hidden = true;
    applyBgLayer($("#login-bg"), loginAppState.bg, loginAppState.mask, "login");
    $("#login-mask").value = loginAppState.mask;
    $("#login-mask-value").textContent = loginAppState.mask + "%";
    $("#login-set-title").value = loginAppState.title;
    $("#login-set-welcome").value = loginAppState.welcome;
    renderBgPicker();
  }).catch(() => {});
}

/* 设置页导航：锚点跳转 + 滚动跟随高亮（照抄 SubDeck v1.6.9 交互） */
function initSettingsNav() {
  const nav = $(".settings-nav");
  if (!nav || nav.dataset.wired) return;
  nav.dataset.wired = "1";
  $all(".settings-nav a").forEach(a => a.addEventListener("click", e => {
    e.preventDefault();
    const target = document.querySelector(a.getAttribute("href"));
    if (target) target.scrollIntoView({ behavior: "smooth", block: "start" });
  }));
  const links = [...$all(".settings-nav a")];
  const obs = new IntersectionObserver(entries => {
    entries.forEach(en => {
      if (!en.isIntersecting) return;
      links.forEach(a => a.classList.toggle("on",
        a.getAttribute("href") === "#" + en.target.id));
    });
  }, { rootMargin: "-84px 0px -60% 0px" });
  $all(".settings-panels .panel").forEach(p => obs.observe(p));
}


function switchView(name, arg) {
  // 帮助视图归属高亮：教程→凭据页，忘记密码→设置页（仿 SubDeck 帮助视图归属）
  $all(".nav-btn").forEach(b => b.classList.toggle("active",
    b.dataset.view === name
    || (name === "cred-help" && b.dataset.view === "credentials")
    || (name === "pw-help" && b.dataset.view === "settings")
    || (name === "proto-help" && b.dataset.view === "settings")));
  $all(".panel-view").forEach(v => { v.hidden = v.id !== "view-" + name; });
  if (name === "tunnels") loadTunnels();
  if (name === "credentials") renderCredentials();
  if (name === "cred-help") loadCredGuide();
  if (name === "pw-help") loadPwHelp();
  if (name === "proto-help") loadProtoGuide();
  if (name === "routes") { if (arg) state.currentTunnel = arg; loadRoutes(); }
  if (name === "logs") startLogPolling();
  if (name === "settings") { stopLogPolling(); loadSettings(); refreshRollback(); loadAppearanceUI(); loadPasswordUI(); }
  if (name !== "logs") stopLogPolling();
}

document.addEventListener("DOMContentLoaded", () => {
  applyTheme("");  // 默认主题橙先行，登录后按外观设置覆盖
  loadLoginAppearance();  // 登录页外观：公开端点，未登录即可渲染
  // 建议下拉全局外点关闭（单监听，不随弹窗开启累积）；
  // .select-pop（自建下拉弹层）同样走外点关闭，且不会被 suggest 清空逻辑误伤
  document.addEventListener("click", e => {
    if (!e.target.closest(".suggest-wrap")) {
      $all(".suggest-wrap .suggest").forEach(el => { el.innerHTML = ""; });
    }
    if (!e.target.closest(".select-wrap")) {
      $all(".select-pop").forEach(el => { el.hidden = true; });
    }
  });
  protocolSel = buildSelect($("#set-protocol"), { options: [
    { val: "http2", label: "HTTP/2（推荐）" }, { val: "quic", label: "QUIC" }] });
  edgeSel = buildSelect($("#set-edge"), { options: [
    { val: "auto", label: "自动" }, { val: "4", label: "仅 IPv4" }, { val: "6", label: "仅 IPv6" }] });
  initBackup();
  $("#login-card").addEventListener("submit", doLogin);
  $("#logout-btn").addEventListener("click", async () => {
    stopLogPolling();
    await api("/api/logout", { method: "POST" });
    $("#view-app").hidden = true;
    $("#view-login").hidden = false;
    $("#login-password").value = "";
  });
  $all(".nav-btn").forEach(b =>
    b.addEventListener("click", () => switchView(b.dataset.view)));
  $("#tunnel-new-btn").addEventListener("click", openTunnelModal);
  $("#route-add-btn").addEventListener("click", () => openRouteModal());
  initLogsUI();
  $("#btn-cred-back").addEventListener("click", () => switchView("credentials"));
  initPasswordUI();
  // 教程入口动态渲染在凭据表单与已配置卡片中，走事件委托（两个入口 id 同前缀）
  $("#cred-body").addEventListener("click", e => {
    if (e.target.closest("[id^='link-cred-guide']")) switchView("cred-help");
  });
  $("#set-save").addEventListener("click", async () => {
    const msg = $("#set-msg");
    try {
      await api("/api/settings", { method: "PUT", body: JSON.stringify({
        connector_protocol: protocolSel.get(),
        edge_ip_version: edgeSel.get(),
        auto_start: $("#set-autostart").checked ? "1" : "0",
      })});
      msg.textContent = "已保存";
      msg.hidden = false;
      setTimeout(() => { msg.hidden = true; }, 2000);
    } catch (e) {
      msg.textContent = e.message;
      msg.hidden = false;
    }
  });

  api("/api/me").then(me => { if (me.logged_in) enterApp(); }).catch(() => {});
});

/* 手机软键盘弹出时把表单弹层压回可视区（visualViewport 高度收缩时限制弹层高度，
   并让聚焦输入框滚回视野），键盘收起后恢复。暴露 __fitModal 供无头验证。 */
(function () {
  const vv = window.visualViewport;
  let baseH = window.innerHeight;
  window.addEventListener("resize", () => {
    clearTimeout(fitModal._wr);
    /* 高度回涨视为键盘收起，恢复基准并回正滚动 */
    if (window.innerHeight > baseH) baseH = window.innerHeight;
    fitModal._wr = setTimeout(() => {
      fitModal();
      if (window.innerHeight >= baseH - 5) snapBack();
    }, 60);
  });
  function fitModal() {
    const mask = document.getElementById("modal-mask");
    if (!mask || mask.hidden) return;
    const box = mask.querySelector(".modal");
    if (!box) return;
    /* 三种内核行为分开处理，绝不能双重补偿：
       a) winShrink 大：内核自动缩小 layout viewport（resizes-content / adjustResize），
          mask(fixed inset:0) 已贴键盘上沿——只限高，不再垫 padding；
       b) 只有 vvShrink 大（iOS Safari / 旧 Chromium）：mask 仍是全屏高，
          需把贴底基准垫到键盘上沿（paddingBottom）再限高；
       c) 两者皆无（平推内核）：由 focusin 兜底处理。 */
    const winShrink = baseH - window.innerHeight;
    const vvShrink = vv ? baseH - vv.height : 0;
    if (winShrink > 120) {
      /* 全屏窗口的 100dvh 已自动跟随收缩视口，无需 JS 限高 */
      const fullscreen = matchMedia("(max-width: 767px)").matches;
      mask.style.paddingBottom = "";
      box.style.maxHeight = fullscreen ? "" : Math.max(240, Math.round(window.innerHeight) - 16) + "px";
      const active = document.activeElement;
      if (active && box.contains(active) && active.scrollIntoView) {
        active.scrollIntoView({ block: "center" });
      }
    } else if (vvShrink > 120) {
      mask.style.paddingBottom = Math.round(vvShrink) + "px";
      box.style.maxHeight = Math.max(240, Math.round(vv.height) - 16) + "px";
      const active = document.activeElement;
      if (active && box.contains(active) && active.scrollIntoView) {
        active.scrollIntoView({ block: "center" });
      }
    } else if (!window.__kbFallback) {
      mask.style.paddingBottom = "";
      box.style.maxHeight = "";
    }
  }
  if (vv) {
    vv.addEventListener("resize", fitModal);
    vv.addEventListener("scroll", fitModal);
  }
  /* 自动回正：部分内核键盘 pan 是合成器层偏移（visualViewport.offsetTop），
     不产生文档 scroll 事件、scrollTo 管不到偏移本身，必须失焦让内核复位；
     文档滚动残留则平滑回顶。三条触发线：pan 检测 / 键盘收起 / 定时巡检兜底。 */
  let snapping = false;
  function snapBack(force) {
    const mask = document.getElementById("modal-mask");
    const active = document.activeElement;
    const typing = mask && !mask.hidden && active && mask.contains(active) &&
      active.matches("input, textarea, select");
    /* 输入中不打断（浏览器 pan 是为了露出输入框）；强制档用于键盘已收起场景 */
    if (typing && !force) return;
    if (force && typing && active.blur) active.blur();
    const y = Math.max(window.pageYOffset, document.documentElement.scrollTop,
                       document.body ? document.body.scrollTop : 0);
    if (y > 0 && !snapping) {
      snapping = true;
      let smoothed = false;
      try {
        window.scrollTo({ top: 0, behavior: "smooth" });
        smoothed = window.pageYOffset > 0;  /* 旧内核忽略参数直接瞬跳 */
      } catch (e) { /* 走瞬跳兜底 */ }
      if (!smoothed) {
        document.documentElement.scrollTop = 0;
        if (document.body) document.body.scrollTop = 0;
      }
      const done = () => { snapping = false; };
      window.addEventListener("scroll", function once() {
        if (window.pageYOffset <= 0) {
          window.removeEventListener("scroll", once);
          setTimeout(done, 50);
        }
      }, { passive: true });
      setTimeout(done, 600);
    } else if (y <= 0 && force) {
      /* 无文档滚动也要推一把：读取高度强制重排，促使内核归位 visual 偏移 */
      void document.body.offsetHeight;
    }
  }
  function panned() {
    return (vv ? vv.offsetTop : 0) > 2 ||
      window.pageYOffset > 0 || document.documentElement.scrollTop > 0;
  }
  if (vv) {
    vv.addEventListener("scroll", () => {
      /* 浏览器正在为聚焦输入框对齐（合理 pan）时不干预 */
      if (panned()) snapBack(false);
    });
  }
  let snapRaf = 0;
  window.addEventListener("scroll", () => {
    if (document.getElementById("modal-mask")?.hidden) return;
    if (snapRaf) return;
    snapRaf = requestAnimationFrame(() => {
      snapRaf = 0;
      snapBack(false);
    });
  }, { passive: true });
  /* 巡检兜底：抓所有无信号场景（合成器 pan / 键盘收起未失焦 / 内核不派发事件） */
  setInterval(() => {
    const mask = document.getElementById("modal-mask");
    if (!mask || mask.hidden) return;
    if (panned()) snapBack(true);
  }, 800);
  /* 平推内核（键盘不改变任何视口尺寸）兜底：聚焦弹层输入框时，
     若短暂等待后仍无键盘迹象，按保守键盘高度 300px 压缩弹层并居中聚焦框 */
  let kbTimer = null;
  document.addEventListener("focusin", (e) => {
    const mask = document.getElementById("modal-mask");
    if (!mask || mask.hidden || !mask.contains(e.target)) return;
    if (!e.target.matches("input, textarea, select")) return;
    clearTimeout(kbTimer);
    kbTimer = setTimeout(() => {
      const kb = vv ? Math.max(baseH - vv.height, baseH - window.innerHeight) : 0;
      if (kb <= 120 && window.innerHeight >= baseH - 5) {
        /* 视口毫无变化 → 判定为平推内核，用保守键盘高度兜底 */
        mask.style.paddingBottom = "300px";
        const box = mask.querySelector(".modal");
        if (box) box.style.maxHeight = Math.max(240, baseH - 316) + "px";
        if (e.target.scrollIntoView) e.target.scrollIntoView({ block: "center" });
        window.__kbFallback = true;
      }
    }, 350);
  });
  document.addEventListener("focusout", (e) => {
    clearTimeout(kbTimer);
    /* 失焦后若没有其他聚焦目标，延迟恢复（等键盘收起动画） */
    setTimeout(() => {
      const mask = document.getElementById("modal-mask");
      if (!mask || mask.hidden) return;
      const anyFocus = mask.contains(document.activeElement) &&
        document.activeElement.matches("input, textarea, select");
      const kb = vv ? Math.max(baseH - vv.height, baseH - window.innerHeight) : 0;
      if (!anyFocus && kb <= 120) {
        mask.style.paddingBottom = "";
        const box = mask.querySelector(".modal");
        if (box) box.style.maxHeight = "";
        window.__kbFallback = false;
        snapBack();
      }
    }, 400);
  });
  window.__fitModal = fitModal;
})();

