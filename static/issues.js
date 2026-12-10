const documentId = new URLSearchParams(window.location.search).get("document_id");
const roleForm = document.getElementById("issuesForm");
const roleSelect = document.getElementById("userRole");
const reviewButton = document.getElementById("reviewButton");
const documentLabel = document.getElementById("issuesDocument");
const status = document.getElementById("issuesStatus");
const output = document.getElementById("issuesOutput");

roleForm.addEventListener("submit", async event => {
  event.preventDefault();
  if (!documentId || !roleSelect.value) return;
  reviewButton.disabled = true;
  roleSelect.disabled = true;
  status.className = "status";
  status.textContent = "Reviewing the contract from your perspective…";
  output.replaceChildren();
  try {
    const response = await appFetch(`/documents/${encodeURIComponent(documentId)}/issues`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ user_role: roleSelect.value }),
    });
    const data = await response.json().catch(() => null);
    if (!response.ok) throw new Error(typeof data?.detail === "string" ? data.detail : "Could not review this contract.");
    documentLabel.textContent = `Potential issues in ${data.document_name} for the ${roleSelect.value}.`;
    status.textContent = "Review complete.";
    renderAssistantAnswer(output, data.issues, []);
  } catch (error) {
    status.className = "status error";
    status.textContent = error.message || "Could not reach the issue review service.";
    roleSelect.disabled = false;
    reviewButton.disabled = false;
  }
});

if (!documentId) {
  status.className = "status error";
  status.textContent = "No contract was selected. Return to the assistant and choose a PDF.";
  roleSelect.disabled = true;
  reviewButton.disabled = true;
}
