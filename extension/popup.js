"use strict";

const local = "http://127.0.0.1:8765";
const element = (id) => document.getElementById(id);
const status = (text) => { element("status").textContent = text; };

function visibleCapture(mode) {
  const selection = window.getSelection();
  const visible = (node) => node.checkVisibility({ checkOpacity: true, checkVisibilityCSS: true })
    && !node.closest("[hidden], [inert], [aria-hidden='true']");
  const region = [...document.querySelectorAll("article, [role='article'], main")]
    .find((node) => visible(node) && node.getBoundingClientRect().bottom > 0
      && node.getBoundingClientRect().top < window.innerHeight) || document.body;
  const links = [...(mode === "main" ? region : document).querySelectorAll("a[href]")]
    .filter((anchor) => visible(anchor) && /^https:\/\//i.test(anchor.href)
      && (mode === "main" || (!selection.isCollapsed && selection.containsNode(anchor, true))))
    .slice(0, 40)
    .map((anchor) => ({ label: anchor.innerText.trim().slice(0, 120), url: anchor.href }));
  const text = mode === "main" ? region.innerText : selection.toString();
  return { text: text.replace(/https?:\/\/[^\s<>"]+/gi, "").slice(0, 50000), links };
}

async function inspect(mode) {
  try {
    const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
    if (!tab?.id || !tab.url?.startsWith("https://")) throw new Error();
    const [capture] = await chrome.scripting.executeScript({ target: { tabId: tab.id }, func: visibleCapture, args: [mode] });
    element("page").value = tab.url;
    element("text").value = capture.result.text;
    const list = element("links");
    list.querySelectorAll("label").forEach((node) => node.remove());
    for (const { label, url } of new Map(capture.result.links.map((link) => [link.url, link])).values()) {
      const line = document.createElement("label");
      const checkbox = document.createElement("input");
      checkbox.type = "checkbox";
      checkbox.value = url;
      line.append(checkbox, document.createTextNode(label ? label + " · " + url : url));
      list.append(line);
    }
    list.hidden = !capture.result.links.length;
    element("send").disabled = false;
    status("Review the text and tick each link you want to stage.");
  } catch {
    status("Open an HTTPS recruitment page in your current tab and try again.");
  }
}

element("open").addEventListener("click", () => chrome.tabs.create({ url: local }));
element("selection").addEventListener("click", () => inspect("selection"));
element("main").addEventListener("click", () => inspect("main"));
element("pair").addEventListener("submit", async (event) => {
  event.preventDefault();
  const token = element("token").value.trim();
  if (!/^[A-Za-z0-9_-]{43}$/.test(token)) return status("Enter a valid pairing token from HERMES Settings.");
  await chrome.storage.session.set({ token });
  element("token").value = "";
  status("Token saved for this browser session. Stage a capture to verify it.");
});
element("forget").addEventListener("click", async () => {
  await chrome.storage.session.remove("token");
  status("The pairing token was removed from this browser.");
});
element("capture").addEventListener("submit", async (event) => {
  event.preventDefault();
  const { token } = await chrome.storage.session.get("token");
  if (!token) return status("Pair the extension with a token from HERMES Settings.");
  element("send").disabled = true;
  try {
    const response = await fetch(local + "/capture", {
      method: "POST", credentials: "omit", redirect: "error", cache: "no-store",
      headers: { "Content-Type": "application/json", "X-Hermes-Pairing": token },
      body: JSON.stringify({
        source_url: element("page").value, text: element("text").value,
        links: [...element("links").querySelectorAll("input:checked")].map((item) => item.value),
      }),
    });
    if (!response.ok) throw new Error(response.status === 403 ? "The pairing expired. Generate a new token in HERMES." : "HERMES rejected this capture.");
    const result = await response.json();
    status("Staged " + result.opportunities + " for review in Universal Intake.");
  } catch (error) {
    status(error instanceof TypeError ? "The local HERMES app is unavailable." : error.message);
  } finally {
    element("send").disabled = false;
  }
});
chrome.tabs.query({ active: true, currentWindow: true }).then(([tab]) => {
  if (tab?.url?.startsWith("https://")) {
    element("page").value = tab.url;
    element("send").disabled = false;
  }
});
