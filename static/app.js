const chatForm = document.getElementById("chatForm");
const questionInput = document.getElementById("questionInput");
const sendBtn = document.getElementById("sendButton");
const chatScope = document.getElementById("chatScope");
const scopeStatus = document.getElementById("scopeStatus");
const summarizeBtn = document.getElementById("summarizeButton");
const issuesBtn = document.getElementById("issuesButton");
const messagesEl = document.getElementById("chatMessages");

let documents = [];
let preferredScope = null;
let pollTimer = null;
let chatPending = false;
let documentPending = false;

function errorText(data) {
  if (!data || !data.detail) return "Something went wrong";
  if (typeof data.detail === "string") return data.detail;
  return data.detail.map(item => item.msg || item).join(", ");
}

chatScope.addEventListener("change", () => {
  preferredScope = chatScope.value;
  updateScopeStatus();
  activateSelectedDocument();
});
summarizeBtn.addEventListener("click", summarizeSelectedDocument);
issuesBtn.addEventListener("click", reviewSelectedDocument);

function syncChatAvailability() {
  const selectedOption = chatScope.selectedOptions[0];
  const unavailable = chatPending || documentPending || chatScope.disabled || !chatScope.value || Boolean(selectedOption?.disabled);
  sendBtn.disabled = unavailable;
  summarizeBtn.disabled = unavailable;
  issuesBtn.disabled = unavailable;
}

async function loadDocuments() {
  try {
    const response = await appFetch("/documents", { cache: "no-store" });
    if (!response.ok) throw new Error("Could not load documents");
    documents = await response.json();
    renderScopeOptions();
    clearTimeout(pollTimer);
    if (documents.some(doc => doc.status === "processing")) {
      pollTimer = setTimeout(loadDocuments, 2000);
    }
  } catch {
    scopeStatus.textContent = "Could not load uploaded documents. Check that the backend is running.";
    chatScope.disabled = true;
    syncChatAvailability();
  }
}

function renderScopeOptions() {
  const readyDocuments = documents.filter(doc => doc.status === "ready");
  if (preferredScope === null) {
    preferredScope = documents.find(doc => doc.active)?.id
      || readyDocuments[0]?.id
      || documents.find(doc => doc.status === "processing")?.id
      || "";
  }
  let preferredDocument = documents.find(doc => doc.id === preferredScope);
  if (preferredDocument?.status === "failed") {
    preferredScope = documents.find(doc => doc.active && doc.status === "ready")?.id
      || readyDocuments[0]?.id
      || "";
    preferredDocument = documents.find(doc => doc.id === preferredScope);
  }

  chatScope.replaceChildren();
  if (preferredDocument?.status === "processing") {
    const pendingOption = document.createElement("option");
    pendingOption.value = preferredDocument.id;
    pendingOption.textContent = `${preferredDocument.name} (processing; please wait)`;
    pendingOption.disabled = true;
    chatScope.appendChild(pendingOption);
  }

  for (const doc of readyDocuments) {
    const option = document.createElement("option");
    option.value = doc.id;
    option.textContent = `${doc.name}${doc.active ? " (active)" : ""}`;
    chatScope.appendChild(option);
  }

  if (!preferredScope) {
    const placeholder = document.createElement("option");
    placeholder.value = "";
    placeholder.textContent = documents.length ? "No ready PDFs" : "Upload a PDF to begin";
    chatScope.appendChild(placeholder);
  }
  chatScope.disabled = !preferredScope;
  chatScope.value = preferredScope;
  updateScopeStatus();
  syncChatAvailability();
  if (preferredDocument?.status === "ready" && !preferredDocument.active) {
    activateSelectedDocument();
  }
}

function updateScopeStatus() {
  const doc = documents.find(item => item.id === chatScope.value);
  if (!doc) {
    scopeStatus.textContent = "Upload a PDF or choose a previously uploaded ready PDF.";
  } else if (doc.status === "processing") {
    scopeStatus.textContent = "The selected PDF is being indexed. Q&A and summary will be available when it is ready.";
  } else if (documentPending) {
    scopeStatus.textContent = `Preparing ${doc.name} as the only PDF in the search index…`;
  } else {
    scopeStatus.textContent = `Q&A and summary use only ${doc.name}.`;
  }
}

