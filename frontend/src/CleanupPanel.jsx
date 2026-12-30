import React, { useCallback, useEffect, useState } from "react";
import { api, getAccessKey } from "./api.js";

// Minimal data-correction controls. The API already supported
// PATCH /projects/{id} and DELETE /projects/{id}/monitors/{monitor_id}
// (both access-key gated), but the dashboard had no UI for them, so
// wrong production URLs and duplicate monitors could not be fixed
// from the browser. Reads stay public; writes use the key saved in
// Settings (sent by api.js as X-Access-Key).
export default function CleanupPanel() {
  const [open, setOpen] = useState(false);
  const [projects, setProjects] = useState([]);
  const [projectId, setProjectId] = useState("");
  const [monitors, setMonitors] = useState([]);
  const [name, setName] = useState("");
  const [productionUrl, setProductionUrl] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [confirmingId, setConfirmingId] = useState("");
  const hasKey = Boolean(getAccessKey());

  const load = useCallback(async (keepId) => {
    const body = await api.listProjects();
    const list = body.projects || [];
    setProjects(list);
    const id = keepId && list.some((p) => p.id === keepId) ? keepId : list[0]?.id || "";
    setProjectId(id);
    const project = list.find((p) => p.id === id);
    setName(project?.name || "");
    setProductionUrl(project?.production_url || "");
    if (id) {
      const m = await api.listMonitors(id);
      setMonitors(m.monitors || []);
    } else {
      setMonitors([]);
    }
  }, []);

  useEffect(() => {
    if (open) load(projectId).catch((err) => setError(err.message));
    // Load once when the panel is opened; project switches reload below.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);

  async function selectProject(id) {
    setError(""); setNotice(""); setConfirmingId("");
    try { await load(id); } catch (err) { setError(err.message); }
  }

  async function run(action, success) {
    if (busy) return;
    setBusy(true); setError(""); setNotice("");
    try {
      await action();
      setConfirmingId("");
      await load(projectId);
      setNotice(success);
    } catch (err) {
      setError(err.status === 401
        ? "Access key missing or wrong. Save the correct key in Settings, then retry."
        : err.message);
    } finally { setBusy(false); }
  }

  const project = projects.find((p) => p.id === projectId);

  return (
    <details className="cleanup-panel" open={open}
      onToggle={(e) => setOpen(e.currentTarget.open)}>
      <summary>Edit project / delete monitors</summary>
      <div className="cleanup-body">
        {!hasKey && (
          <p className="cleanup-warn">
            No access key saved in this browser. Save it in Settings first —
            edits and deletes will be rejected without it.
          </p>
        )}
        {error && <p className="cleanup-error" role="alert">{error}</p>}
        {notice && (
          <p className="cleanup-ok" role="status">{notice}{" "}
            <button type="button" className="cleanup-link"
              onClick={() => window.location.reload()}>
              Reload dashboard to see it everywhere
            </button>
          </p>
        )}
        <label className="cleanup-field">Project
          <select value={projectId} disabled={busy || projects.length === 0}
            onChange={(e) => selectProject(e.target.value)}>
            {projects.map((p) => (
              <option key={p.id} value={p.id}>{p.name}</option>
            ))}
          </select>
        </label>
        {project && (
          <>
            <form className="cleanup-form" onSubmit={(e) => {
              e.preventDefault();
              run(() => api.updateProject(projectId, {
                name: name.trim(), production_url: productionUrl.trim(),
              }), "Project updated.");
            }}>
              <label className="cleanup-field">Name
                <input value={name} required maxLength={200}
                  onChange={(e) => setName(e.target.value)} />
              </label>
              <label className="cleanup-field">Production URL
                <input value={productionUrl} required type="url" maxLength={500}
                  placeholder="https://example.vercel.app"
                  onChange={(e) => setProductionUrl(e.target.value)} />
              </label>
              <button type="submit" className="cleanup-primary" disabled={busy}>
                {busy ? "Working…" : "Save project changes"}
              </button>
            </form>
            <h3 className="cleanup-heading">Monitors ({monitors.length})</h3>
            {monitors.length === 0
              ? <p className="cleanup-muted">No monitors on this project.</p>
              : (
                <ul className="cleanup-rows">
                  {monitors.map((m) => (
                    <li key={m.id}>
                      <span><strong>{m.name}</strong>{" "}
                        <span className="cleanup-muted">{m.url}</span></span>
                      {confirmingId === m.id ? (
                        <span className="cleanup-confirm" role="group"
                          aria-label={`Confirm deleting monitor ${m.name}`}>
                          <span>Delete this monitor? Its checks and incidents
                            are deleted too. This cannot be undone.</span>
                          <button type="button" className="cleanup-danger"
                            disabled={busy} autoFocus
                            onClick={() => run(
                              () => api.deleteMonitor(projectId, m.id),
                              `Monitor "${m.name}" deleted.`)}>
                            {busy ? "Deleting…" : "Confirm delete"}
                          </button>
                          <button type="button" className="cleanup-cancel"
                            disabled={busy}
                            onClick={() => setConfirmingId("")}>
                            Cancel
                          </button>
                        </span>
                      ) : (
                        <button type="button" className="cleanup-danger"
                          disabled={busy}
                          aria-label={`Delete monitor ${m.name}`}
                          onClick={() => { setError(""); setNotice(""); setConfirmingId(m.id); }}>
                          Delete
                        </button>
                      )}
                    </li>
                  ))}
                </ul>
              )}
          </>
        )}
      </div>
    </details>
  );
}
