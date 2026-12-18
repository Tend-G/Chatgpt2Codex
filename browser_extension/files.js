// Only resolve attachments from the current message. No URL from chat text is fetched.
function messageFiles(message, messageId) {
  const found = new Map();
  function file(id, name, size) {
    if (typeof id !== "string" || !/^file[-_][\w-]{1,160}$/.test(id)) return false;
    if (!found.has(id)) found.set(id, {id, size, name: typeof name === "string" ? name : "image"});
    return true;
  }
  const attachments = message.metadata?.attachments;
  for (const a of Array.isArray(attachments) ? attachments : []) {
    if (!file(a?.id, a?.name, a?.size)) found.set("unknown" + found.size, {name: "attachment"});
  }
  const parts = message.content?.parts;
  for (const part of Array.isArray(parts) ? parts : []) {
    if (typeof part?.asset_pointer === "string") {
      const id = /^(?:file-service|sediment):\/\/([\w-]+)$/.exec(part.asset_pointer)?.[1];
      if (!file(id)) found.set("unknown" + found.size, {name: "image"});
    }
    if (typeof part !== "string" || message.author.role !== "assistant") continue;
    for (const match of part.matchAll(/sandbox:(?:\/\/[\w.-]*)?(\/mnt\/data\/[^\s)"'<>\\]+)/g)) {
      let path;
      try { path = decodeURIComponent(match[1]); } catch { continue; }
      if (/[\x00-\x1f\\]/.test(path) || path.split("/").includes("..") || path.length > 512) continue;
      found.set(path, {path, messageId, name: path.split("/").pop()});
    }
  }
  return [...found.values()];
}

async function fileBytes(ref, id, get, alternate = false) {
  let result;
  if (ref.id) {
    const route = "/backend-api/files/download/" + ref.id;
    result = await get(route, alternate
      ? {check_context_scopes_for_conversation_id: id, download_intent: true}
      : {conversation_id: id, inline: false, download_intent: true}, true);
  } else if (ref.path && /^[\w-]+$/.test(ref.messageId)) {
    result = await get("/backend-api/conversation/" + id + "/interpreter/download",
      {message_id: ref.messageId, sandbox_path: ref.path, download_intent: !alternate}, true);
  } else throw new Error("unsupported");
  if (!(result instanceof Response)) {
    if (!result?.download_url) throw new Error("unavailable");
    const url = new URL(result.download_url, "https://chatgpt.com");
    if (url.origin !== "https://chatgpt.com" || url.pathname !== "/backend-api/estuary/content" ||
        url.username || url.password) throw new Error("origin");
    result = await fetch(url, {credentials: "same-origin", mode: "same-origin", cache: "no-store",
      redirect: "error", referrerPolicy: "no-referrer", signal: AbortSignal.timeout(30000)});
  }
  if (result.status === 429) throw new Error("limit");
  if (!result.ok) throw new Error(result.status === 404 ? "missing" : "unavailable");
  if (/^(text\/html|application\/xhtml)/i.test(result.headers.get("content-type"))) throw new Error("format");
  const max = 64 * 1024 * 1024;
  if (+result.headers.get("content-length") > max) throw new Error("large");
  const reader = result.body.getReader(), chunks = [];
  let size = 0;
  for (;;) {
    const {value, done} = await reader.read();
    if (done) break;
    size += value.length;
    if (size > max) {
      await reader.cancel();
      throw new Error("large");
    }
    chunks.push(value);
  }
  if (!size) throw new Error("empty");
  if (Number.isSafeInteger(ref.size) && ref.size > 0 && size !== ref.size) throw new Error("size");
  return new Uint8Array(await new Blob(chunks).arrayBuffer());
}

async function saveFiles(files, id, get, check, send) {
  const rows = [];
  for (const [slot, ref] of files.entries()) {
    const row = {slot, index: ref.index, name: ref.name.slice(0, 256)};
    rows.push(row);
    await check();
    try {
      let bytes;
      try {
        bytes = await fileBytes(ref, id, get);
      } catch (error) {
        if (error.message !== "missing") throw error;
        bytes = await fileBytes(ref, id, get, true);
      }
      const hash = await crypto.subtle.digest("SHA-256", bytes);
      const digest = Array.from(new Uint8Array(hash), n => n.toString(16).padStart(2, "0")).join("");
      const step = 512 * 1024;
      for (let offset = 0; offset < bytes.length; offset += step) {
        const end = Math.min(offset + step, bytes.length);
        let binary = "";
        for (let i = offset; i < end; i += 16384)
          binary += String.fromCharCode(...bytes.subarray(i, Math.min(i + 16384, end)));
        const reply = await send("asset", {chunk: {id, slot, name: row.name, offset, data: btoa(binary),
          digest: end === bytes.length ? digest : ""}});
        if (reply.failed) throw new Error("disk");
      }
    } catch (e) {
      if (["login", "closed", "changed", "limit"].includes(e.message)) throw e;
      row.error = ["unsupported", "large", "missing", "denied", "disk", "origin", "format",
        "unavailable", "empty", "size"].includes(e.message) ? e.message : "network";
    }
  }
  return rows;
}
