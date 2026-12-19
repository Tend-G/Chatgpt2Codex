// Offline coverage of the extension's read-only pagination and partial-result warnings.
// Run with node --test test_history.cjs.
const test = require("node:test");
const assert = require("node:assert/strict");
const {readFileSync} = require("node:fs");
const {runInNewContext} = require("node:vm");
const source = readFileSync(__dirname + "/browser_extension/history.js", "utf8");
const fileScript = readFileSync(__dirname + "/browser_extension/files.js", "utf8");
function loadFiles(fetch) {
  return runInNewContext(fileScript + "\n" + readFileSync(__dirname + "/browser_extension/batch.js", "utf8") +
    "\n({transcript,saveFiles,messageFiles})", {crypto: require("node:crypto").webcrypto,
    TextEncoder, Response, fetch, Blob, URL, AbortSignal, btoa});
}

test("only visible selected attachments are associated, also on image-only turns", async () => {
  const {transcript} = loadFiles();
  const msg = {author:{role:"user"}, metadata:{attachments:[{id:"file_abc", name:"screen.png"}]},
    content:{content_type:"multimodal_text", parts:[{asset_pointer:"file-service://file_abc"}]}};
  const data = {id:"selected",current_node:"last", mapping:{
    first:{parent:null,message:msg},
    hidden:{parent:"first",message:{...msg,metadata:{is_visually_hidden_from_conversation:true}}},
    last:{parent:"hidden",message:{author:{role:"assistant"},content:{content_type:"text",
      parts:["[x](sandbox:/mnt/data/my%20file.docx) https://example.org/fake.png"]}}}
  }};
  const files = [];
  const chat = await transcript(data,data.id,files);
  assert.equal(chat.messages[0].content,"（仅附件）");
  assert.equal(files.length,2);
  assert.equal(files[0].index,0);
  assert.equal(files[1].index,1);
  assert.equal(files[1].path,"/mnt/data/my file.docx");
  assert.ok(!JSON.stringify(chat).includes("file_abc"));
});

test("binary chunks are ordered and checked, signed links stay in the tab", async () => {
  const bytes = Buffer.alloc(530000, 180);
  const {saveFiles} = loadFiles(async (url, options) => {
    assert.equal(url.origin,"https://chatgpt.com");
    assert.equal(options.redirect,"error");
    assert.equal(options.headers,undefined);
    return new Response(bytes);
  });
  const chunks = [];
  const result = await saveFiles([{index:1,id:"file_1",name:"a.png"}],"selected",
    async () => ({download_url:"/backend-api/estuary/content?sig=test"}), async () => {},
    async (action, {chunk}) => { assert.equal(action,"asset"); chunks.push(chunk); return {}; });
  assert.equal(result[0].error, undefined);
  assert.equal(chunks.length,2);
  assert.equal(chunks[1].offset,524288);
  assert.deepEqual(Buffer.concat(chunks.map(c=>Buffer.from(c.data,"base64"))),bytes);
  assert.equal(chunks[1].digest,require("node:crypto").createHash("sha256").update(bytes).digest("hex"));
  assert.ok(!JSON.stringify(result).includes("sig="));
});

test("unsafe origins are skipped, unavailable file does not block later files", async () => {
  let calls=0, sent=0;
  const {saveFiles} = loadFiles(() => { throw Error("unexpected fetch"); });
  const rows = await saveFiles(["file_1","file_2","file_3"].map(id=>({id,index:0,name:"x"})),
    "selected",async path=>{
      calls++;
      if(path.endsWith("1")) return {download_url:"https://example.org/backend-api/estuary/content"};
      if(path.endsWith("2")) throw Error("missing");
      return new Response("ok");
    },async()=>{},async()=>{sent++; return {};});
  assert.equal(rows[0].error,"origin");
  assert.equal(rows[1].error,"missing");
  assert.equal(calls,4);
  assert.equal(sent,1);
});
const extract = runInNewContext(readFileSync(__dirname + "/browser_extension/batch.js", "utf8") +
  "\ntranscript", {crypto: require("node:crypto").webcrypto, TextEncoder});

test("only visible text on the selected branch reaches preview in chronological order", async () => {
  const node = (parent, role, text, extra={}) => ({parent, message: {author: {role},
    content: {content_type: "text", parts: [text]}, ...extra}});
  const data = {id: "chosen-id", current_node: "final", mapping: {
    root: {parent:null}, q: node("root", "user", "问"),
    old: node("q", "assistant", "excluded"),
    hidden: node("q", "user", "excluded", {metadata: {is_visually_hidden_from_conversation: true}}),
    tool: node("hidden", "tool", "excluded"),
    thinking: node("tool", "assistant", "excluded", {channel:"analysis"}),
    final: node("thinking", "assistant", "", {content:{content_type:"multimodal_text",
      parts:["答", {asset_pointer:"excluded"}, "后文"]}})
  }};
  const chat = await extract(data, data.id);
  assert.equal(chat.omitted, true);
  assert.equal(chat.messages.length, 2);
  assert.equal(chat.messages[0].content, "问");
  assert.equal(chat.messages[1].content, "答\n后文");
  assert.ok(!JSON.stringify(chat).includes("excluded"));
  await assert.rejects(extract(data, "other-id"));
  data.mapping.q.parent = "final";
  await assert.rejects(extract(data, data.id));
  data.mapping.q.parent = "missing";
  await assert.rejects(extract(data, data.id));
});

