/*
 * DocuChat widget. Add one line to any website:
 *   <script src="https://YOUR-DOCUCHAT-SERVER/widget.js" data-bot="bot_xxxxx" defer></script>
 * Optional: data-color="#16a34a" data-open="true"
 * Everything lives in a Shadow DOM, so the website's CSS can't break it and it can't break the site.
 */
(function () {
  "use strict";
  var script = document.currentScript;
  if (!script || !script.dataset.bot) {
    console.error("DocuChat: add data-bot=\"<bot id>\" to the widget script tag");
    return;
  }
  var BOT = script.dataset.bot;
  var API = new URL(script.src).origin;
  var STORE_KEY = "docuchat:" + BOT;

  var host = document.createElement("div");
  host.id = "docuchat-widget";
  var root = host.attachShadow({ mode: "open" });
  root.innerHTML =
    "<style>" +
    ":host{all:initial}*{box-sizing:border-box;font-family:system-ui,-apple-system,'Segoe UI',Roboto,sans-serif}" +
    ".btn{position:fixed;right:20px;bottom:20px;width:58px;height:58px;border-radius:50%;border:0;cursor:pointer;" +
    "background:var(--c);color:#fff;box-shadow:0 6px 20px rgba(0,0,0,.25);display:flex;align-items:center;justify-content:center;z-index:2147483646;transition:transform .15s}" +
    ".btn:hover{transform:scale(1.06)}.btn svg{width:26px;height:26px}" +
    ".panel{position:fixed;right:20px;bottom:90px;width:370px;max-width:calc(100vw - 24px);height:560px;max-height:calc(100vh - 110px);" +
    "background:#fff;border-radius:16px;box-shadow:0 12px 40px rgba(0,0,0,.22);display:none;flex-direction:column;overflow:hidden;z-index:2147483647;color:#111827}" +
    ".panel.open{display:flex}" +
    ".head{background:var(--c);color:#fff;padding:14px 16px;display:flex;align-items:center;gap:10px}" +
    ".head b{font-size:15px;flex:1}.head small{display:block;font-weight:400;opacity:.85;font-size:12px}" +
    ".x{background:transparent;border:0;color:#fff;font-size:22px;cursor:pointer;line-height:1;padding:2px 6px}" +
    ".msgs{flex:1;overflow-y:auto;padding:14px;background:#f8fafc;display:flex;flex-direction:column;gap:10px}" +
    ".m{max-width:85%;padding:9px 12px;border-radius:14px;font-size:14px;line-height:1.45;white-space:pre-wrap;word-wrap:break-word}" +
    ".bot{background:#fff;border:1px solid #e5e7eb;align-self:flex-start;border-bottom-left-radius:4px}" +
    ".user{background:var(--c);color:#fff;align-self:flex-end;border-bottom-right-radius:4px}" +
    ".err{background:#fef2f2;border:1px solid #fecaca;color:#991b1b;align-self:flex-start}" +
    "sup{font-size:10px;color:var(--c);font-weight:700;cursor:help;margin-left:1px}" +
    ".src{font-size:11px;color:#6b7280;margin-top:6px;white-space:normal}" +
    ".dots span{display:inline-block;width:6px;height:6px;margin:0 2px;border-radius:50%;background:#9ca3af;animation:b 1s infinite}" +
    ".dots span:nth-child(2){animation-delay:.15s}.dots span:nth-child(3){animation-delay:.3s}" +
    "@keyframes b{0%,80%,100%{opacity:.3;transform:translateY(0)}40%{opacity:1;transform:translateY(-3px)}}" +
    "form{display:flex;gap:8px;padding:10px;border-top:1px solid #e5e7eb;background:#fff}" +
    "textarea{flex:1;resize:none;border:1px solid #d1d5db;border-radius:10px;padding:9px 10px;font-size:14px;height:42px;max-height:110px;outline:none;color:#111827}" +
    "textarea:focus{border-color:var(--c)}" +
    ".send{background:var(--c);color:#fff;border:0;border-radius:10px;padding:0 14px;font-size:14px;cursor:pointer}" +
    ".send:disabled{opacity:.5;cursor:default}" +
    ".foot{font-size:10px;color:#9ca3af;text-align:center;padding:0 0 6px;background:#fff}" +
    "</style>" +
    '<button class="btn" aria-label="Open chat"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/></svg></button>' +
    '<div class="panel" role="dialog" aria-label="Chat">' +
    '<div class="head"><b><span class="name">Chat</span><small>Usually answers instantly</small></b><button class="x" aria-label="Close">×</button></div>' +
    '<div class="msgs" aria-live="polite"></div>' +
    '<form><textarea placeholder="Type your question…" aria-label="Your question" maxlength="1000"></textarea><button class="send" type="submit">Send</button></form>' +
    '<div class="foot">AI answers from our documents. Double-check anything important.</div>' +
    "</div>";

  var $ = function (s) { return root.querySelector(s); };
  var panel = $(".panel"), msgs = $(".msgs"), form = $("form"), input = $("textarea"), send = $(".send");
  host.style.setProperty("--c", script.dataset.color || "#2563eb");

  var history = [];
  try { history = JSON.parse(sessionStorage.getItem(STORE_KEY) || "[]"); } catch (e) { history = []; }
  var busy = false, welcomed = false;

  function save() {
    try { sessionStorage.setItem(STORE_KEY, JSON.stringify(history.slice(-20))); } catch (e) {}
  }

  function escapeHtml(s) {
    return s.replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }

  // Safe formatting: escape everything first, then allow **bold** and [n] source markers.
  function render(text, sources) {
    var html = escapeHtml(text).replace(/\*\*([^*]+)\*\*/g, "<b>$1</b>");
    return html.replace(/\[(\d+)\]/g, function (all, n) {
      var s = sources && sources[Number(n) - 1];
      return s ? '<sup title="' + escapeHtml(s.filename) + '">[' + n + "]</sup>" : "";
    });
  }

  function bubble(kind, html) {
    var el = document.createElement("div");
    el.className = "m " + kind;
    el.innerHTML = html;
    msgs.appendChild(el);
    msgs.scrollTop = msgs.scrollHeight;
    return el;
  }

  function sourceLine(el, text, sources) {
    var used = [];
    (text.match(/\[(\d+)\]/g) || []).forEach(function (m) {
      var s = sources[Number(m.slice(1, -1)) - 1];
      if (s && used.indexOf(s.filename) < 0) used.push(s.filename);
    });
    if (used.length) {
      var d = document.createElement("div");
      d.className = "src";
      d.textContent = "Source: " + used.join(", ");
      el.appendChild(d);
    }
  }

  function loadConfig() {
    fetch(API + "/api/bots/" + encodeURIComponent(BOT) + "/public")
      .then(function (r) { if (!r.ok) throw new Error(r.status); return r.json(); })
      .then(function (cfg) {
        $(".name").textContent = cfg.name;
        if (!script.dataset.color) host.style.setProperty("--c", cfg.color);
        if (!welcomed) {
          welcomed = true;
          bubble("bot", escapeHtml(cfg.welcome_message));
          history.forEach(function (t) {
            bubble(t.role === "user" ? "user" : "bot", t.role === "user" ? escapeHtml(t.content) : render(t.content, null));
          });
        }
      })
      .catch(function () { bubble("err", "Chat is unavailable right now."); });
  }

  function open() {
    panel.classList.add("open");
    if (!welcomed) loadConfig();
    setTimeout(function () { input.focus(); }, 50);
  }

  $(".btn").addEventListener("click", function () {
    panel.classList.contains("open") ? panel.classList.remove("open") : open();
  });
  $(".x").addEventListener("click", function () { panel.classList.remove("open"); });
  input.addEventListener("keydown", function (e) {
    if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); form.requestSubmit(); }
  });

  form.addEventListener("submit", function (e) {
    e.preventDefault();
    var q = input.value.trim();
    if (!q || busy) return;
    busy = true; send.disabled = true; input.value = "";
    bubble("user", escapeHtml(q));
    var el = bubble("bot", '<span class="dots"><span></span><span></span><span></span></span>');
    var answer = "", sources = [], failed = false;

    fetch(API + "/api/bots/" + encodeURIComponent(BOT) + "/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ message: q, history: history.slice(-6) }),
    }).then(function (res) {
      if (res.status === 429) throw new Error("You're sending messages too fast. Please wait a minute.");
      if (!res.ok || !res.body) throw new Error("Chat is unavailable right now.");
      var reader = res.body.getReader(), decoder = new TextDecoder(), buf = "";
      function pump() {
        return reader.read().then(function (r) {
          if (r.done) return;
          buf += decoder.decode(r.value, { stream: true });
          var parts = buf.split("\n\n");
          buf = parts.pop();
          parts.forEach(function (block) {
            var ev = "message", data = "";
            block.split("\n").forEach(function (line) {
              if (line.indexOf("event: ") === 0) ev = line.slice(7);
              else if (line.indexOf("data: ") === 0) data += line.slice(6);
            });
            var payload = data ? JSON.parse(data) : null;
            if (ev === "sources") sources = payload;
            else if (ev === "delta") { answer += payload; el.innerHTML = render(answer, sources); }
            else if (ev === "error") { failed = true; el.className = "m err"; el.textContent = payload; }
            msgs.scrollTop = msgs.scrollHeight;
          });
          return pump();
        });
      }
      return pump();
    }).then(function () {
      if (!failed && answer) {
        sourceLine(el, answer, sources);
        history.push({ role: "user", content: q }, { role: "assistant", content: answer });
        save();
      } else if (!failed) {
        el.className = "m err"; el.textContent = "No answer came back. Please try again.";
      }
    }).catch(function (err) {
      el.className = "m err";
      el.textContent = err.message || "Connection problem. Please try again.";
    }).then(function () {
      busy = false; send.disabled = false; input.focus();
    });
  });

  function mount() {
    document.body.appendChild(host);
    if (script.dataset.open === "true") open();
  }
  document.body ? mount() : document.addEventListener("DOMContentLoaded", mount);
})();
