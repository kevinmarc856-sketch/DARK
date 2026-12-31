/* DARK KEVIN ★ — Front-end de l'interface de conversation.
   Aucune clé API n'existe jamais ici : tout appel IA passe par /api/chat
   côté serveur. */

const messagesArea = document.getElementById("messages-area");
const messageInput = document.getElementById("message-input");
const sendBtn = document.getElementById("send-btn");
const newChatBtn = document.getElementById("new-chat-btn");
const conversationList = document.getElementById("conversation-list");
const logoutBtn = document.getElementById("logout-btn");
const statusDot = document.getElementById("status-dot");
const statusText = document.getElementById("status-text");
const aiWarningBanner = document.getElementById("ai-warning-banner");

let currentConversationId = null;
let isSending = false;

// ---------------------------------------------------------------------
// Statut du moteur IA
// ---------------------------------------------------------------------
async function refreshStatus() {
  try {
    const res = await fetch("/api/status");
    const data = await res.json();
    if (data.ai_configured) {
      statusDot.classList.add("online");
      statusDot.classList.remove("offline");
      statusText.textContent = "Grok actif";
      aiWarningBanner.style.display = "none";
    } else {
      statusDot.classList.add("offline");
      statusDot.classList.remove("online");
      statusText.textContent = "IA non configurée";
      aiWarningBanner.style.display = "block";
    }
  } catch (e) {
    statusText.textContent = "Statut inconnu";
  }
}

// ---------------------------------------------------------------------
// Conversations
// ---------------------------------------------------------------------
async function loadConversations() {
  const res = await fetch("/api/conversations");
  if (res.status === 401) return redirectToLogin();
  const convs = await res.json();
  conversationList.innerHTML = "";
  convs.forEach((c) => {
    const item = document.createElement("div");
    item.className = "conversation-item" + (c.id === currentConversationId ? " active" : "");
    item.innerHTML = `
      <span class="title-text">${escapeHtml(c.title || "Conversation")}</span>
      <button class="del-btn" title="Supprimer">✕</button>
    `;
    item.querySelector(".title-text").addEventListener("click", () => openConversation(c.id));
    item.querySelector(".del-btn").addEventListener("click", async (e) => {
      e.stopPropagation();
      if (!confirm("Supprimer cette conversation ?")) return;
      await fetch(`/api/conversations/${c.id}`, { method: "DELETE" });
      if (currentConversationId === c.id) {
        currentConversationId = null;
        messagesArea.innerHTML = "";
      }
      loadConversations();
    });
    conversationList.appendChild(item);
  });
}

async function openConversation(id) {
  currentConversationId = id;
  const res = await fetch(`/api/conversations/${id}/messages`);
  if (res.status === 401) return redirectToLogin();
  const msgs = await res.json();
  messagesArea.innerHTML = "";
  msgs.forEach((m) => renderMessage(m.role, m.content));
  loadConversations();
  scrollToBottom();
}

newChatBtn.addEventListener("click", async () => {
  const res = await fetch("/api/conversations", { method: "POST" });
  const conv = await res.json();
  currentConversationId = conv.id;
  messagesArea.innerHTML = "";
  loadConversations();
});

// ---------------------------------------------------------------------
// Rendu des messages
// ---------------------------------------------------------------------
function escapeHtml(str) {
  const div = document.createElement("div");
  div.textContent = str;
  return div.innerHTML;
}

function formatContent(raw) {
  // Gère les blocs de code ```lang ... ```
  const escaped = escapeHtml(raw);
  return escaped.replace(/```(\w*)\n([\s\S]*?)```/g, (match, lang, code) => {
    return `<pre class="code-block"><button class="copy-code-btn">Copier</button><code>${code}</code></pre>`;
  });
}

function renderMessage(role, content, { streaming = false } = {}) {
  const row = document.createElement("div");
  row.className = `msg-row ${role}`;

  const wrapper = document.createElement("div");

  if (role === "assistant") {
    const nameTag = document.createElement("div");
    nameTag.className = "assistant-name";
    nameTag.innerHTML = `DARK KEVIN <span class="star">★</span>`;
    wrapper.appendChild(nameTag);
  }

  const bubble = document.createElement("div");
  bubble.className = "msg-bubble";
  bubble.innerHTML = formatContent(content);
  wrapper.appendChild(bubble);

  if (role === "assistant" && !streaming) {
    const actions = document.createElement("div");
    actions.className = "msg-actions";
    const copyBtn = document.createElement("button");
    copyBtn.textContent = "Copier";
    copyBtn.addEventListener("click", () => navigator.clipboard.writeText(content));
    actions.appendChild(copyBtn);
    wrapper.appendChild(actions);
  }

  row.appendChild(wrapper);
  messagesArea.appendChild(row);

  // Boutons "copier" pour chaque bloc de code
  bubble.querySelectorAll(".copy-code-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const code = btn.nextElementSibling.textContent;
      navigator.clipboard.writeText(code);
      btn.textContent = "Copié !";
      setTimeout(() => (btn.textContent = "Copier"), 1500);
    });
  });

  scrollToBottom();
  return bubble;
}

function renderThinkingIndicator() {
  const row = document.createElement("div");
  row.className = "msg-row assistant";
  row.id = "thinking-row";
  row.innerHTML = `
    <div>
      <div class="assistant-name">DARK KEVIN <span class="star">★</span></div>
      <div class="thinking-indicator">
        <span class="thinking-label">Réflexion en cours</span>
        <span class="dot"></span><span class="dot"></span><span class="dot"></span>
      </div>
    </div>
  `;
  messagesArea.appendChild(row);
  scrollToBottom();
}

