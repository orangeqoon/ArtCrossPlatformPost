// studio_bridge.js - Runs on CrossPost Studio UI (127.0.0.1:19890) (v1.7.0)
(function() {
  try {
    chrome.runtime.sendMessage({ action: "studio_opened", url: window.location.href });
  } catch (e) {
    // ignore if extension context invalidated
  }
})();
