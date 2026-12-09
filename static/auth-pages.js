const authForm = document.getElementById("authForm");
const authStatus = document.getElementById("authStatus");
const authSubmit = document.getElementById("authSubmit");
const authMode = authForm.dataset.mode;

function setAuthStatus(message, type = "") {
  authStatus.textContent = message;
  authStatus.className = `status ${type}`;
}

if (authMode === "login" && new URLSearchParams(window.location.search).has("registered")) {
  setAuthStatus("Account created. Sign in to continue.", "ok");
}

authForm.addEventListener("submit", async event => {
  event.preventDefault();
  const email = document.getElementById("email").value.trim();
  const password = document.getElementById("password").value;
  const confirmPassword = document.getElementById("confirmPassword")?.value;
  if (authMode === "register" && password !== confirmPassword) {
    setAuthStatus("The passwords do not match.", "error");
    return;
  }

  authSubmit.disabled = true;
  setAuthStatus(authMode === "login" ? "Signing in…" : "Creating your account…");
  try {
    const response = await appFetch(`/auth/${authMode}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ email, password }),
    });
    const data = await response.json().catch(() => null);
    if (!response.ok) {
      const detail = typeof data?.detail === "string" ? data.detail : "The request could not be completed.";
      setAuthStatus(detail, "error");
      return;
    }
    if (authMode === "register") {
      window.location.assign("/login?registered=1");
    } else {
      window.location.assign("/");
    }
  } catch (error) {
    setAuthStatus(error.message || "Could not reach the server. Please try again.", "error");
  } finally {
    authSubmit.disabled = false;
  }
});
