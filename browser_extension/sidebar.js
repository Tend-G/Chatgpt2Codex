// Read only conversation links in the sidebar. No message elements or account credentials.
async function readSidebar(check, publish) {
  const seen = new Map();
  const wait = ms => new Promise(resolve => setTimeout(resolve, ms));
  const sidebar = "aside,nav,#sidebar,#history,#stage-slideover-sidebar,[data-testid='sidebar']";
  const deadline = Date.now() + 120000;
  let scroller, saved = 0, lastSize = 0, lastSent = 0, bottomSince = 0;

  function links() {
    const rows = [];
    for (const anchor of document.querySelectorAll("a[href*='/c/']")) {
      if (!anchor.closest(sidebar) || anchor.closest("main,article,[role=main]")) continue;
      const id = /^\/(?:g\/g-[\w-]+\/)?c\/([\w-]{8,128})\/?$/i.exec(anchor.pathname)?.[1];
      if (!id || anchor.origin !== location.origin) continue;
      rows.push({anchor, id, path: anchor.pathname});
    }
    return rows;
  }

  function scrollParent(anchor) {
    for (let el = anchor.parentElement; el && el !== document.body; el = el.parentElement) {
      if (el.clientHeight && el.scrollHeight > el.clientHeight + 2 &&
          /auto|scroll/.test(getComputedStyle(el).overflowY)) return el;
    }
  }

  try {
    while (Date.now() < deadline && seen.size < 5000) {
      await wait(220);
      await check("loading");
      const rows = links();
      if (!rows.length) continue;
      if (!scroller?.isConnected) {
        scroller = rows.map(row => scrollParent(row.anchor)).find(Boolean);
        if (scroller) {
          saved = scroller.scrollTop;
          if (saved > 0) {
            scroller.scrollTo({top: 0, behavior: "instant"});
            continue;
          }
        }
      }
      const before = seen.size;
      for (const {anchor, id, path} of rows) {
        if (seen.has(id) || seen.size >= 5000) continue;
        const title = (anchor.querySelector(".truncate, .truncate-mask")?.textContent ||
          anchor.innerText || anchor.getAttribute("aria-label") || anchor.textContent || "").trim();
        if (title) seen.set(id, {title: title.slice(0, 200), path});
      }
      if (seen.size !== lastSize && Date.now() - lastSent > 800) {
        await publish({items: Array.from(seen.values()), done: false});
        lastSize = seen.size;
        lastSent = Date.now();
      }
      if (scroller && scroller.scrollTop + scroller.clientHeight < scroller.scrollHeight - 2) {
        bottomSince = 0;
        scroller.scrollBy({top: Math.max(1, scroller.clientHeight * 0.75), behavior: "instant"});
      } else {
        if (!bottomSince || before !== seen.size) bottomSince = Date.now();
        if (seen.size && Date.now() - bottomSince > 2400) break;
      }
    }
    await check("loading", true);
    await publish({items: Array.from(seen.values()), done: true});
  } finally {
    if (location.pathname === "/" && scroller?.isConnected) scroller.scrollTo({top: saved, behavior: "instant"});
  }
}
