// Only accept messages from our own top-level script, never from the page.
chrome.runtime.onMessage.addListener((request, sender, respond) => {
  if (sender.id !== chrome.runtime.id || sender.frameId !== 0 || !sender.tab) return;
  const url = new URL(sender.url);
  const batch = url.pathname === "/" && request.batch === true && /^[\w-]{8,128}$/.test(request.id);
  const id = batch ? request.id : url.pathname === "/" ? (request.id === "@history" ? "@history" : "@sidebar") :
    /^\/(?:g\/g-[\w-]+\/)?c\/([\w-]{8,128})\/?$/i.exec(url.pathname)?.[1];
  if (url.origin !== "https://chatgpt.com" || !id || id !== request.id) return;

  const headers = {"Content-Type": "application/json"};
  let body;
  if (request.action === "claim") {
    if (!/^[0-9a-f]{64}$/.test(request.marker)) return;
    headers["X-Chat-Id"] = id;
    headers["X-Import-Marker"] = request.marker;
  } else {
    if (!/^[0-9a-f]{48}$/.test(request.nonce)) return;
    headers["X-Import-Nonce"] = request.nonce;
    if (request.action === "state") headers["X-Import-State"] = request.state;
    else if (request.action === "asset" && batch) body = JSON.stringify(request.chunk);
    else if (request.action === "sidebar" && id === "@sidebar") body = JSON.stringify(request.list);
    else if (request.action === "history" && id === "@history") body = JSON.stringify(request.page);
    else if (request.action === "preview" && !id.startsWith("@") && request.chat?.id === id) body = JSON.stringify(request.chat);
    else return;
  }

  fetch("http://127.0.0.1:49736/" + request.action, {
    method: "POST", headers, body, credentials: "omit", redirect: "error",
    signal: AbortSignal.timeout(10000)
  }).then(async response => {
    respond(response.ok ? await response.json() : null);
  }).catch(() => respond(null));
  return true;
});
