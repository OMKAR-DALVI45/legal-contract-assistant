const documentId = new URLSearchParams(window.location.search).get("document_id");
const roleForm = document.getElementById("issuesForm");
const roleSelect = document.getElementById("userRole");
const reviewButton = document.getElementById("reviewButton");
const documentLabel = document.getElementById("issuesDocument");
const status = document.getElementById("issuesStatus");
const output = document.getElementById("issuesOutput");
const emailSection = document.getElementById("emailIssuesSection");
const gmailStatus = document.getElementById("gmailIssuesStatus");
const gmailConnect = document.getElementById("gmailIssuesConnect");
const emailForm = document.getElementById("emailIssuesForm");
const emailRecipient = document.getElementById("issuesEmailRecipient");
const emailSubject = document.getElementById("issuesEmailSubject");
const emailBody = document.getElementById("issuesEmailBody");
const emailSendButton = document.getElementById("issuesEmailSendButton");
const emailSendStatus = document.getElementById("issuesEmailSendStatus");
let currentSummaryId = null;

async function loadGmailStatus() {
  const returnTo = `${window.location.pathname}${window.location.search.split("&gmail=")[0]}`;
  gmailConnect.href = `/auth/google/start?return_to=${encodeURIComponent(returnTo)}`;
  try {
    const response = await appFetch("/auth/google/status", { cache: "no-store" });
    const data = await response.json();
    if (!response.ok) throw new Error("Could not check Google account connection.");
    gmailStatus.textContent = data.connected ? "Google account connected." : "Connect your Google account to send this review.";
    if (new URLSearchParams(window.location.search).get("gmail") === "denied") {
      gmailStatus.textContent = "Google authorization was cancelled. Connect your account to send this review.";
    }
    gmailConnect.hidden = data.connected;
    emailForm.hidden = !data.connected;
  } catch (error) {
    gmailStatus.className = "status error";
    gmailStatus.textContent = error.message || "Could not check Google account connection.";
  }
}

emailForm.addEventListener("submit", async event => {
  event.preventDefault();
  if (!emailForm.reportValidity()) return;
  const approved = {
    recipient: emailRecipient.value.trim(),
    subject: "Potential Legal Risks Report",
    body: emailBody.value,
  };
  const review = `Send this exact email?\n\nTo: ${approved.recipient}\nSubject: ${approved.subject}\n\n${approved.body}`;
  if (!window.confirm(review)) return;

  emailSendButton.disabled = true;
  emailSendStatus.className = "status";
  emailSendStatus.textContent = "Sending the approved email…";
  try {
    const response = await appFetch("/email/send", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ recipient: approved.recipient, summary_id: currentSummaryId, request_id: crypto.randomUUID() }),
    });
    const data = await response.json().catch(() => null);
    if (!response.ok) throw new Error(typeof data?.detail === "string" ? data.detail : "Could not send this email.");
    emailSendStatus.textContent = `Email sent successfully. Gmail message ID: ${data.message_id}`;
    emailForm.querySelectorAll("input, textarea").forEach(field => { field.disabled = true; });
  } catch (error) {
    emailSendStatus.className = "status error";
    emailSendStatus.textContent = error.message || "Could not send the email. Check Gmail Sent before retrying.";
  } finally {
    emailSendButton.disabled = true;
  }
});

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
    const savedResponse = await appFetch(`/issue-summaries/${encodeURIComponent(data.summary_id)}`, { cache: "no-store" });
    const savedSummary = await savedResponse.json().catch(() => null);
    if (!savedResponse.ok || typeof savedSummary?.summary !== "string") {
      throw new Error(typeof savedSummary?.detail === "string" ? savedSummary.detail : "Could not load the complete saved issue summary for email preview.");
    }
    currentSummaryId = savedSummary.summary_id;
    emailSection.hidden = false;
    emailSubject.value = savedSummary.subject;
    emailBody.value = savedSummary.summary;
    emailBody.style.height = "auto";
    emailBody.style.height = `${emailBody.scrollHeight}px`;
    await loadGmailStatus();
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
