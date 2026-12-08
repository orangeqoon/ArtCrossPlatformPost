// background.js - CrossPost Studio Generic Browser Engine (v1.7.0)

const STUDIO_HTTP_BASE = "http://127.0.0.1:19890";
const STUDIO_WS_URL = "ws://127.0.0.1:19890/api/ext/ws";
const CHUNK_SIZE_BYTES = 4 * 1024 * 1024; // 4MB per chunk

let isSyncing = false;
let lastSyncTime = 0;
let ws = null;
let wsConnecting = false;

async function getCookieTargets() {
  const stored = await chrome.storage.local.get(["cookieTargets"]);
  return Array.isArray(stored.cookieTargets) ? stored.cookieTargets : [];
}

async function fetchTargetsFromStudio() {
  try {
    const res = await fetch(`${STUDIO_HTTP_BASE}/api/ext/targets`);
    if (!res.ok) return null;
    const data = await res.json();
    if (Array.isArray(data.targets)) {
      await chrome.storage.local.set({ cookieTargets: data.targets });
      return data.targets;
    }
  } catch (e) {}
  return null;
}

async function collectAllCookies(targetsOverride = null) {
  const targets = targetsOverride || (await getCookieTargets());
  const payload = { sites: {}, raw_cookies: [] };

  for (const item of targets) {
    if (!item || !item.site) continue;
    const siteCookiesMap = new Map();

    for (const u of item.urls || []) {
      try {
        const list = await chrome.cookies.getAll({ url: u });
        for (const c of list) {
          siteCookiesMap.set(`${c.domain}:${c.name}`, c);
        }
      } catch (e) {}
    }

    for (const d of item.domains || []) {
      try {
        const list = await chrome.cookies.getAll({ domain: d });
        for (const c of list) {
          siteCookiesMap.set(`${c.domain}:${c.name}`, c);
        }
      } catch (e) {}
    }

    payload.sites[item.site] = [];
    for (const c of siteCookiesMap.values()) {
      const formatted = {
        name: c.name,
        value: c.value,
        domain: c.domain,
        path: c.path,
        expires: c.expirationDate || -1,
        httpOnly: c.httpOnly,
        secure: c.secure,
        sameSite: c.sameSite === "no_restriction" ? "None" : (c.sameSite === "lax" ? "Lax" : "Strict")
      };
      payload.sites[item.site].push(formatted);
      payload.raw_cookies.push(formatted);
    }
  }

  return payload;
}

async function flushCachedCookies(payloadOverride = null) {
  let payload = payloadOverride;
  if (!payload) {
    const stored = await chrome.storage.local.get(["cachedCookiePayload"]);
    payload = stored.cachedCookiePayload;
  }
  if (!payload || !payload.sites || Object.keys(payload.sites).length === 0) {
    return { ok: false, counts: {} };
  }

  try {
    const res = await fetch(`${STUDIO_HTTP_BASE}/api/auth/sync`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload)
    });
    if (!res.ok) return { ok: false, counts: {} };
    const result = await res.json();
    lastSyncTime = Date.now();
    return { ok: Boolean(result.success), counts: result.counts || {} };
  } catch (err) {
    return { ok: false, counts: {} };
  }
}

async function syncAllCookies(force = false) {
  const now = Date.now();
  if (isSyncing || (!force && now - lastSyncTime < 3000)) {
    return { ok: false, counts: {} };
  }
  isSyncing = true;

  try {
    const fetched = await fetchTargetsFromStudio();
    const payload = await collectAllCookies(fetched);
    await chrome.storage.local.set({
      cachedCookiePayload: payload,
      updatedAt: Date.now()
    });
    return await flushCachedCookies(payload);
  } finally {
    isSyncing = false;
  }
}

function arrayBufferToBase64(buffer) {
  const bytes = new Uint8Array(buffer);
  let binary = "";
  const step = 0x8000;
  for (let i = 0; i < bytes.length; i += step) {
    binary += String.fromCharCode.apply(null, bytes.subarray(i, i + step));
  }
  return btoa(binary);
}

function waitForTabComplete(tabId, timeoutMs = 25000) {
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => {
      chrome.tabs.onUpdated.removeListener(listener);
      reject(new Error("ページ読み込みがタイムアウトしました"));
    }, timeoutMs);

    function listener(updatedId, changeInfo) {
      if (updatedId === tabId && changeInfo.status === "complete") {
        clearTimeout(timer);
        chrome.tabs.onUpdated.removeListener(listener);
        resolve();
      }
    }
    chrome.tabs.onUpdated.addListener(listener);
  });
}

