// DeployWatch API client. Base URL comes from VITE_API_BASE_URL at build
// time; the local default matches `uvicorn app.main:app` on port 8000.
const BASE = (import.meta.env.VITE_API_BASE_URL || "http://localhost:8000").replace(/\/$/, "");

// Account session token. Stored in localStorage so a signed-in user
// stays signed in across reloads on this browser; logout removes it.
// It is only ever sent as a Bearer header to this API, never in a URL.
const TOKEN_KEY = "deploywatch_access_token";

export function getToken() {
  try {
    return window.localStorage.getItem(TOKEN_KEY);
  } catch {
    return null;
  }
}
export function setToken(token) {
  try {
    if (token) window.localStorage.setItem(TOKEN_KEY, token);
    else window.localStorage.removeItem(TOKEN_KEY);
  } catch {
    // Storage unavailable (private mode): session lasts for this page only.
  }
}
export function clearToken() {
  setToken(null);
}

async function request(path, options = {}) {
  const { auth = false, ...fetchOptions } = options;
  const headers = { "Content-Type": "application/json", ...(fetchOptions.headers || {}) };
  // Always send a saved session when present: owner-only project
  // reads use optional auth, while demo reads stay public.
  const token = getToken();
  if (token) headers.Authorization = `Bearer ${token}`;
  let response;
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 90000);
  try {
    response = await fetch(`${BASE}${path}`, { ...fetchOptions, headers, signal: controller.signal });
  } catch (err) {
    if (err?.name === "AbortError") {
      throw new Error("The DeployWatch API took too long to answer (free-tier cold start can take a minute). Please retry.");
    }
    throw new Error("Cannot reach DeployWatch right now. Please retry.");
  } finally {
    clearTimeout(timer);
  }
  const body = await response.json().catch(() => ({}));
  if (!response.ok) {
    // Keep status + contract error code on the error so callers can
    // tell honest states apart (e.g. 501 investigation_not_available
    // vs 404 no investigation yet) without parsing the message.
    const error = new Error(body?.error?.message || `Request failed (${response.status}).`);
    error.status = response.status;
    error.code = body?.error?.code || null;
    throw error;
  }
  return body;
}

const post = (path, payload, options = {}) =>
  request(path, { ...options, method: "POST", body: JSON.stringify(payload) });

export const api = {
  listProjects: () => request("/projects"),
  getProject: (id) => request(`/projects/${id}`),
  listMonitors: (id) => request(`/projects/${id}/monitors`),
  listIncidents: (id) => request(`/projects/${id}/incidents`),
  listDeployments: (id) => request(`/projects/${id}/deployments`),
  listChecks: (monitorId, range) => request(`/monitors/${monitorId}/checks?range=${range}`),
  getTimeline: (id, range) => request(`/projects/${id}/timeline?range=${range}`),
  getChangedFiles: (projectId, deploymentId) => request(`/projects/${projectId}/deployments/${deploymentId}/changed-files`),
  getCommits: (id) => request(`/projects/${id}/commits?limit=10`),
  getCodeMap: (repositoryId) => request(`/engine/repositories/${repositoryId}/map`),
  // Investigation read: latest result, or 404 when none is available yet.
  getInvestigation: (incidentId) => request(`/incidents/${incidentId}/investigation`),
  // Owner-run investigation: the saved bearer token authorises the
  // project owner; demo incidents stay access-key only server-side.
  runInvestigation: (incidentId) => post(`/incidents/${incidentId}/investigate`, {}, { auth: true }),

  // Accounts: register/login return { access_token, user }; the caller
  // stores the token with setToken(). Passwords are sent once over the
  // API connection and never stored in the browser.
  register: (email, password) => post("/auth/register", { email, password }),
  login: (email, password) => post("/auth/login", { email, password }),
  me: () => request("/auth/me", { auth: true }),
  logout: () => request("/auth/logout", { method: "POST", auth: true }),
  listMyProjects: () => request("/me/projects", { auth: true }),
  createMyProject: (name, url, githubUrl) =>
    post("/me/projects", { name, url, ...(githubUrl ? { github_url: githubUrl } : {}) }, { auth: true }),
  connectRepository: (id, githubUrl) => post(`/me/projects/${id}/repository`, { github_url: githubUrl }, { auth: true }),
  updateMyProject: (id, patch) => request(`/me/projects/${id}`, { auth: true, method: "PATCH", body: JSON.stringify(patch) }),
  deleteMyProject: (id) => request(`/me/projects/${id}`, { auth: true, method: "DELETE" }),
  recordMyDeployment: (id, commitSha) =>
    post(`/me/projects/${id}/deployments`, { commit_sha: commitSha }, { auth: true }),
  // One-click GitHub connect (GitHub App): status carries the install
  // URL; after installing, repositories lists what the user granted
  // and connect creates project + monitor in one step. Webhooks then
  // arrive automatically — no secret for the user to copy.
  githubStatus: () => request("/me/github/status", { auth: true }),
  githubRepositories: () => request("/me/github/repositories", { auth: true }),
  githubConnect: (fullName, productionUrl, name) =>
    post("/me/github/connect", { full_name: fullName, production_url: productionUrl, ...(name ? { name } : {}) }, { auth: true }),
  githubDisconnect: () => post("/me/github/disconnect", {}, { auth: true }),
};
