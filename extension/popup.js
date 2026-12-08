// popup.js - CrossPost Studio Generic Session Sync & Server Launcher (v1.7.0)
const STUDIO_URL = "http://127.0.0.1:19890";
const LAUNCH_PROTOCOL_URL = "crosspost-studio://start";

const launchBtn = document.getElementById("launch-btn");
const syncBtn = document.getElementById("sync-btn");
const serverBadge = document.getElementById("server-badge");
const statusDiv = document.getElementById("status");

function showStatus(cls, html) {
  statusDiv.style.display = "block";
  statusDiv.className = cls;
  statusDiv.innerHTML = html;
}

async function isServerAlive() {
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), 1200);
  try {
    const res = await fetch(`${STUDIO_URL}/api/ext/status`, { signal: ctrl.signal });
    return res.ok;
  } catch (e) {
    return false;
  } finally {
    clearTimeout(timer);
  }
}

async function refreshServerState() {
  const alive = await isServerAlive();
  if (alive) {
    serverBadge.textContent = "🟢 稼働中";
    serverBadge.style.color = "#6ee7b7";
    launchBtn.textContent = "🌐 CrossPost Studio を開く";
  } else {
    serverBadge.textContent = "⚪ 停止中";
    serverBadge.style.color = "#94a3b8";
    launchBtn.textContent = "🚀 サーバーを起動して開く";
  }
  return alive;
}

function triggerProtocolLaunch() {
  const a = document.createElement("a");
  a.href = LAUNCH_PROTOCOL_URL;
  a.style.display = "none";
  document.body.appendChild(a);
  a.click();
  a.remove();
}

launchBtn.addEventListener("click", async () => {
  launchBtn.disabled = true;
  try {
    if (await isServerAlive()) {
      await chrome.tabs.create({ url: STUDIO_URL });
      window.close();
      return;
    }

    showStatus("info", "サーバーを起動しています...<br><span style='font-size:10px;'>初回のみ確認ダイアログが出たら「開く」を押してください。</span>");
    triggerProtocolLaunch();

    for (let i = 0; i < 24; i++) {
      await new Promise(r => setTimeout(r, 500));
      if (await isServerAlive()) {
        await refreshServerState();
        await chrome.tabs.create({ url: STUDIO_URL });
        window.close();
        return;
      }
    }

    showStatus("error", "起動を確認できませんでした。<br><span style='font-size:10px; color:#cbd5e1;'>install_launcher.ps1 の登録、または start.bat での起動をご確認ください。</span>");
  } finally {
    launchBtn.disabled = false;
  }
});

syncBtn.addEventListener("click", async () => {
  showStatus("", "セッションを取得・同期中...");

  try {
    const res = await chrome.runtime.sendMessage({ action: "manual_sync" });
    if (res && res.ok) {
      const counts = res.counts || {};
      const summary = Object.entries(counts)
        .map(([site, cnt]) => `${site}: ${cnt}件`)
        .join(", ");
      showStatus("success", summary ? `同期完了！ (${summary})` : "同期完了！ (対象サイト設定を読み込みました)");
    } else {
      showStatus("error", "ローカルにキャッシュしました。<br><span style='font-size:10px; color:#cbd5e1;'>Studio起動後に自動反映されます。</span>");
    }
  } catch (err) {
    showStatus("error", "同期エラーが発生しました。");
    console.error(err);
  }
});

refreshServerState();
