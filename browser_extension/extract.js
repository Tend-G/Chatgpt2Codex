// Shared by the automatic page script and the manual activeTab fallback.
async function extractTranscript(expectedId, checkActive) {
  const start = location.pathname;
  const id = start.split("/").filter(Boolean).pop();
  if (id !== expectedId) return {error: "会话已切换，本次读取已取消。"};
  const main = document.querySelector("main");
  const selector = '[data-message-author-role="user"],[data-message-author-role="assistant"]';
  const first = main?.querySelector(selector);
  if (!first) return {error: "没有找到消息。请确认已登录、能看到对话，等页面加载完成后再试。"};
  if (main.querySelector('[data-testid="stop-button"]')) return {error: "请等待本轮回复完成后重试。"};

  function readText(node) {
    if (node.nodeType === Node.TEXT_NODE) return node.nodeValue;
    if (node.nodeType !== Node.ELEMENT_NODE ||
        node.matches("script,style,svg,button,[hidden],[aria-hidden=true],.sr-only")) return "";
    if (node.tagName === "BR") return "\n";
    if (node.tagName === "PRE") {
      const code = node.querySelector("code") || node;
      const lang = code.className.match?.(/language-([\w#+.-]+)/)?.[1] || "";
      const fence = "\x60".repeat(3);
      return "\n" + fence + lang + "\n" + code.innerText.trimEnd() + "\n" + fence + "\n";
    }
    const text = Array.from(node.childNodes, readText).join("");
    if (node.tagName === "LI") return "- " + text.trim() + "\n";
    if (node.matches("td,th")) return text + "\t";
    return node.matches("p,h1,h2,h3,h4,h5,h6,div,tr,blockquote") ? text + "\n" : text;
  }

  const cache = new WeakMap();
  function collect() {
    const rows = [];
    for (const el of main.querySelectorAll(selector)) {
      if (!el.getClientRects().length || el.closest("[hidden],[aria-hidden=true]")) continue;
      const role = el.dataset.messageAuthorRole;
      const turn = el.closest("[data-turn-id],[data-testid^='conversation-turn-']");
      const key = el.dataset.messageId || turn?.dataset.turnId || turn?.dataset.testid || el;
      const cached = cache.get(el);
      if (cached?.key === key && cached.length === el.textContent.length) {
        rows.push(cached);
        continue;
      }
      const blocks = role === "assistant" ? Array.from(el.querySelectorAll(".markdown"))
        .filter(block => !block.parentElement.closest(".markdown")) : [];
      const body = role === "user" ? el.querySelector(".whitespace-pre-wrap") : null;
      const content = (blocks.length ? blocks.map(readText).join("\n") : readText(body || el)).trim();
      if (!content) continue;
      cache.set(el, {key, role, content, length: el.textContent.length});
      rows.push({key, role, content});
    }
    return rows;
  }

  let scroller = first.parentElement;
  while (scroller && !(scroller.scrollHeight > scroller.clientHeight + 4 &&
         /scroll|auto/.test(getComputedStyle(scroller).overflowY))) scroller = scroller.parentElement;
  scroller ||= document.scrollingElement;
  const saved = scroller.scrollTop;
  const messages = new Map();
  const wait = ms => new Promise(resolve => setTimeout(resolve, ms));
  const scroll = top => scroller.scrollTo({top, behavior: "instant"});
  try {
    // Visit overlapping windows of a virtualized transcript. Refuse gaps instead of guessing order.
    for (let i = 0; i < 10; i++) {
      if (checkActive) await checkActive();
      scroll(0);
      await wait(350);
      if (scroller.scrollTop < 2) break;
    }
    if (scroller.scrollTop >= 2) return {error: "未能定位会话开头，请先手动滚到顶部再重试。"};
    let previousBottom = -1;
    for (let step = 0; step < 600; step++) {
      if (checkActive) await checkActive();
      if (location.pathname !== start || !main.isConnected) return {error: "会话已切换，本次读取已取消。"};
      const rows = collect();
      if (!rows.length || (messages.size && !rows.some(row => messages.has(row.key)))) {
        return {error: "页面仍在加载或消息不连续，请重试，或使用官方 ZIP 导入。"};
      }
      for (const {key, role, content} of rows) messages.set(key, {role, content});
      const bottom = scroller.scrollHeight - scroller.clientHeight;
      if (scroller.scrollTop >= bottom - 2) {
        if (bottom === previousBottom) {
          const list = Array.from(messages.values());
          if (list[0].role !== "user") return {error: "开头缺少用户提问，请检查首条消息或使用 ZIP。"};
          return {id, title: document.title.replace(/^ChatGPT\s*[-–—]\s*|\s*[-–—]\s*ChatGPT$/i, ""), messages: list};
        }
        previousBottom = bottom;
        await wait(350);
      } else {
        scroll(scroller.scrollTop + Math.max(1, scroller.clientHeight * 0.8));
        await wait(110);
      }
    }
    return {error: "对话过长，无法确认完整性。请使用官方 ZIP 导入。"};
  } finally {
    if (location.pathname === start && scroller.isConnected) scroll(saved);
  }
}