async function handleRunFillerRecipe(payload) {
  const recipe = payload.recipe || {};
  const targetUrl = recipe.url;
  if (!targetUrl) {
    throw new Error("レシピに url が指定されていません");
  }

  let buffer = null;
  if (payload.media_url) {
    const mediaRes = await fetch(payload.media_url);
    if (!mediaRes.ok) {
      throw new Error(`メディア取得失敗 (HTTP ${mediaRes.status})`);
    }
    buffer = await mediaRes.arrayBuffer();
  }

  const tab = await chrome.tabs.create({ url: targetUrl, active: true });
  await waitForTabComplete(tab.id);
  await new Promise(r => setTimeout(r, recipe.initialDelayMs || 1200));

  await chrome.scripting.executeScript({
    target: { tabId: tab.id },
    files: ["generic_filler.js"]
  });

  if (buffer) {
    const totalSize = buffer.byteLength;
    const totalChunks = Math.max(1, Math.ceil(totalSize / CHUNK_SIZE_BYTES));
    for (let i = 0; i < totalChunks; i++) {
      const start = i * CHUNK_SIZE_BYTES;
      const end = Math.min(totalSize, start + CHUNK_SIZE_BYTES);
      const chunkB64 = arrayBufferToBase64(buffer.slice(start, end));
      await chrome.tabs.sendMessage(tab.id, {
        type: "media_chunk",
        index: i,
        total: totalChunks,
        chunk: chunkB64
      });
    }
  }

  const res = await chrome.tabs.sendMessage(tab.id, {
    type: "execute_recipe",
    recipe,
    fileName: payload.file_name || "media.bin",
    mimeType: payload.mime_type || "application/octet-stream",
    fields: payload.fields || {},
    autoSubmit: Boolean(payload.auto_submit)
  });

  if (!res || !res.ok) {
    throw new Error((res && res.error) || "汎用入力スクリプトが失敗しました");
  }
  return res.data;
}

async function handleWsCommand(msg) {
  const { request_id, action, payload } = msg;
  try {
    let data = {};
    if (action === "run_filler_recipe") {
      data = await handleRunFillerRecipe(payload || {});
    } else {
      throw new Error(`未対応の拡張アクション: ${action}`);
    }
    if (ws && ws.readyState === WebSocket.OPEN) {
      ws.send(JSON.stringify({ type: "response", request_id, ok: true, data }));
    }
  } catch (err) {
    if (ws && ws.readyState === WebSocket.OPEN) {
      ws.send(JSON.stringify({
        type: "response",
        request_id,
        ok: false,
        error: err && err.message ? err.message : String(err)
      }));
    }
  }
}

function connectWebSocket() {
  if (ws && (ws.readyState === WebSocket.OPEN || ws.readyState === WebSocket.CONNECTING)) {
    return;
  }
  if (wsConnecting) return;
  wsConnecting = true;

  try {
    const socket = new WebSocket(STUDIO_WS_URL);
    socket.onopen = () => {
      ws = socket;
      wsConnecting = false;
      console.log("[CrossPost WS] Connected to Studio");
      flushCachedCookies().catch(() => {});
    };
    socket.onmessage = (event) => {
      try {
        const msg = JSON.parse(event.data);
        if (!msg) return;
        if (msg.type === "config_targets" && Array.isArray(msg.targets)) {
          chrome.storage.local.set({ cookieTargets: msg.targets }).then(() => {
            syncAllCookies(true).catch(() => {});
          });
        } else if (msg.type === "command") {
          handleWsCommand(msg);
        }
      } catch (e) {}
    };
    socket.onclose = () => {
      if (ws === socket) ws = null;
      wsConnecting = false;
    };
    socket.onerror = () => {
      wsConnecting = false;
    };
  } catch (e) {
    wsConnecting = false;
  }
}

chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
  if (message.action === "studio_opened") {
    connectWebSocket();
    syncAllCookies(true).then(r => sendResponse({ status: "connected", ...r }));
    return true;
  }
  if (message.action === "manual_sync") {
    connectWebSocket();
    syncAllCookies(true).then(r => sendResponse(r));
    return true;
  }
});

chrome.tabs.onUpdated.addListener(async (tabId, changeInfo, tab) => {
  if (changeInfo.status !== "complete" || !tab.url) return;
  const url = tab.url;
  if (url.startsWith("http://127.0.0.1:19890") || url.startsWith("http://localhost:19890")) {
    connectWebSocket();
    syncAllCookies(true).catch(() => {});
    return;
  }
  const targets = await getCookieTargets();
  const matched = targets.some(t =>
    (t.domains || []).some(d => url.includes(d.replace(/^\./, "")))
  );
  if (matched) {
    syncAllCookies().catch(() => {});
  }
});

chrome.cookies.onChanged.addListener(async (changeInfo) => {
  const domain = (changeInfo.cookie && changeInfo.cookie.domain) || "";
  if (!domain) return;
  const targets = await getCookieTargets();
  const matched = targets.some(t =>
    (t.domains || []).some(d => domain.includes(d.replace(/^\./, "")))
  );
  if (matched) {
    syncAllCookies().catch(() => {});
  }
});

if (chrome.alarms) {
  chrome.alarms.create("crosspost-ws-keepalive", { periodInMinutes: 1 });
  chrome.alarms.onAlarm.addListener((alarm) => {
    if (alarm.name === "crosspost-ws-keepalive") {
      connectWebSocket();
    }
  });
}

chrome.runtime.onInstalled.addListener(() => {
  syncAllCookies(true).catch(() => {});
  connectWebSocket();
});

chrome.runtime.onStartup.addListener(() => {
  syncAllCookies(true).catch(() => {});
  connectWebSocket();
});

connectWebSocket();
