// A marked navigation is valid for just one matching desktop request.
(async () => {
  const listing = location.pathname === "/";
  const historyMode = listing && location.hash.startsWith("#chatgpt2codex-history=");
  const pattern = historyMode ? /^#chatgpt2codex-history=([0-9a-f]{64})$/ :
    listing ? /^#chatgpt2codex-list=([0-9a-f]{64})$/ : /^#chatgpt2codex=([0-9a-f]{64})$/;
  const marker = pattern.exec(location.hash)?.[1];
  if (!marker || window !== window.top) return;
  const path = location.pathname;
  const id = historyMode ? "@history" : listing ? "@sidebar" : path.split("/").filter(Boolean).pop();
  const claim = await chrome.runtime.sendMessage({action: "claim", id, marker});
  if (!claim?.nonce) return;
  const nonce = claim.nonce;
  const hash = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(nonce + ":" + id));
  if (Array.from(new Uint8Array(hash), n => n.toString(16).padStart(2, "0")).join("") !== marker) return;

  async function send(action, data) {
    const ok = await chrome.runtime.sendMessage({action, id, nonce, ...data});
    if (!ok) throw new Error("closed");
    if (!listing && location.pathname === path && ok.next &&
        /^https:\/\/chatgpt\.com\/(?:g\/g-[\w-]+\/)?c\/[\w-]{8,128}#chatgpt2codex=[0-9a-f]{64}$/i.test(ok.next)) {
      location.replace(ok.next);
    }
  }
  let nextCheck = 0;
  async function check(state, force = false) {
    if (location.pathname !== path) throw new Error("changed");
    if (force || Date.now() >= nextCheck) {
      await send("state", {state});
      nextCheck = Date.now() + 1200;
    }
    if (location.pathname !== path) throw new Error("changed");
  }

  try {
    if (historyMode) {
      await readHistory(() => check("loading", true), page => send("history", {page}));
      return;
    }
    if (listing) {
      await readSidebar(check, list => send("sidebar", {list}));
      return;
    }
    // ChatGPT renders asynchronously. Wait for stable text, not just the HTML load event.
    let previous = "";
    let stable = 0;
    const deadline = Date.now() + 90000;
    while (Date.now() < deadline) {
      await new Promise(resolve => setTimeout(resolve, 350));
      await check("loading");
      const main = document.querySelector("main");
      const rows = main?.querySelectorAll('[data-message-author-role="user"],[data-message-author-role="assistant"]');
      if (!rows?.length || main.querySelector('[data-testid="stop-button"]')) {
        stable = 0;
        continue;
      }
      const last = rows[rows.length - 1];
      const stamp = [rows.length, last.dataset.messageId, main.textContent.length].join(":");
      stable = stamp === previous && last.innerText.trim() ? stable + 1 : 0;
      previous = stamp;
      if (stable >= 3) break;
    }
    if (stable < 3) return await send("state", {state: "empty"});
    await check("reading", true);
    const result = await extractTranscript(id, () => check("reading"));
    await check("reading", true);
    if (result?.error || result?.id !== id) throw new Error("failed");
    if (new Blob([JSON.stringify(result)]).size > 32 * 1024 * 1024) {
      return await send("state", {state: "large"});
    }
    await send("preview", {chat: result});
  } catch (error) {
    if (error.message !== "closed") {
      await send("state", {state: error.message === "changed" ? "changed" : "failed"});
    }
  }
})().catch(() => {}); // The user may cancel or close the receiver at any time.
