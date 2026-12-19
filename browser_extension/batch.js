// Project only the visible text on the active branch. Never forward the tree,
// sibling branches, tool calls, system messages or account metadata.
async function transcript(data, id, files = null) {
  if ((data?.conversation_id || data?.id) !== id || !data.mapping || !data.current_node)
    throw new Error("format");
  const messages = [], seen = new Set();
  let omitted = false;
  let key = data.current_node;
  while (key !== null) {
    if (typeof key !== "string" || seen.has(key) || !Object.hasOwn(data.mapping, key))
      throw new Error("branch");
    seen.add(key);
    const node = data.mapping[key];
    if (!node || (node.id && node.id !== key)) throw new Error("branch");
    const messageId = key;
    key = node.parent;
    const m = node.message;
    const role = m?.author?.role;
    if (!["user", "assistant"].includes(role) || m.metadata?.is_visually_hidden_from_conversation ||
        (m.recipient && m.recipient !== "all") || ["analysis", "commentary"].includes(m.channel)) continue;
    const body = m.content;
    const refs = files ? messageFiles(m, messageId) : [];
    if (!["text", "multimodal_text", "code"].includes(body?.content_type)) {
      omitted = true;
      if (refs.length) messages.push({role, content: "（仅附件）", refs});
      continue;
    }
    const parts = body.parts ?? [body.text];
    if (!Array.isArray(parts)) throw new Error("format");
    const strings = parts.filter(p => typeof p === "string");
    if (strings.length !== parts.length || m.metadata?.attachments?.length) omitted = true;
    const content = strings.join("\n").trim();
    if (content || refs.length) messages.push({role, content: content || "（仅附件）", refs});
  }
  messages.reverse();
  messages.forEach((row, index) => {
    for (const ref of row.refs) files.push({...ref, index});
    delete row.refs;
  });
  if (messages[0]?.role !== "user") throw new Error("empty");
  const digest = await sha256(JSON.stringify([id, messages.map(m => [m.role, m.content])]));
  return {id, title: String(data.title || "未命名会话"), messages, omitted, digest};
}

async function sha256(text) {
  const hash = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(text));
  return Array.from(new Uint8Array(hash), n => n.toString(16).padStart(2, "0")).join("");
}

async function readBatch() {
  const first = /^#chatgpt2codex-batch=([\w-]{8,128})\.([0-9a-f]{64})$/.exec(location.hash);
  if (!first || window !== window.top || location.pathname !== "/") return;
  let [, id, marker] = first;
  let nonce, download, expected;
  async function send(action, fields) {
    const result = await chrome.runtime.sendMessage({batch: true, id, nonce, action, ...fields});
    if (!result) throw new Error("closed");
    return result;
  }
  async function claim() {
    const grant = await send("claim", {marker});
    nonce = grant.nonce;
    download = grant.download === true;
    expected = grant.source;
    if (!nonce || await sha256(nonce + ":" + id) !== marker) throw new Error("closed");
  }
  async function check() {
    if (location.pathname !== "/") throw new Error("changed");
    await send("state", {state: "reading"});
  }
  await claim();
  try {
    await withAccount(check, async (get, source) => {
      for (;;) {
        if (expected !== undefined && source !== expected) throw new Error("changed");
        let chat, state;
        try {
          const files = [];
          chat = await transcript(await get("/backend-api/conversation/" + id), id, download ? files : null);
          chat.source = source;
          if (download) chat.files = await saveFiles(files, id, get, check, send);
          if (new Blob([JSON.stringify(chat)]).size > 32 * 1024 * 1024) state = "large";
        } catch (e) {
          if (["login", "limit", "changed", "closed"].includes(e.message)) throw e;
          state = "failed";
        }
        await check();
        const reply = state ? await send("state", {state}) : await send("preview", {chat});
        if (!reply.next) return;
        // Each next ID and one-time marker must come from the desktop selection.
        const next = /^https:\/\/chatgpt\.com\/c\/([\w-]{8,128})#chatgpt2codex=([0-9a-f]{64})$/.exec(reply.next);
        if (!next) throw new Error("changed");
        [, id, marker] = next;
        await claim();
        await new Promise(resolve => setTimeout(resolve, 400));
      }
    });
  } catch (e) {
    if (e.message !== "closed") {
      const state = ["login", "limit", "changed"].includes(e.message) ? e.message : "interrupted";
      await send("state", {state});
    }
  }
}

if (typeof window !== "undefined") readBatch().catch(() => {}); // Receiver closed.
