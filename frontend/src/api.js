// DeployWatch API client. Base URL comes from VITE_API_BASE_URL at build
// time; the local default matches `uvicorn app.main:app` on port 8000.
const BASE = (import.meta.env.VITE_API_BASE_URL || "http://localhost:8000").replace(/\/$/, "");


async function request(path, options = {}) {
  const headers = { "Content-Type": "application/json", ...(options.headers || {}) };
  let response;
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 90000);
  try {
    response = await fetch(`${BASE}${path}`, { ...options, headers, signal: controller.signal });
  } catch (err) {
    if (err?.name === "AbortError") {
      throw new Error("The DeployWatch API took too long to answer (free-tier cold start can take a minute). Please retry.");
    }
    throw new Error(`Cannot reach DeployWatch right now. Please retry.`);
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
  listProjects: () => request("/projects"),
  getProject: (id) => request(`/projects/${id}`),
  listMonitors: (id) => request(`/projects/${id}/monitors`),
  listIncidents: (id) => request(`/projects/${id}/incidents`),
  listDeployments: (id) => request(`/projects/${id}/deployments`),
  listChecks: (monitorId, range) => request(`/monitors/${monitorId}/checks?range=${range}`),
  getTimeline: (id, range) => request(`/projects/${id}/timeline?range=${range}`),
  // Investigation read: latest result, or 404 when none is available yet.
  getInvestigation: (incidentId) => request(`/incidents/${incidentId}/investigation`),
};
