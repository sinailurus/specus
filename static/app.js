/* Specus 前端基线：登录与会话、视图切换。
   区 3 起按隧道/凭据/路由/日志/设置逐页接入。 */

function $(sel) { return document.querySelector(sel); }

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
    const msg = typeof data.detail === "string" ? data.detail : "请求失败";
    throw new Error(msg);
  }
  return data;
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

/* ---- 会话与视图 ---- */
async function enterApp() {
  $("#view-login").hidden = true;
  $("#view-app").hidden = false;
  const me = await api("/api/me");
  $("#app-version").textContent = "v" + me.version;
}

function switchView(name) {
  document.querySelectorAll(".nav-btn").forEach(b =>
    b.classList.toggle("active", b.dataset.view === name));
  document.querySelectorAll(".panel-view").forEach(v => {
    v.hidden = v.id !== "view-" + name;
  });
}

document.addEventListener("DOMContentLoaded", () => {
  $("#login-card").addEventListener("submit", doLogin);
  $("#logout-btn").addEventListener("click", async () => {
    await api("/api/logout", { method: "POST" });
    $("#view-app").hidden = true;
    $("#view-login").hidden = false;
    $("#login-password").value = "";
  });
  document.querySelectorAll(".nav-btn").forEach(b =>
    b.addEventListener("click", () => switchView(b.dataset.view)));

  api("/api/me").then(me => { if (me.logged_in) enterApp(); }).catch(() => {});
});
