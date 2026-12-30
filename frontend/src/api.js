// DeployWatch API client. Base URL comes from VITE_API_BASE_URL at build
// time; the local default matches `uvicorn app.main:app` on port 8000.
const BASE = (import.meta.env.VITE_API_BASE_URL || "http://localhost:8000").replace(/\/$/, "");

const ACCESS_KEY_STORAGE = "deploywatch-access-key";

export function getAccessKey() {
  try { return localStorage.getItem(ACCESS_KEY_STORAGE) || ""; } catch { return ""; }
}
export function setAccessKey(value) {
  try {
    if (value) localStorage.setItem(ACCESS_KEY_STORAGE, value);
    else localStorage.removeItem(ACCESS_KEY_STORAGE);
  } catch { /* storage unavailable; key simply will not persist */ }
}

async function request(path, options = {}) {
  const headers = { "Content-Type": "application/json", ...(options.headers || {}) };
  const accessKey = getAccessKey();
  if (accessKey) headers["X-Access-Key"] = accessKey;
  let response;
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 90000);
  try {
    response = await fetch(`${BASE}${path}`, { ...options, headers, signal: controller.signal });
  } catch (err) {
    if (err?.name === "AbortError") {
      throw new Error("The DeployWatch API took too long to answer (free-tier cold start can take a minute). Please retry.");
    }
    throw new Error(`Cannot reach the DeployWatch API at ${BASE}. Is the backend running?`);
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

export const api = {
  base: BASE,
  listProjects: () => request("/projects"),
  getProject: (id) => request(`/projects/${id}`),
  createProject: (payload) =>
    request("/projects", { method: "POST", body: JSON.stringify(payload) }),
  // Data-correction writes (access-key gated on the API): fix a
  // project's name/production URL, delete one monitor.
  updateProject: (id, payload) =>
    request(`/projects/${id}`, { method: "PATCH", body: JSON.stringify(payload) }),
  listMonitors: (id) => request(`/projects/${id}/monitors`),
  createMonitor: (id, payload) =>
    request(`/projects/${id}/monitors`, { method: "POST", body: JSON.stringify(payload) }),
  deleteMonitor: (projectId, monitorId) =>
    request(`/projects/${projectId}/monitors/${monitorId}`, { method: "DELETE" }),
  listIncidents: (id) => request(`/projects/${id}/incidents`),
  listDeployments: (id) => request(`/projects/${id}/deployments`),
  getTimeline: (id, range) => request(`/projects/${id}/timeline?range=${range}`),
  recordDeployment: (id, payload) =>
    request(`/projects/${id}/deployments`, { method: "POST", body: JSON.stringify(payload) }),
  // Investigation (frozen contract): GET latest or 404 when none has
  // run yet; POST runs correlation and returns 201. Until the service
  // is wired in both answer 501 investigation_not_available.
  getInvestigation: (incidentId) => request(`/incidents/${incidentId}/investigation`),
  runInvestigation: (incidentId) =>
    request(`/incidents/${incidentId}/investigate`, { method: "POST" }),
};
