let csrfTokenPromise;

async function getCsrfToken() {
  if (!csrfTokenPromise) {
    csrfTokenPromise = fetch("/auth/csrf", { cache: "no-store", credentials: "same-origin" })
      .then(async response => {
        const data = await response.json().catch(() => null);
        if (!response.ok || !data?.csrf_token) throw new Error("Could not start a secure request. Refresh this page.");
        return data.csrf_token;
      })
      .catch(error => {
        csrfTokenPromise = null;
        throw error;
      });
  }
  return csrfTokenPromise;
}

async function appFetch(url, options = {}) {
  const method = (options.method || "GET").toUpperCase();
  const headers = new Headers(options.headers || {});
  if (["POST", "PUT", "PATCH", "DELETE"].includes(method)) {
    headers.set("X-CSRF-Token", await getCsrfToken());
  }
  const response = await fetch(url, {
    ...options,
    headers,
    credentials: "same-origin",
  });
  if (response.status === 401 && !String(url).startsWith("/auth/")) {
    window.location.assign("/login");
  }
  return response;
}

const appNav = document.querySelector(".app-nav");
if (appNav) {
  const logoutButton = document.createElement("button");
  logoutButton.type = "button";
  logoutButton.className = "auth-signout";
  logoutButton.textContent = "Sign out";
  logoutButton.addEventListener("click", async () => {
    logoutButton.disabled = true;
    try {
      const response = await appFetch("/auth/logout", { method: "POST" });
      if (!response.ok) throw new Error("Could not sign out. Please try again.");
      window.location.assign("/login");
    } catch (error) {
      logoutButton.disabled = false;
      logoutButton.title = error.message || "Could not sign out.";
    }
  });
  appNav.appendChild(logoutButton);
}
