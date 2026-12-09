const form = document.getElementById("compareForm");
const selectA = document.getElementById("documentA");
const selectB = document.getElementById("documentB");
const compareButton = document.getElementById("compareButton");
const statusEl = document.getElementById("compareStatus");
const result = document.getElementById("comparisonResult");
const resultTitle = document.getElementById("resultTitle");
const comparisonText = document.getElementById("comparisonText");
const sourceList = document.getElementById("comparisonSources");

function errorText(data) {
  return typeof data?.detail === "string" ? data.detail : "The comparison could not be completed.";
}

function fillSelect(select, docs, placeholder) {
  select.replaceChildren();
  const prompt = document.createElement("option");
  prompt.value = "";
  prompt.textContent = placeholder;
  select.appendChild(prompt);
  for (const doc of docs) {
    const option = document.createElement("option");
    option.value = doc.id;
    option.textContent = doc.name;
    select.appendChild(option);
  }
  select.disabled = docs.length === 0;
}

async function loadDocuments() {
  try {
    const response = await appFetch("/documents", { cache: "no-store" });
    if (!response.ok) throw new Error("Could not load uploaded documents.");
    const documents = await response.json();
    const ready = documents.filter(doc => doc.status === "ready");
    fillSelect(selectA, ready, ready.length ? "Choose a contract" : "No processed PDFs available");
    fillSelect(selectB, ready, ready.length ? "Choose a contract" : "No processed PDFs available");
    compareButton.disabled = true;
    statusEl.textContent = ready.length < 2
      ? "Upload and process at least two PDFs before comparing."
      : "Select two different processed PDFs.";
    for (const select of [selectA, selectB]) select.addEventListener("change", updateButton);
  } catch (error) {
    statusEl.className = "status error";
    statusEl.textContent = error.message || "Could not load uploaded documents.";
  }
}

function updateButton() {
  compareButton.disabled = !selectA.value || !selectB.value || selectA.value === selectB.value;
  statusEl.textContent = selectA.value && selectA.value === selectB.value
    ? "Choose two different PDFs."
    : "Select two different processed PDFs.";
}

form.addEventListener("submit", async event => {
  event.preventDefault();
  if (compareButton.disabled) return;
  compareButton.disabled = true;
  statusEl.className = "status";
  statusEl.textContent = "Comparing contract terms…";
  result.hidden = false;
  comparisonText.className = "pending";
  comparisonText.textContent = "Analyzing the selected documents…";
  sourceList.replaceChildren();
  try {
    const response = await appFetch("/compare", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ document_a_id: selectA.value, document_b_id: selectB.value }),
    });
    const data = await response.json().catch(() => null);
    if (!response.ok) throw new Error(errorText(data));
    resultTitle.textContent = `${data.document_a_name} vs. ${data.document_b_name}`;
    comparisonText.className = "formatted-answer";
    renderAssistantAnswer(comparisonText, data.comparison, []);
    for (const source of data.sources || []) {
      const item = document.createElement("li");
      item.textContent = `[${source.label}${(data.sources.filter(s => s.label === source.label).indexOf(source) + 1)}] ${source.document_name}, page ${source.page} (${source.content_type}): ${source.excerpt}`;
      sourceList.appendChild(item);
    }
    statusEl.textContent = "Comparison complete.";
    result.scrollIntoView({ behavior: "smooth", block: "nearest" });
  } catch (error) {
    comparisonText.className = "error-message";
    comparisonText.textContent = error.message || "Could not complete the comparison.";
    statusEl.className = "status error";
    statusEl.textContent = "Comparison failed.";
  } finally {
    compareButton.disabled = !selectA.value || !selectB.value || selectA.value === selectB.value;
  }
});

loadDocuments();
