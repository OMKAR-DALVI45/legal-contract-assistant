const fileInput = document.getElementById("fileInput");
const fileName = document.getElementById("fileName");
const statusEl = document.getElementById("uploadStatus");
const uploadButton = document.getElementById("uploadButton");
const MAX_MB = 20;

function setStatus(message, type = "") {
  statusEl.textContent = message;
  statusEl.className = `status ${type}`;
}

fileInput.addEventListener("change", () => {
  fileName.textContent = fileInput.files[0]?.name || "Click to choose a PDF";
  setStatus("");
});

uploadButton.addEventListener("click", async () => {
  const file = fileInput.files[0];
  if (!file) return setStatus("Choose a PDF first.", "error");
  if (!file.name.toLowerCase().endsWith(".pdf")) return setStatus("Only PDF files are allowed.", "error");
  if (file.size > MAX_MB * 1024 * 1024) return setStatus(`File is too large (max ${MAX_MB} MB).`, "error");

  const formData = new FormData();
  formData.append("file", file);
  uploadButton.disabled = true;
  setStatus("Uploading PDF…");
  try {
    const response = await appFetch("/documents", { method: "POST", body: formData });
    const data = await response.json().catch(() => null);
    if (!response.ok) {
      const detail = typeof data?.detail === "string" ? data.detail : "The upload could not be completed.";
      setStatus(detail, "error");
      return;
    }
    fileInput.value = "";
    fileName.textContent = "Click to choose a PDF";
    setStatus(`${data.name} uploaded. Text extraction and indexing are in progress.`, "ok");
  } catch {
    setStatus("Could not reach the server. Check that it is running and try again.", "error");
  } finally {
    uploadButton.disabled = false;
  }
});
