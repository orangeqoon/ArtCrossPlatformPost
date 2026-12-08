// generic_filler.js - 宣言的JSONレシピを解釈してDOM入力・投稿する汎用スクリプト (v1.7.0)
(function() {
  if (window.__crosspostGenericFillerLoaded) return;
  window.__crosspostGenericFillerLoaded = true;

  const chunks = [];

  function base64ToUint8Array(b64) {
    const binary = atob(b64);
    const len = binary.length;
    const bytes = new Uint8Array(len);
    for (let i = 0; i < len; i++) {
      bytes[i] = binary.charCodeAt(i);
    }
    return bytes;
  }

  function isVisible(el) {
    if (!el) return false;
    const rect = el.getBoundingClientRect();
    return rect.width > 0 || rect.height > 0 || el.type === "file";
  }

  async function waitForSelector(selectors, timeoutMs = 15000) {
    const list = Array.isArray(selectors) ? selectors : [selectors];
    const start = Date.now();
    while (Date.now() - start < timeoutMs) {
      for (const sel of list) {
        const el = document.querySelector(sel);
        if (el && isVisible(el)) return el;
      }
      await new Promise(r => setTimeout(r, 300));
    }
    return null;
  }

  function setNativeInputValue(el, value) {
    const proto = el.tagName === "TEXTAREA"
      ? window.HTMLTextAreaElement.prototype
      : window.HTMLInputElement.prototype;
    const descriptor = Object.getOwnPropertyDescriptor(proto, "value");
    if (descriptor && descriptor.set) {
      descriptor.set.call(el, value);
    } else {
      el.value = value;
    }
    el.dispatchEvent(new Event("input", { bubbles: true }));
    el.dispatchEvent(new Event("change", { bubbles: true }));
  }

  async function fillContentEditable(el, text) {
    el.focus();
    const dt = new DataTransfer();
    dt.setData("text/plain", text);
    const pasteEv = new ClipboardEvent("paste", {
      bubbles: true,
      cancelable: true,
      clipboardData: dt
    });
    el.dispatchEvent(pasteEv);
    if (!el.textContent || !el.textContent.trim()) {
      document.execCommand("selectAll", false, null);
      document.execCommand("insertText", false, text);
    }
    el.dispatchEvent(new Event("input", { bubbles: true }));
  }

  async function runSteps(stepList, fields) {
    for (const step of stepList || []) {
      const op = step.op;
      const optional = step.optional !== false;

      if (op === "wait") {
        await new Promise(r => setTimeout(r, step.ms || 500));
        continue;
      }

      if (op === "click") {
        let btn = null;
        if (step.selectors) {
          btn = await waitForSelector(step.selectors, step.timeoutMs || 5000);
        }
        if (!btn && step.textPattern) {
          const re = new RegExp(step.textPattern, "i");
          const start = Date.now();
          while (Date.now() - start < (step.timeoutMs || 5000)) {
            btn = Array.from(document.querySelectorAll("button, a, [role='button']")).find(
              el => isVisible(el) && re.test((el.textContent || "").trim())
            );
            if (btn) break;
            await new Promise(r => setTimeout(r, 300));
          }
        }
        if (!btn) {
          if (!optional) throw new Error(`要素が見つかりません: ${step.selectors || step.textPattern}`);
          continue;
        }
        btn.click();
        if (step.waitAfterMs) {
          await new Promise(r => setTimeout(r, step.waitAfterMs));
        }
        continue;
      }

      if (op === "select_option") {
        const rawVal = step.field ? fields[step.field] : step.value;
        const textVal = rawVal ? String(rawVal).trim() : "";
        const pattern = step.textPattern || (textVal ? textVal.replace(/[.*+?^${}()|[\]\\]/g, "\\$&") : "");
        if (!pattern) continue;
        const re = new RegExp(pattern, "i");

        if (step.selectors) {
          const selEl = await waitForSelector(step.selectors, step.timeoutMs || 3000);
          if (selEl && selEl.tagName === "SELECT") {
            const opt = Array.from(selEl.options).find(o => re.test((o.textContent || "").trim()) || re.test(o.value || ""));
            if (opt) {
              selEl.value = opt.value;
              selEl.dispatchEvent(new Event("input", { bubbles: true }));
              selEl.dispatchEvent(new Event("change", { bubbles: true }));
              if (step.waitAfterMs) await new Promise(r => setTimeout(r, step.waitAfterMs));
              continue;
            }
          }
        }

        const query = step.choiceSelector || "label, [role='radio'], [role='option'], button";
        const start = Date.now();
        let picked = null;
        while (Date.now() - start < (step.timeoutMs || 4000)) {
          picked = Array.from(document.querySelectorAll(query)).find(
            el => isVisible(el) && re.test((el.textContent || "").trim())
          );
          if (picked) break;
          await new Promise(r => setTimeout(r, 300));
        }
        if (picked) {
          picked.click();
          if (picked.tagName === "LABEL" && picked.htmlFor) {
            const inputEl = document.getElementById(picked.htmlFor);
            if (inputEl && inputEl.type === "radio" && !inputEl.checked) {
              inputEl.checked = true;
              inputEl.dispatchEvent(new Event("change", { bubbles: true }));
            }
          }
          if (step.waitAfterMs) await new Promise(r => setTimeout(r, step.waitAfterMs));
        } else if (!optional) {
          throw new Error(`選択肢が見つかりません: ${pattern}`);
        }
        continue;
      }

      if (op === "select_dropdown_text") {
        const val = step.field ? fields[step.field] : step.value;
        const textVal = val ? String(val).trim() : "";
        if (!textVal && !step.fallbackFirst) continue;

        const dropBtn = await waitForSelector(step.openSelectors, step.timeoutMs || 4000);
        if (!dropBtn) continue;
        dropBtn.click();
        await new Promise(r => setTimeout(r, step.waitOpenMs || 700));

        const items = Array.from(document.querySelectorAll(step.optionSelectors || '[role="option"]'))
          .filter(el => isVisible(el));
        let matched = null;
        if (textVal) {
          matched = items.find(el => (el.textContent || "").toLowerCase().includes(textVal.toLowerCase()));
        }
        if (!matched && step.fallbackFirst && items.length > 0) {
          matched = items[0];
        }
        if (matched) matched.click();
        continue;
      }

      const val = step.field ? fields[step.field] : step.value;
      if (!val || !String(val).trim()) continue;
      const textVal = String(val);

      if (op === "fill") {
        const el = await waitForSelector(step.selectors, step.timeoutMs || 8000);
        if (!el) {
          if (!optional) throw new Error(`入力欄が見つかりません: ${step.field}`);
          continue;
        }
        setNativeInputValue(el, textVal);
      } else if (op === "fill_rich") {
        const el = await waitForSelector(step.selectors, step.timeoutMs || 8000);
        if (!el) {
          if (!optional) throw new Error(`本文欄が見つかりません: ${step.field}`);
          continue;
        }
        if (el.tagName === "TEXTAREA" || el.tagName === "INPUT") {
          setNativeInputValue(el, textVal);
        } else {
          await fillContentEditable(el, textVal);
        }
      }
    }
  }

  function findEnabledSubmitButton(submitCfg) {
    const candidates = [];
    if (submitCfg.selectors) {
      const sels = Array.isArray(submitCfg.selectors) ? submitCfg.selectors : [submitCfg.selectors];
      for (const s of sels) {
        for (const el of document.querySelectorAll(s)) candidates.push(el);
      }
    }
    if (submitCfg.textPattern) {
      const re = new RegExp(submitCfg.textPattern, "i");
      for (const b of document.querySelectorAll("button, [role='button']")) {
        if (re.test((b.textContent || "").trim())) candidates.push(b);
      }
    }
    return candidates.find(b =>
      isVisible(b) &&
      !b.disabled &&
      b.getAttribute("aria-disabled") !== "true"
    ) || null;
  }

  async function executeRecipe(msg) {
    const recipe = msg.recipe || {};
    const fields = msg.fields || {};

    // 0. ファイル選択前の事前操作（投稿モーダルを開く等）
    if (Array.isArray(recipe.preSteps) && recipe.preSteps.length > 0) {
      await runSteps(recipe.preSteps, fields);
    }

    // 1. ファイル添付
    if (chunks.length > 0 && recipe.fileInput) {
      const byteArrays = chunks.map(base64ToUint8Array);
      chunks.length = 0;
      const blob = new Blob(byteArrays, { type: msg.mimeType || "application/octet-stream" });
      const file = new File([blob], msg.fileName || "media.bin", { type: msg.mimeType || "application/octet-stream" });

      const fiCfg = recipe.fileInput;
      const fileInput = await waitForSelector(fiCfg.selectors || ['input[type="file"]'], fiCfg.timeoutMs || 15000);
      if (!fileInput) {
        throw new Error(fiCfg.missingError || "ファイル選択欄が見つかりませんでした（ログイン状態を確認してください）");
      }
      const dt = new DataTransfer();
      dt.items.add(file);
      fileInput.files = dt.files;
      fileInput.dispatchEvent(new Event("change", { bubbles: true }));
      fileInput.dispatchEvent(new Event("input", { bubbles: true }));
      await new Promise(r => setTimeout(r, fiCfg.waitAfterMs || 1800));
    } else {
      chunks.length = 0;
    }

    // 2. 宣言的ステップ実行
    await runSteps(recipe.steps || [], fields);

    // 3. 半自動 / 全自動の分岐
    if (!msg.autoSubmit) {
      return {
        status: "filled_waiting_user",
        message: recipe.waitingMessage || "自動入力が完了しました。画面を確認して公開ボタンを押してください。"
      };
    }

    // 4. 公開ボタンが有効になるまでポーリング待機してクリック
    const submitCfg = recipe.submit || {};
    await new Promise(r => setTimeout(r, submitCfg.waitBeforeMs || 1200));

    const pollTimeoutMs = submitCfg.timeoutMs || 20000;
    const pollStart = Date.now();
    let publishBtn = null;
    while (Date.now() - pollStart < pollTimeoutMs) {
      publishBtn = findEnabledSubmitButton(submitCfg);
      if (publishBtn) break;
      await new Promise(r => setTimeout(r, 400));
    }

    if (!publishBtn) {
      return {
        status: "filled_waiting_user",
        message: "入力は完了しましたが、公開ボタンが有効にならなかったため手動で確認して公開してください。"
      };
    }

    if (submitCfg.clickAfterResponse) {
      setTimeout(() => publishBtn.click(), 50);
      return {
        status: "published",
        message: recipe.publishedMessage || "公開ボタンを自動クリックしました。"
      };
    }

    publishBtn.click();
    await new Promise(r => setTimeout(r, submitCfg.waitAfterMs ?? 2500));
    return {
      status: "published",
      message: recipe.publishedMessage || "公開ボタンを自動クリックしました。"
    };
  }

  chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
    if (msg.type === "media_chunk") {
      chunks[msg.index] = msg.chunk;
      sendResponse({ ok: true });
      return true;
    }
    if (msg.type === "execute_recipe") {
      executeRecipe(msg)
        .then(data => sendResponse({ ok: true, data }))
        .catch(err => sendResponse({ ok: false, error: err && err.message ? err.message : String(err) }));
      return true;
    }
  });
})();
