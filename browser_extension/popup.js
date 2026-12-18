const statusLine = document.getElementById("status");

async function send(path, nonce, body) {
  const headers = {"Content-Type": "application/json"};
  if (nonce) headers["X-Import-Nonce"] = nonce;
  let response;
  try {
    response = await fetch("http://127.0.0.1:49736/" + path, {
      method: "POST", headers, body, credentials: "omit", redirect: "error",
      signal: AbortSignal.timeout(12000)
    });
  } catch {
    throw new Error("请先在桌面程序粘贴私人链接，保持等待窗口开启。");
  }
  if (response.status === 413) throw new Error("文本超过 32 MB，请改用官方 ZIP 导出。");
  if (!response.ok) throw new Error("接收请求已失效或内容不完整，请回到桌面程序重新发起。");
  return response.json();
}

async function readCurrent() {
  const [tab] = await chrome.tabs.query({active: true, currentWindow: true});
  const id = /^https:\/\/chatgpt\.com\/(?:g\/g-[\w-]+\/)?c\/([\w-]{8,128})\/?(?:[?#]|$)/i.exec(tab?.url)?.[1];
  if (!id) throw new Error("请在已登录的 ChatGPT 私人会话页面点击此扩展。");
  const {nonce, digest} = await send("prepare");
  const hash = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(nonce + ":" + id));
  const actual = Array.from(new Uint8Array(hash), n => n.toString(16).padStart(2, "0")).join("");
  if (actual !== digest) throw new Error("当前标签页与桌面程序的链接不一致，请切换到指定会话再试。");
  statusLine.textContent = "正在读取页面，长对话会自动滚动。请保持此窗口开启。";
  const [execution] = await chrome.scripting.executeScript({
    target: {tabId: tab.id}, func: extractTranscript, args: [id]
  });
  const result = execution?.result;
  if (result?.error) throw new Error(result.error);
  if (!result || result.id !== id) throw new Error("页面已变化，请在会话加载完成后重试。");
  await send("preview", nonce, JSON.stringify(result));
  statusLine.textContent = "已读取 " + result.messages.length + " 条消息。请回到 ChatGPT2Codex 核对预览并选择目标项目。";
}

readCurrent().catch(error => { statusLine.textContent = error.message; });