function removeThinkingIndicator() {
  const el = document.getElementById("thinking-row");
  if (el) el.remove();
}

function scrollToBottom() {
  messagesArea.scrollTop = messagesArea.scrollHeight;
}

// ---------------------------------------------------------------------
// Envoi de message (streaming SSE via fetch)
// ---------------------------------------------------------------------
async function sendMessage() {
  const text = messageInput.value.trim();
  if (!text || isSending) return;

  if (!currentConversationId) {
    const res = await fetch("/api/conversations", { method: "POST" });
    const conv = await res.json();
    currentConversationId = conv.id;
  }

  renderMessage("user", text);
  messageInput.value = "";
  autoGrowTextarea();

  isSending = true;
  sendBtn.disabled = true;
  renderThinkingIndicator();

  let assistantBubble = null;
  let accumulated = "";

  try {
    const res = await fetch("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ conversation_id: currentConversationId, message: text }),
    });

    if (res.status === 401) {
      removeThinkingIndicator();
      return redirectToLogin();
    }
    if (!res.ok || !res.body) {
      removeThinkingIndicator();
      renderMessage("assistant", "Erreur : impossible de contacter DARK KEVIN.");
      return;
    }

    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";

    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });

      const lines = buffer.split("\n\n");
      buffer = lines.pop();

      for (const line of lines) {
        if (!line.startsWith("data:")) continue;
        const jsonStr = line.slice(5).trim();
        if (!jsonStr) continue;
        let evt;
        try { evt = JSON.parse(jsonStr); } catch { continue; }

        if (evt.type === "chunk") {
          if (!assistantBubble) {
            removeThinkingIndicator();
            assistantBubble = renderMessage("assistant", "", { streaming: true });
          }
          accumulated += evt.content;
          assistantBubble.innerHTML = formatContent(accumulated);
          scrollToBottom();
        } else if (evt.type === "error") {
          removeThinkingIndicator();
          renderMessage("assistant", `⚠️ ${evt.message}`);
        } else if (evt.type === "done") {
          removeThinkingIndicator();
          if (assistantBubble) {
            // Re-render final avec actions (copier)
            const finalText = accumulated;
            assistantBubble.closest(".msg-row").remove();
            renderMessage("assistant", finalText);
          }
          loadConversations();
        }
      }
    }
  } catch (err) {
    removeThinkingIndicator();
    renderMessage("assistant", "⚠️ Connexion interrompue avec le serveur.");
  } finally {
    isSending = false;
    sendBtn.disabled = false;
  }
}

sendBtn.addEventListener("click", sendMessage);
messageInput.addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey) {
    e.preventDefault();
    sendMessage();
  }
});
function autoGrowTextarea() {
  messageInput.style.height = "auto";
  messageInput.style.height = Math.min(messageInput.scrollHeight, 160) + "px";
}
messageInput.addEventListener("input", autoGrowTextarea);

// ---------------------------------------------------------------------
// Déconnexion
// ---------------------------------------------------------------------
logoutBtn.addEventListener("click", async () => {
  await fetch("/api/logout", { method: "POST" });
  redirectToLogin();
});

function redirectToLogin() {
  window.location.href = "/";
}

// ---------------------------------------------------------------------
// Onglets façon Claude (Chats / Projets / Code / Artefacts)
// ---------------------------------------------------------------------
const tabPlaceholder = document.getElementById("tab-placeholder");
const conversationListEl = document.getElementById("conversation-list");
const newChatBtnEl = document.getElementById("new-chat-btn");
const placeholderTexts = {
  projects: "Les projets DARK KEVIN arrivent bientôt.",
  code: "L'espace Code dédié arrive bientôt.",
  artifacts: "Les artefacts DARK KEVIN arrivent bientôt.",
};

document.querySelectorAll(".sidebar-tab").forEach((tab) => {
  tab.addEventListener("click", () => {
    document.querySelectorAll(".sidebar-tab").forEach((t) => t.classList.remove("active"));
    tab.classList.add("active");
    const key = tab.dataset.tab;
    if (key === "chats") {
      conversationListEl.style.display = "block";
      newChatBtnEl.style.display = "block";
      tabPlaceholder.style.display = "none";
    } else {
      conversationListEl.style.display = "none";
      newChatBtnEl.style.display = "none";
      tabPlaceholder.style.display = "block";
      tabPlaceholder.textContent = placeholderTexts[key] || "";
    }
  });
});

// ---------------------------------------------------------------------
// Palier et demande d'upgrade
// ---------------------------------------------------------------------
const tierBadge = document.getElementById("tier-badge");
const upgradeBtn = document.getElementById("upgrade-btn");

upgradeBtn.addEventListener("click", async () => {
  const choice = prompt("Écris \"pro\" pour Dark Pro ou \"promax\" pour Dark Pro Max :");
  if (!choice) return;
  const tier = choice.trim().toLowerCase() === "promax" ? "pro_max" : "pro";
  const res = await fetch("/api/upgrade-request", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ tier }),
  });
  const data = await res.json();
  alert(data.message || "Demande envoyée.");
});

// ---------------------------------------------------------------------
// Initialisation
// ---------------------------------------------------------------------
(async function init() {
  const meRes = await fetch("/api/me");
  const me = await meRes.json();
  if (!me.authenticated) return redirectToLogin();

  if (me.tier_label) {
    tierBadge.textContent = me.tier_label;
    tierBadge.style.display = "inline-flex";
  }

  refreshStatus();
  await loadConversations();
})();