async function activateSelectedDocument() {
  const documentId = chatScope.value;
  const doc = documents.find(item => item.id === documentId);
  if (!doc || doc.status !== "ready") {
    syncChatAvailability();
    return;
  }
  if (doc.active) {
    updateScopeStatus();
    syncChatAvailability();
    return;
  }

  documentPending = true;
  chatScope.disabled = true;
  updateScopeStatus();
  syncChatAvailability();
  try {
    const response = await appFetch(`/documents/${encodeURIComponent(documentId)}/select`, {
      method: "POST",
      cache: "no-store",
    });
    const data = await response.json().catch(() => null);
    if (!response.ok) throw new Error(errorText(data));
    documents = documents.map(item => ({ ...item, active: item.id === documentId }));
    renderScopeOptions();
    scopeStatus.textContent = `${data.document_name} is selected. It is the only PDF in the search index.`;
  } catch (error) {
    scopeStatus.textContent = error.message || "Could not select this PDF.";
    chatScope.disabled = false;
  } finally {
    documentPending = false;
    syncChatAvailability();
  }
}

async function summarizeSelectedDocument() {
  const documentId = chatScope.value;
  if (!documentId || summarizeBtn.disabled) return;
  window.location.assign(`/summary?document_id=${encodeURIComponent(documentId)}`);
}

async function reviewSelectedDocument() {
  const documentId = chatScope.value;
  if (!documentId || issuesBtn.disabled) return;
  window.location.assign(`/potential-issues?document_id=${encodeURIComponent(documentId)}`);
}

function addMessage(text, kind, formatted = false, sources = []) {
  const message = document.createElement("div");
  message.className = `message ${kind}`;
  const body = document.createElement(formatted ? "div" : "p");
  if (formatted) {
    body.className = "formatted-answer";
    renderAssistantAnswer(body, text, sources);
  } else {
    body.textContent = text;
  }
  message.appendChild(body);
  messagesEl.appendChild(message);
  messagesEl.scrollTop = messagesEl.scrollHeight;
  return message;
}

chatForm.addEventListener("submit", async event => {
  event.preventDefault();
  const question = questionInput.value.trim();
  if (!question) return;
  if (sendBtn.disabled) return;
  const selectedScope = chatScope.value;
  const selectedName = documents.find(doc => doc.id === selectedScope)?.name;
  addMessage(question, "user-message");
  questionInput.value = "";
  chatPending = true;
  sendBtn.disabled = true;
  const pendingText = `Searching ${selectedName || "the selected document"}…`;
  const pending = addMessage(pendingText, "assistant-message pending");
  try {
    const response = await appFetch("/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        question,
        document_id: selectedScope,
      }),
    });
    const data = await response.json().catch(() => null);
    pending.remove();
    if (!response.ok) {
      addMessage(errorText(data), "assistant-message error-message");
      return;
    }
    const answer = addMessage(data.answer, "assistant-message", true, data.sources || []);
    if (data.sources?.length) {
      const disclosure = document.createElement("details");
      disclosure.className = "source-disclosure";
      const disclosureLabel = document.createElement("summary");
      disclosureLabel.textContent = `View sources (${data.sources.length})`;
      const sourceList = document.createElement("ul");
      sourceList.className = "sources";
      for (const source of data.sources) {
        const item = document.createElement("li");
        const reference = document.createElement("span");
        reference.className = "source-reference";
        reference.textContent = `[${source.citation}]`;
        const metadata = document.createElement("span");
        metadata.className = "source-metadata";
        metadata.textContent = `${source.document_name}, page ${source.page} (${source.content_type || "text"})`;
        const excerpt = document.createElement("blockquote");
        excerpt.textContent = source.excerpt;
        item.append(reference, metadata, excerpt);
        sourceList.appendChild(item);
      }
      disclosure.append(disclosureLabel, sourceList);
      answer.appendChild(disclosure);
      messagesEl.scrollTop = messagesEl.scrollHeight;
    }
  } catch {
    pending.remove();
    addMessage("Could not reach the answer service. Check that the backend is running.", "assistant-message error-message");
  } finally {
    chatPending = false;
    syncChatAvailability();
    questionInput.focus();
  }
});

loadDocuments();

