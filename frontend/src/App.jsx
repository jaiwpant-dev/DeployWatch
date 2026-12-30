import { useCallback, useEffect, useState } from "react";
import { accessKey, api, saveAccessKey } from "./api.js";
import EngineMapPage from "./EngineMapPage.jsx";
import DeploymentChart from "./DeploymentChart.jsx";
import InvestigationPanel from "./InvestigationPanel.jsx";

// DeployWatch shell: dashboard (project list, health, deployment
// timeline chart above the deployments list, monitors, incidents, and
// the investigation panel an incident opens) plus the Code map view
// (CodeSense engine flowchart). `highlightedPaths` (from an
// investigation's changed files) and `selectedDeployment` (from the
// chart's onSelectDeployment) are the state seams FlowMap consumes.
// Nothing here is a placeholder button.

function fmtTime(value) {
  if (!value) return "—";
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString();
}
function fmtMs(value) { return value == null ? "—" : `${value} ms`; }
function fmtPct(value) { return value == null ? "no data" : `${value}%`; }
function shortSha(sha) { return sha ? sha.slice(0, 7) : "—"; }

function StateBadge({ state }) {
  return <span className={`badge badge-${state || "unknown"}`}>{state || "unknown"}</span>;
}
function SmokeBadge({ status }) {
  const label = { passed: "smoke passed", failed: "smoke failed", pending: "smoke pending" }[status] || status;
  return <span className={`badge badge-smoke-${status}`}>{label}</span>;
}

