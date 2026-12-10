const params = new URLSearchParams(window.location.search);
const documentId = params.get("document_id");
const title = document.getElementById("summaryTitle");
const status = document.getElementById("summaryStatus");
const output = document.getElementById("summaryOutput");
const sourcesSection = document.getElementById("summarySourcesSection");
const sourcesLabel = document.getElementById("summarySourcesLabel");
const sourcesList = document.getElementById("summarySources");

function showSourceExcerpts(sources) {
  if (!sources?.length) return;
  for (const source of sources) {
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
    sourcesList.appendChild(item);
  }
  sourcesLabel.textContent = `View sources (${sources.length})`;
  sourcesSection.hidden = false;
}

async function loadSummary() {
  if (!documentId) {
    title.textContent = "No contract selected";
    status.textContent = "Return to the assistant and choose a PDF to summarize.";
    status.className = "status error";
    return;
  }
  try {
    const response = await appFetch(`/documents/${encodeURIComponent(documentId)}/summary`, { method: "POST" });
    const data = await response.json().catch(() => null);
    if (!response.ok) {
      throw new Error(typeof data?.detail === "string" ? data.detail : "Could not summarize this contract.");
    }
    title.textContent = `Summary of ${data.document_name}`;
    status.textContent = "Summary ready.";
    renderAssistantAnswer(output, data.summary, data.sources || []);
    showSourceExcerpts(data.sources || []);
  } catch (error) {
    title.textContent = "Summary unavailable";
    status.textContent = error.message || "Could not reach the summary service. Check that the backend is running.";
    status.className = "status error";
  }
}

loadSummary();