async function simulate(page, session = {accessToken: "synthetic-login"}) {
  const history = [];
  const requests = [];
  const fetch = async (url, options) => {
    assert.equal(options.mode, "same-origin");
    assert.equal(options.redirect, "error");
    assert.equal(options.cache, "no-store");
    if (url === "https://chatgpt.com/api/auth/session") {
      assert.equal(options.headers.has("Authorization"), false);
      return {ok: true, status: 200, json: async () => session};
    }
    requests.push(url);
    assert.equal(options.headers.get("Authorization"), "Bearer synthetic-login");
    const result = page(url.pathname, url.searchParams);
    return {status: result.status || 200, ok: !result.status, json: async () => result};
  };
  const scan = runInNewContext(source + "\nreadHistory", {
    URL, URLSearchParams, AbortSignal, Headers, fetch, setTimeout: fn => fn(),
    crypto: require("node:crypto").webcrypto, TextEncoder
  });
  await scan(async () => {}, batch => history.push(batch));
  assert.ok(history.at(-1).done);
  assert.ok(requests.every(url => url.origin === "https://chatgpt.com"));
  assert.ok(!JSON.stringify({history, requests}).includes("synthetic-login"));
  return {history, requests};
}

test("a guest session never becomes a successful empty index", async () => {
  const {history, requests} = await simulate(() => ({items: []}), {});
  assert.equal(requests.length, 0);
  assert.equal(history.at(-1).error, "login");
});

test("only a stable account and workspace digest leaves the history script", async () => {
  const scan = async (user, workspace) => {
    const session = {user: {id:user, email:"private@example.test"}, account:{id:workspace},
                     accessToken:"synthetic-login"};
    const {history} = await simulate(() => ({items: []}), session);
    assert.ok(history.every(page => page.source === history[0].source));
    assert.match(history[0].source, /^[a-f0-9]{64}$/);
    assert.doesNotMatch(JSON.stringify(history), /private@|user-demo|workspace-demo/);
    return history[0].source;
  };
  const first = await scan("user-demo1", "workspace-demo1");
  assert.equal(first, await scan("user-demo1", "workspace-demo1"));
  assert.notEqual(first, await scan("user-demo2", "workspace-demo1"));
  assert.notEqual(first, await scan("user-demo1", "workspace-demo2"));
});

test("switching accounts after listing prevents body and attachment requests", async () => {
  const id = "example-id";
  const nonce = "0".repeat(48);
  const marker = require("node:crypto").createHash("sha256").update(nonce + ":" + id).digest("hex");
  const states = [];
  const win = {};
  win.top = win;
  const context = {
      location:{pathname:"/", hash:"#chatgpt2codex-batch=" + id + "." + marker},
      crypto:require("node:crypto").webcrypto, TextEncoder,
      chrome:{runtime:{sendMessage:async msg => {
        if (msg.action === "claim") return {nonce, source:"first", download:true};
        states.push(msg.state);
        return {};
      }}},
      withAccount:async (_,run) => run(() => assert.fail("unexpected conversation request"),"other")
  };
  const read = runInNewContext(readFileSync(__dirname + "/browser_extension/batch.js","utf8")
    + "\nreadBatch", context);
  context.window = win;
  await read();
  assert.deepEqual(states, ["changed"]);
});

test("offset and cursor pages, project metadata, only list fields", async () => {
  const {history, requests} = await simulate((path, params) => {
    if (path.endsWith("/snorlax/sidebar")) {
      return params.has("cursor") ? {items: [], cursor: null} :
        {items: [{gizmo: {gizmo: {id: "g-p-test", display: {name: "项目"}}}}], cursor: "two"};
    }
    if (path.includes("g-p-test")) {
      return params.has("cursor") ? {items: [{id: "project-02"}]} :
        {items: [{id: "project-01"}], cursor: "more"};
    }
    if (params.get("is_archived") === "true") return {items: [{id: "old-chat"}]};
    return {items: [{id: "normal-0" + params.get("offset"), snippet: "excluded"}], total: 2};
  });
  assert.equal(requests.length, 7);
  const rows = history.flatMap(batch => batch.items);
  assert.equal(rows.length, 5);
  assert.equal(rows[2].archived, true);
  assert.equal(rows[4].project, "项目");
  assert.ok(!JSON.stringify(rows).includes("excluded"));
  assert.deepEqual(history.filter(batch => batch.counts?.finished)
    .map(batch => [batch.stage, batch.counts.unique, batch.counts.total]),
    [["active", 2, 2], ["archived", 1, null], ["projects", 1, null], ["project", 2, null]]);
});

test("an incomplete project cursor is reported instead of skipping the next project", async () => {
  const {history} = await simulate(path => {
    if (path.endsWith("/snorlax/sidebar")) return {items: [{id:"g-p-one"}, {id:"g-p-two"}]};
    if (path.includes("g-p-one")) return {items: [], has_more: true, cursor: null};
    if (path.includes("g-p-two")) return {items: [{id:"second-id"}]};
    return {items: [], total: 0};
  });
  assert.ok(history.some(batch => batch.stage === "project" && batch.error === "missing"));
  assert.equal(history.flatMap(batch => batch.items)[0].id, "second-id");
});

test("expired login and rate limiting stop, never silently change sources", async () => {
  for (const [status, reason] of [[401,"login"], [429,"limit"]]) {
    const {history, requests} = await simulate(() => ({status}));
    assert.equal(requests.length, 1);
    assert.equal(history.at(-1).error, reason);
  }
});

test("repeated offset and inaccessible archives are both reported", async () => {
  const {history, requests} = await simulate((path, p) =>
    path.includes("gizmos") ? {items: []} : p.get("is_archived") === "true" ?
      {status:403} : {items: [{id: "repeat-id"}], total: 90});
  assert.equal(requests.length, 4);
  assert.ok(history.some(batch => batch.error === "repeat"));
  assert.ok(history.some(batch => batch.error === "denied"));
});