function Dashboard() {
  const [projects, setProjects] = useState(null);
  const [selectedId, setSelectedId] = useState(null);
  const [detail, setDetail] = useState(null);
  const [monitors, setMonitors] = useState([]);
  const [incidents, setIncidents] = useState([]);
  const [deployments, setDeployments] = useState([]);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const [selectedIncidentId, setSelectedIncidentId] = useState(null);
  const [highlightedPaths, setHighlightedPaths] = useState([]);
  const [selectedDeployment, setSelectedDeployment] = useState(null);
  const [keyInput, setKeyInput] = useState(accessKey());
  const [notice, setNotice] = useState("");

  const loadProjects = useCallback(async (keepSelection = true) => {
    const body = await api.listProjects();
    setProjects(body.projects);
    setSelectedId((current) => {
      if (keepSelection && current && body.projects.some((p) => p.id === current)) return current;
      return body.projects[0]?.id || null;
    });
  }, []);

  const loadDetail = useCallback(async (projectId) => {
    if (!projectId) {
      setDetail(null); setMonitors([]); setIncidents([]); setDeployments([]);
      return;
    }
    const [project, monitorBody, incidentBody, deploymentBody] = await Promise.all([
      api.getProject(projectId),
      api.listMonitors(projectId),
      api.listIncidents(projectId),
      api.listDeployments(projectId),
    ]);
    setDetail(project);
    setMonitors(monitorBody.monitors);
    setIncidents(incidentBody.incidents);
    setDeployments(deploymentBody.deployments);
  }, []);

  const refresh = useCallback(async () => {
    setError("");
    try { await loadProjects(); }
    catch (err) { setError(err.message); setProjects([]); }
    finally { setLoading(false); }
  }, [loadProjects]);

  useEffect(() => { refresh(); }, [refresh]);
  useEffect(() => {
    // A new project means a clean slate for incident/deployment picks.
    setSelectedIncidentId(null);
    setHighlightedPaths([]);
    setSelectedDeployment(null);
    if (selectedId) loadDetail(selectedId).catch((err) => setError(err.message));
  }, [selectedId, loadDetail]);

  const selectedIncident = incidents.find((i) => i.id === selectedIncidentId) || null;

  async function act(action, successMessage) {
    setError(""); setNotice("");
    try {
      await action();
      await loadProjects();
      if (selectedId) await loadDetail(selectedId);
      setNotice(successMessage);
    } catch (err) { setError(err.message); }
  }

  const health = detail?.health;

  return (
    <div className="layout">
      <aside className="sidebar">
        <div className="brand">
          <span className="brand-mark" aria-hidden="true" />
          <div>
            <h1>DeployWatch</h1>
            <p>Deployment monitoring with codebase-aware failure investigation.</p>
          </div>
        </div>
        <div className="sidebar-head">
          <h2>Projects</h2>
          <button type="button" className="ghost" onClick={refresh}>Refresh</button>
        </div>
        {loading && <p className="muted">Loading projects…</p>}
        {!loading && projects?.length === 0 && (
          <p className="muted">No projects yet. Add the first one below — name, GitHub repository, and production URL.</p>
        )}
        <ul className="project-list">
          {(projects || []).map((project) => (
            <li key={project.id}>
              <button type="button"
                className={project.id === selectedId ? "project active" : "project"}
                onClick={() => setSelectedId(project.id)}>
                <span className="project-name">{project.name}</span>
                <span className="project-meta">{project.github_owner}/{project.github_repo}</span>
                <StateBadge state={project.health?.state} />
              </button>
            </li>
          ))}
        </ul>

        <form className="card form" onSubmit={(event) => {
          event.preventDefault();
          const form = event.currentTarget;
          const data = new FormData(form);
          act(async () => {
            const created = await api.createProject({
              name: data.get("name"),
              github_url: data.get("github_url"),
              production_url: data.get("production_url"),
            });
            setSelectedId(created.id);
            form.reset();
          }, "Project created.");
        }}>
          <h3>Add project</h3>
          <label>Name<input name="name" required placeholder="Land Record Demo" /></label>
          <label>GitHub repository URL
            <input name="github_url" required placeholder="https://github.com/owner/repo" /></label>
          <label>Production URL
            <input name="production_url" required placeholder="https://example.onrender.com" /></label>
          <button type="submit">Create project</button>
          <p className="muted small">Repository import is synchronous and can take tens of seconds for large repositories.</p>
        </form>

        <form className="card form" onSubmit={(event) => {
          event.preventDefault();
          saveAccessKey(keyInput.trim());
          setNotice(keyInput.trim() ? "Access key saved on this device." : "Access key cleared.");
        }}>
          <h3>Write access key</h3>
          <label>X-Access-Key (only if the API requires one)
            <input type="password" value={keyInput} autoComplete="off"
              onChange={(event) => setKeyInput(event.target.value)}
              placeholder="Stored locally, never sent on reads" /></label>
          <button type="submit" className="ghost">Save key</button>
        </form>
        <p className="muted small">API: {api.base}</p>
      </aside>

      <main className="content">
        {error && <div className="banner banner-error">{error}</div>}
        {notice && <div className="banner banner-ok">{notice}</div>}
        {!detail && !loading && (
          <section className="card empty">
            <h2>No project selected</h2>
            <p className="muted">Create a project to watch its production URL, record deployments, and see smoke-check results after each one.</p>
          </section>
        )}
        {detail && (
          <>
            <header className="detail-head">
              <div>
                <h2>{detail.name}</h2>
                <p className="muted">{detail.github_owner}/{detail.github_repo} ·{" "}
                  <a href={detail.production_url} target="_blank" rel="noreferrer">{detail.production_url}</a>
                </p>
              </div>
              <StateBadge state={health?.state} />
            </header>

            <section className="kpis" aria-label="Project health">
              <div className="card kpi"><span>Uptime 24h</span><strong>{fmtPct(health?.uptime_24h)}</strong></div>
              <div className="card kpi"><span>Uptime 7d</span><strong>{fmtPct(health?.uptime_7d)}</strong></div>
              <div className="card kpi"><span>Latency median / p95</span>
                <strong>{fmtMs(health?.latency_median_ms)} / {fmtMs(health?.latency_p95_ms)}</strong>
                <small>Cold starts excluded from the band</small></div>
              <div className="card kpi"><span>Open incidents</span><strong>{health?.open_incidents ?? 0}</strong></div>
              <div className="card kpi"><span>Latest deployment</span>
                <strong>{shortSha(detail.latest_deployment?.commit_sha)}</strong>
                <small>{fmtTime(detail.latest_deployment?.deployed_at)}</small></div>
            </section>

            <DeploymentChart projectId={detail.id} onSelectDeployment={setSelectedDeployment} />
            {selectedDeployment?.changed_files?.length > 0 && (
              <p className="muted small">
                {selectedDeployment.changed_files.length} changed files on the selected
                deployment will highlight on the code map once it is connected.
              </p>
            )}

            <section className="card">
              <div className="section-head"><h3>Monitors</h3><span className="muted small">{monitors.length} configured · checked every 5 minutes</span></div>
              {monitors.length === 0 && (
                <p className="muted">No monitors yet. Add one below — smoke checks need at least one monitor to verify a deployment.</p>
              )}
              <ul className="rows">
                {monitors.map((monitor) => (
                  <li key={monitor.id}>
                    <div>
                      <strong>{monitor.name}</strong>
                      <span className="muted"> {monitor.url}</span>
                      <div className="muted small">
                        Expected {monitor.expected_status}
                        {monitor.keyword ? ` · keyword “${monitor.keyword}”` : ""}
                        {" "}· last checked {fmtTime(monitor.last_checked_at)}
                      </div>
                    </div>
                    <StateBadge state={monitor.current_state} />
                  </li>
                ))}
              </ul>
              <form className="form inline-form" onSubmit={(event) => {
                event.preventDefault();
                const form = event.currentTarget;
                const data = new FormData(form);
                act(async () => {
                  await api.createMonitor(detail.id, {
                    name: data.get("name"), url: data.get("url"),
                    expected_status: Number(data.get("expected_status") || 200),
                    keyword: data.get("keyword") || null,
                  });
                  form.reset();
                }, "Monitor added.");
              }}>
                <input name="name" required placeholder="Monitor name" />
                <input name="url" required placeholder="https://example.onrender.com/health" />
                <input name="expected_status" type="number" defaultValue={200} min={100} max={599} />
                <input name="keyword" placeholder="Keyword (optional)" />
                <button type="submit">Add monitor</button>
              </form>
            </section>

            <section className="card">
              <div className="section-head"><h3>Deployments</h3><span className="muted small">{deployments.length} recorded</span></div>
              <p className="muted small">Smoke checks wait for the deployment to go live, then retry a bounded number of times. A failed smoke check is definite; an incident after a deployment is only suspected.</p>
              {deployments.length === 0 && (
                <p className="muted">No deployments recorded yet. Record the latest commit below, or connect the GitHub webhook so pushes record themselves.</p>
              )}
              <ol className="timeline">
                {deployments.map((deployment) => (
                  <li key={deployment.id}>
                    <span className={`node node-${deployment.smoke_status}`} aria-hidden="true" />
                    <div className="timeline-body">
                      <div className="timeline-title">
                        <code>{shortSha(deployment.commit_sha)}</code>
                        <span className="muted">{deployment.branch || "—"} · {deployment.source} · {fmtTime(deployment.deployed_at)}</span>
                        <SmokeBadge status={deployment.smoke_status} />
                      </div>
                      {(deployment.message || deployment.note) && (
                        <p className="muted">{deployment.message || deployment.note}</p>
                      )}
                      <p className="muted small">
                        Previous {shortSha(deployment.previous_sha)}
                        {deployment.smoke_attempts
                          ? ` · smoke attempts ${deployment.smoke_attempts}, checked ${fmtTime(deployment.smoke_checked_at)}`
                          : " · smoke check has not run yet"}
                      </p>
                      {deployment.smoke_checks?.length > 0 && (
                        <ul className="smoke-list">
                          {deployment.smoke_checks.map((check) => (
                            <li key={check.monitor_id}>
                              {check.ok ? "Passed" : "Failed"} · status {check.status_code ?? "—"} · {fmtMs(check.latency_ms)}
                              {check.prev_latency_ms != null ? ` (previously ${fmtMs(check.prev_latency_ms)})` : ""}
                              {check.cold_start ? " · cold start" : ""}
                              {check.error_type ? ` · ${check.error_type}` : ""}
                            </li>
                          ))}
                        </ul>
                      )}
                    </div>
                  </li>
                ))}
              </ol>
              <form className="form inline-form" onSubmit={(event) => {
                event.preventDefault();
                const form = event.currentTarget;
                const data = new FormData(form);
                act(async () => {
                  await api.recordDeployment(detail.id, {
                    commit_sha: data.get("commit_sha"),
                    branch: data.get("branch") || null,
                    note: data.get("note") || null,
                  });
                  form.reset();
                }, "Deployment recorded. Smoke check scheduled — refresh shortly for the result.");
              }}>
                <input name="commit_sha" required placeholder="Commit SHA" />
                <input name="branch" placeholder="Branch (optional)" />
                <input name="note" placeholder="Note (optional)" />
                <button type="submit">Record deployment</button>
              </form>
            </section>

            <section className="card">
              <div className="section-head">
                <h3>Incidents</h3>
                <span className="muted small">
                  {incidents.length === 0
                    ? "None recorded"
                    : `${incidents.filter((i) => !i.closed_at).length} open · ${incidents.length} total`}
                </span>
              </div>
              {incidents.length === 0 && (
                <p className="muted">
                  No incidents recorded. An incident opens after two consecutive failed
                  checks and closes after two consecutive successes.
                </p>
              )}
              <ul className="rows">
                {incidents.map((incident) => (
                  <li key={incident.id} className="incident-row">
                    <button type="button"
                      className={incident.id === selectedIncidentId ? "incident active" : "incident"}
                      aria-expanded={incident.id === selectedIncidentId}
                      onClick={() => setSelectedIncidentId(
                        incident.id === selectedIncidentId ? null : incident.id,
                      )}>
                      <span>
                        <strong>{incident.closed_at ? "Closed" : "Open"} incident</strong>
                        <span className="muted small incident-meta">
                          Opened {fmtTime(incident.opened_at)}
                          {incident.closed_at ? ` · closed ${fmtTime(incident.closed_at)}` : ""}
                          {incident.suspected_deployment_id
                            ? " · a recent deployment is suspected (not blamed)"
                            : " · no suspected deployment"}
                        </span>
                      </span>
                      <span className="incident-side">
                        <StateBadge state={incident.closed_at ? "up" : "down"} />
                        <span className="muted small">
                          {incident.id === selectedIncidentId ? "Hide investigation" : "Investigate"}
                        </span>
                      </span>
                    </button>
                  </li>
                ))}
              </ul>
              {selectedIncident && (
                <InvestigationPanel
                  incident={selectedIncident}
                  deployments={deployments}
                  onHighlightPaths={setHighlightedPaths}
                  onClose={() => setSelectedIncidentId(null)}
                />
              )}
              {!selectedIncident && incidents.length > 0 && (
                <p className="muted small">
                  Select an incident to see its failure investigation: suspected
                  deployment, changed files, affected modules, and cited evidence.
                </p>
              )}
              {/* FlowMap seam: at engine merge, highlightedPaths (changed
                  files from the investigation) and selectedDeployment
                  (chart node) feed the flowchart map below the chart. */}
              {highlightedPaths.length > 0 && (
                <p className="muted small">
                  {highlightedPaths.length} changed file{highlightedPaths.length === 1 ? "" : "s"} ready
                  to highlight on the code map once it is connected.
                </p>
              )}
            </section>
          </>
        )}
      </main>
    </div>
  );
}

export default function App() {
  const [view, setView] = useState("dashboard");
  return (
    <>
      <nav className="view-nav" aria-label="Primary">
        <button
          type="button"
          className={view === "dashboard" ? "view-tab active" : "view-tab"}
          onClick={() => setView("dashboard")}
        >
          Dashboard
        </button>
        <button
          type="button"
          className={view === "code-map" ? "view-tab active" : "view-tab"}
          onClick={() => setView("code-map")}
        >
          Code map
        </button>
      </nav>
      {view === "dashboard" ? (
        <Dashboard />
      ) : (
        <main className="page">
          <h1>Code map</h1>
          <p className="tagline">
            Import a public GitHub repository and see its flowchart
            dependency map, powered by the CodeSense engine.
          </p>
          <EngineMapPage />
        </main>
      )}
    </>
  );
}
