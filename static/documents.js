const docList = document.getElementById("docList");
const libraryStatus = document.getElementById("libraryStatus");
let pollTimer = null;

async function deleteDocument(doc, item, button) {
  if (!window.confirm(`Delete “${doc.name}”? This permanently removes the uploaded PDF and its indexed chunks.`)) return;
  button.disabled = true;
  libraryStatus.className = "status";
  libraryStatus.textContent = `Deleting ${doc.name}…`;
  try {
    const response = await appFetch(`/documents/${encodeURIComponent(doc.id)}`, { method: "DELETE" });
    const data = await response.json().catch(() => null);
    if (!response.ok) throw new Error(data?.detail || "Could not delete this document.");
    item.remove();
    libraryStatus.textContent = `${doc.name} was deleted.`;
    if (!docList.querySelector("li[data-document-id]")) {
      const empty = document.createElement("li");
      empty.textContent = "No uploaded documents";
      docList.appendChild(empty);
    }
  } catch (error) {
    button.disabled = false;
    libraryStatus.className = "status error";
    libraryStatus.textContent = error.message || "Could not delete this document.";
  }
}

async function loadDocuments() {
  try {
    const response = await appFetch("/documents", { cache: "no-store" });
    if (!response.ok) throw new Error("Could not load documents");
    const documents = await response.json();
    docList.replaceChildren();
    if (!documents.length) {
      const empty = document.createElement("li");
      empty.textContent = "No uploaded documents";
      docList.appendChild(empty);
      libraryStatus.textContent = "No documents have been uploaded yet.";
    } else {
      for (const doc of documents) {
        const item = document.createElement("li");
        item.dataset.documentId = doc.id;
        const info = document.createElement("span");
        info.textContent = doc.name;
        const status = document.createElement("span");
        status.className = `badge ${doc.status}`;
        status.textContent = doc.status;
        const removeButton = document.createElement("button");
        removeButton.type = "button";
        removeButton.className = "btn btn-danger document-delete";
        removeButton.textContent = "Delete";
        removeButton.setAttribute("aria-label", `Delete ${doc.name}`);
        removeButton.addEventListener("click", () => deleteDocument(doc, item, removeButton));
        item.append(info, status, removeButton);
        docList.appendChild(item);
      }
      libraryStatus.textContent = "Document states refresh automatically while files are processing.";
    }
    clearTimeout(pollTimer);
    if (documents.some(doc => doc.status === "processing")) {
      libraryStatus.textContent = "Some PDFs are still processing. Their status will update automatically.";
      pollTimer = setTimeout(loadDocuments, 2000);
    }
  } catch {
    libraryStatus.textContent = "Could not load documents. Check that the backend is running.";
    libraryStatus.className = "status error";
  }
}

loadDocuments();
