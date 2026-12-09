const docList = document.getElementById("docList");
const libraryStatus = document.getElementById("libraryStatus");
let pollTimer = null;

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
        const info = document.createElement("span");
        info.textContent = doc.name;
        const status = document.createElement("span");
        status.className = `badge ${doc.status}`;
        status.textContent = doc.status;
        item.append(info, status);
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
