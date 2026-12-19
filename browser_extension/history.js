// Only called after a verified desktop request. Keep authentication and raw
// account responses inside the isolated script on chatgpt.com.
async function withAccount(check, run) {
  const root = "https://chatgpt.com";
  const wait = ms => new Promise(resolve => setTimeout(resolve, ms));
  const fail = reason => { throw new Error(reason); };
  // Authentication stays in this isolated script for one verified scan. Never
  // pass these headers (or the session response) to the worker or receiver.
  const headers = new Headers({Accept: "application/json"});
  let source = "";
  const options = {mode: "same-origin", credentials: "same-origin", redirect: "error",
                   cache: "no-store", referrerPolicy: "no-referrer"};
  async function authorize() {
    await check();
    const response = await fetch(root + "/api/auth/session", {
      ...options, signal: AbortSignal.timeout(15000), headers
    }).catch(() => fail("network"));
    if (response.status === 429) fail("limit");
    if (response.status === 403) fail("denied");
    if (response.status === 401) fail("login");
    if (!response.ok) fail("network");
    const session = await response.json().catch(() => fail("format"));
    if (typeof session?.accessToken !== "string" || !session.accessToken.trim()) fail("login");
    const user = session.user?.id || session.user?.email;
    if (typeof user === "string" && user) {
      const identity = JSON.stringify(["chatgpt2codex", user, session.account?.id || ""]);
      const hash = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(identity));
      source = Array.from(new Uint8Array(hash), b => b.toString(16).padStart(2, "0")).join("");
    }
    headers.set("Authorization", "Bearer " + session.accessToken);
  }

  async function get(path, params = {}, file = false) {
    const url = new URL(path, root);
    if (url.origin !== root || !url.pathname.startsWith("/backend-api/")) fail("denied");
    url.search = new URLSearchParams(params);
    for (let attempt = 0; attempt < 2; attempt++) {
      await check();
      let response;
      try {
        response = await fetch(url, {
          ...options, headers,
          signal: AbortSignal.timeout(20000)
        });
      } catch {
        if (attempt) fail("network");
        await wait(2000);
        continue;
      }
      if (response.status === 401) fail("login");
      if (response.status === 403) fail("denied");
      if (response.status === 429) fail("limit");
      if (file && response.status === 404) fail("missing");
      if (response.status >= 500 && !attempt) {
        await wait(2000);
        continue;
      }
      if (!response.ok) fail("network");
      if (file && (!response.headers.get("content-type")?.includes("json") ||
          response.headers.get("content-disposition")?.includes("attachment"))) return response;
      return response.json().catch(() => fail("format"));
    }
  }

  try {
    await authorize();
    return await run(get, source);
  } finally {
    headers.delete("Authorization");
  }
}

async function readHistory(check, send) {
  const size = 30;
  const projects = new Map();
  const wait = ms => new Promise(resolve => setTimeout(resolve, ms));
  const fail = reason => { throw new Error(reason); };
  let stage = "active";
  let get;
  let source = "";
  const publish = page => send({...page, source});

  function metadata(row, project) {
    const id = row?.id || row?.conversation_id;
    if (typeof id !== "string" || !/^[\w-]{8,128}$/.test(id)) return null;
    const projectId = row.project_id || row.gizmo_id;
    const name = project || projects.get(projectId) ||
      (typeof projectId === "string" && projectId.startsWith("g-p-") ? projectId : "");
    return {id, title: String(row.title || "未命名会话").slice(0, 200),
            archived: stage === "archived" || row.is_archived === true, project: name};
  }

  async function pages(endpoint, params, project = "") {
    const offsetMode = stage === "active" || stage === "archived";
    const cursors = new Set();
    const ids = new Set();
    let offset = 0;
    let cursor;
    for (;;) {
      const query = {...params, limit: size};
      if (offsetMode) query.offset = offset;
      else if (cursor != null) query.cursor = cursor;
      const page = await get(endpoint, query);
      if (!Array.isArray(page?.items)) fail("format");
      const items = [];
      const before = ids.size;
      let missing = page.has_missing_conversations === true;
      for (const raw of page.items) {
        if (stage === "projects") {
          const entry = raw?.gizmo?.gizmo || raw?.gizmo || raw;
          const id = entry?.id;
          if (typeof id !== "string" || !/^g-[\w-]+$/.test(id)) {
            missing = true;
            continue;
          }
          ids.add(id);
          projects.set(id, String(entry.display?.name || entry.name || id).slice(0, 150));
        } else {
          const item = metadata(raw, project);
          if (!item) missing = true;
          else {
            ids.add(item.id);
            items.push(item);
          }
        }
      }
      const total = Number.isSafeInteger(page.total) && page.total >= 0 ? page.total : null;
      offset += page.items.length;
      const next = "next_cursor" in page ? page.next_cursor : page.cursor;
      const hasCursor = next !== null && next !== undefined && next !== "";
      const finished = page.has_more === false || (offsetMode
        ? !page.items.length || (total !== null ? offset >= total : page.items.length < (page.limit || size) && !page.has_more)
        : !hasCursor);
      if (finished && (page.has_more === true || (total !== null && total > ids.size))) missing = true;
      await publish({stage, items, error: missing ? "missing" : "", done: false,
                     counts: {total, unique: ids.size, finished}});
      if (finished) break;
      if ((offsetMode && ids.size === before) || (!offsetMode && cursors.has(String(next)))) fail("repeat");
      if (!offsetMode) {
        cursors.add(String(next));
        cursor = next;
      }
      await wait(200);
    }
  }

  function reason(e) {
    return ["login", "limit", "denied", "network", "format", "repeat"].includes(e.message)
      ? e.message : "format";
  }

  async function scan(endpoint, params, project) {
    try {
      await pages(endpoint, params, project);
    } catch (e) {
      if (["closed", "changed", "login", "limit"].includes(e.message)) throw e;
      await publish({stage, items: [], error: reason(e), done: false});
    }
  }

  async function list(request, identity) {
    get = request;
    source = identity;
    // These are separate web collections. The project index is paginated on the
    // server; it does not depend on DOM nodes, expansion state or sidebar scrolling.
    await scan("/backend-api/conversations", {order: "updated", is_archived: false});
    stage = "archived";
    await scan("/backend-api/conversations", {order: "updated", is_archived: true});
    stage = "projects";
    await scan("/backend-api/gizmos/snorlax/sidebar", {conversations_per_gizmo: 0, owned_only: false});
    stage = "project";
    for (const [id, name] of projects) {
      await wait(200);
      await scan("/backend-api/gizmos/" + id + "/conversations", {gizmo: id, owned_only: false}, name);
    }
    await publish({stage, items: [], done: true});
  }
  try {
    await withAccount(check, list);
  } catch (e) {
    if (["closed", "changed"].includes(e.message)) throw e;
    await publish({stage, items: [], error: reason(e), done: true});
  }
}
