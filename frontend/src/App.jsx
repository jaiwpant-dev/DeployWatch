import { useCallback, useEffect, useMemo, useState } from "react";
import { api, getAccessKey, setAccessKey } from "./api.js";
import EngineMapPage from "./EngineMapPage.jsx";
import DeploymentChart from "./DeploymentChart.jsx";
import InvestigationPanel from "./InvestigationPanel.jsx";

// DeployWatch shell — approved design (both developers): pure black,
// flat, calm professional developer-tool look, thin grey borders,
// white text, green only for healthy status. No glow/gradient/glass.
// Real API data only; health is honest unknown until checks run.

const NAV = [
  ["overview", "Overview", "⌂"],
  ["projects", "Projects", "▦"],
  ["code-maps", "Code Maps", "⑂"],
  ["deployments", "Deployments", "➤"],
  ["issues", "Issues", "◎"],
  ["repository", "Repository", "⑃"],
  ["settings", "Settings", "⚙"],
];

function fmtTime(v) {
  if (!v) return "—";
  const d = new Date(v);
  return Number.isNaN(d.getTime()) ? v : d.toLocaleString();
}
function ago(v) {
  if (!v) return "—";
  const s = (Date.now() - new Date(v).getTime()) / 1000;
  if (s < 60) return "just now";
  if (s < 3600) return `${Math.max(1, Math.round(s / 60))}m ago`;
  if (s < 86400) return `${Math.round(s / 3600)}h ago`;
  return `${Math.round(s / 86400)}d ago`;
}
const shortSha = (s) => (s ? s.slice(0, 7) : "—");
const fmtMs = (v) => (v == null ? "—" : `${v}ms`);
const fmtPct = (v) => (v == null ? "no data" : `${v}%`);

function StateBadge({ state }) {
  return <span className={`badge badge-${state || "unknown"}`}>{state || "unknown"}</span>;
}
function SmokeBadge({ status }) {
  const label = { passed: "smoke passed", failed: "smoke failed", pending: "smoke pending" }[status] || status;
  return <span className={`badge badge-smoke-${status}`}>{label}</span>;
}

function line(points, w, h, max) {
  return points.map((v, i) => `${(i / (points.length - 1)) * w},${h - (v / max) * h}`).join(" ");
}

export default function App() {
  const viewFromHash = () => {
    const slug = window.location.hash.replace(/^#\/?/, "");
    if (!slug) return "overview";
    return NAV.some(([id]) => id === slug) ? slug : "not-found";
  };
  const [view, setViewState] = useState(viewFromHash);
  const setView = useCallback((next) => {
    window.location.hash = next === "overview" ? "/" : `/${next}`;
  }, []);
  useEffect(() => {
    const onHash = () => setViewState(viewFromHash());
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, []);
  const [projects, setProjects] = useState(null);
  const [selectedId, setSelectedId] = useState(null);
  const [detail, setDetail] = useState(null);
  const [monitors, setMonitors] = useState([]);
  const [incidents, setIncidents] = useState([]);
  const [deployments, setDeployments] = useState([]);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [selectedIncidentId, setSelectedIncidentId] = useState(null);
  const [highlightedPaths, setHighlightedPaths] = useState([]);
  const [selectedDeployment, setSelectedDeployment] = useState(null);
  const [query, setQuery] = useState("");

  const loadProjects = useCallback(async () => {
    const body = await api.listProjects();
    setProjects(body.projects);
    setSelectedId((cur) => (cur && body.projects.some((p) => p.id === cur) ? cur : body.projects[0]?.id || null));
  }, []);
  const loadDetail = useCallback(async (id) => {
    if (!id) { setDetail(null); setMonitors([]); setIncidents([]); setDeployments([]); return; }
    const [project, m, i, d] = await Promise.all([
      api.getProject(id), api.listMonitors(id), api.listIncidents(id), api.listDeployments(id),
    ]);
    setDetail(project); setMonitors(m.monitors); setIncidents(i.incidents); setDeployments(d.deployments);
  }, []);
  const refresh = useCallback(async () => {
    setError("");
    try { await loadProjects(); }
    catch (err) { setError(err.message); setProjects([]); }
    finally { setLoading(false); }
  }, [loadProjects]);

  useEffect(() => { refresh(); }, [refresh]);
  useEffect(() => {
    setSelectedIncidentId(null); setHighlightedPaths([]); setSelectedDeployment(null);
    if (selectedId) loadDetail(selectedId).catch((err) => setError(err.message));
  }, [selectedId, loadDetail]);
  useEffect(() => {
    const onKey = (e) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault(); document.getElementById("global-search")?.focus();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  async function act(action, success) {
    if (busy) return;
    setBusy(true);
    setError(""); setNotice("");
    try {
      await action(); await loadProjects();
      if (selectedId) await loadDetail(selectedId);
      setNotice(success);
    } catch (err) { setError(err.message); }
    finally { setBusy(false); }
  }

  const health = detail?.health;
  const openIncidents = incidents.filter((i) => !i.closed_at);
  // Honest state: no regular check has run yet (health unknown / no
  // uptime) is "not checked yet", never "healthy/operational".
  const notCheckedYet = !health || health.state === "unknown" || health.uptime_24h == null;
  const statusLabel = openIncidents.length > 0 ? "Incident Open"
    : notCheckedYet ? "Not checked yet" : "All Systems Operational";
  const selectedIncident = incidents.find((i) => i.id === selectedIncidentId) || null;
  const searchHits = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return [];
    const hits = [];
    (projects || []).forEach((p) => { if (p.name.toLowerCase().includes(q)) hits.push(["Project", p.name, "projects"]); });
    deployments.forEach((d) => { if (d.commit_sha?.toLowerCase().includes(q)) hits.push(["Deployment", shortSha(d.commit_sha), "deployments"]); });
    monitors.forEach((m) => { if (m.name.toLowerCase().includes(q)) hits.push(["Monitor", m.name, "projects"]); });
    return hits.slice(0, 6);
  }, [query, projects, deployments, monitors]);

  const addProjectForm = (
    <form className="card form" onSubmit={(e) => {
      e.preventDefault();
      const form = e.currentTarget; const data = new FormData(form);
      act(async () => {
        const created = await api.createProject({
          name: data.get("name"), github_url: data.get("github_url"), production_url: data.get("production_url"),
        });
        setSelectedId(created.id); form.reset();
      }, "Project created.");
    }}>
      <h3>Add project</h3>
      <label>Name<input name="name" required placeholder="DeployWatch" /></label>
      <label>GitHub repository URL<input name="github_url" required placeholder="https://github.com/owner/repo" /></label>
      <label>Production URL<input name="production_url" required placeholder="https://example.vercel.app" /></label>
      <button type="submit" className="primary" disabled={busy}>{busy ? "Working…" : "Create project"}</button>
      <p className="muted small">Repository import is synchronous and can take tens of seconds.</p>
    </form>
  );

  const monitorSection = detail && (
    <section className="card">
      <div className="card-head"><h3>Monitors</h3><span className="muted small">{monitors.length} configured · last check shown per monitor</span></div>
      {monitors.length === 0 && <p className="muted">No monitors yet. Add one below — smoke checks need at least one monitor.</p>}
      <ul className="rows">
        {monitors.map((m) => (
          <li key={m.id}>
            <div><strong>{m.name}</strong><span className="muted"> {m.url}</span>
              <div className="muted small">Expected {m.expected_status}{m.keyword ? ` · keyword “${m.keyword}”` : ""} · last checked {fmtTime(m.last_checked_at)}</div>
            </div>
            <StateBadge state={m.current_state} />
          </li>
        ))}
      </ul>
      <form className="form inline-form" onSubmit={(e) => {
        e.preventDefault();
        const form = e.currentTarget; const data = new FormData(form);
        act(async () => {
          await api.createMonitor(detail.id, {
            name: data.get("name"), url: data.get("url"),
            expected_status: Number(data.get("expected_status") || 200), keyword: data.get("keyword") || null,
          });
          form.reset();
        }, "Monitor added.");
      }}>
        <label>Monitor name<input name="name" required placeholder="Homepage" /></label>
        <label>URL<input name="url" required type="url" placeholder="https://example.vercel.app/health" /></label>
        <label>Expected status<input name="expected_status" type="number" defaultValue={200} min={100} max={599} /></label>
        <label>Keyword (optional)<input name="keyword" placeholder="ok" /></label>
        <button type="submit" className="primary" disabled={busy}>{busy ? "Working…" : "Add monitor"}</button>
      </form>
    </section>
  );

  const deploymentList = (
    <ol className="timeline">
      {deployments.map((d) => (
        <li key={d.id}>
          <span className={`node node-${d.smoke_status}`} aria-hidden="true" />
          <div className="timeline-body">
            <div className="timeline-title">
              <code>{shortSha(d.commit_sha)}</code>
              <span className="muted">{d.branch || "—"} · {d.source} · {fmtTime(d.deployed_at)}</span>
              <SmokeBadge status={d.smoke_status} />
            </div>
            {(d.message || d.note) && <p className="muted">{d.message || d.note}</p>}
            <p className="muted small">Previous {shortSha(d.previous_sha)}
              {d.smoke_attempts ? ` · smoke attempts ${d.smoke_attempts}, checked ${fmtTime(d.smoke_checked_at)}` : " · smoke check has not run yet"}</p>
            {d.smoke_checks?.length > 0 && (
              <ul className="smoke-list">
                {d.smoke_checks.map((c) => (
                  <li key={c.monitor_id}>{c.ok ? "Passed" : "Failed"} · status {c.status_code ?? "—"} · {fmtMs(c.latency_ms)}
                    {c.cold_start ? " · cold start" : ""}{c.error_type ? ` · ${c.error_type}` : ""}</li>
                ))}
              </ul>
            )}
          </div>
        </li>
      ))}
    </ol>
  );

  const incidentSection = (
    <section className="card">
      <div className="card-head"><h3>Incidents</h3>
        <span className="muted small">{incidents.length === 0 ? "None recorded" : `${openIncidents.length} open · ${incidents.length} total`}</span></div>
      {incidents.length === 0 && <p className="muted">No incidents recorded. An incident opens after two consecutive failed checks and closes after two consecutive successes.</p>}
      <ul className="rows">
        {incidents.map((incident) => (
          <li key={incident.id} className="incident-row">
            <button type="button" className={incident.id === selectedIncidentId ? "incident active" : "incident"}
              aria-expanded={incident.id === selectedIncidentId}
              onClick={() => setSelectedIncidentId(incident.id === selectedIncidentId ? null : incident.id)}>
              <span><strong>{incident.closed_at ? "Closed" : "Open"} incident</strong>
                <span className="muted small incident-meta">Opened {fmtTime(incident.opened_at)}
                  {incident.closed_at ? ` · closed ${fmtTime(incident.closed_at)}` : ""}
                  {incident.suspected_deployment_id ? " · a recent deployment is suspected (not blamed)" : " · no suspected deployment"}</span></span>
              <span className="incident-side"><StateBadge state={incident.closed_at ? "up" : "down"} />
                <span className="muted small">{incident.id === selectedIncidentId ? "Hide investigation" : "Investigate"}</span></span>
            </button>
          </li>
        ))}
      </ul>
      {selectedIncident && (
        <InvestigationPanel incident={selectedIncident} deployments={deployments}
          onHighlightPaths={setHighlightedPaths} onClose={() => setSelectedIncidentId(null)} />
      )}
      {highlightedPaths.length > 0 && (
        <p className="muted small">{highlightedPaths.length} changed file{highlightedPaths.length === 1 ? "" : "s"} from the investigation — open Code Maps to see the dependency graph.</p>
      )}
    </section>
  );

  return (
    <div className="shell">
      <aside className="sidebar">
        <div className="brand">
          <span className="brand-mark" aria-hidden="true">D</span>
          <div><strong>DeployWatch</strong><span>Powered by CodeSense engine</span></div>
        </div>
        <nav aria-label="Primary">
          {NAV.map(([id, label, icon]) => (
            <button key={id} type="button" className={view === id ? "nav-item active" : "nav-item"} aria-current={view === id ? "page" : undefined}
              onClick={() => setView(id)}><span aria-hidden="true">{icon}</span>{label}</button>
          ))}
        </nav>
        <div className="workspace">
          <span className="workspace-label">Workspace</span>
          {(projects || []).length === 0
            ? <span className="muted small">{loading ? "Loading…" : "No projects yet"}</span>
            : (projects || []).map((p) => (
              <button key={p.id} type="button" className={p.id === selectedId ? "workspace-item active" : "workspace-item"}
                onClick={() => setSelectedId(p.id)}>
                <i className={`dot ${p.health?.state === "up" ? "dot-green" : p.health?.state === "down" ? "dot-red" : "dot-grey"}`} />
                {p.name}
              </button>
            ))}
        </div>
        <div className="sidebar-foot">
          <span className={openIncidents.length > 0 ? "dot dot-red" : notCheckedYet ? "dot dot-grey" : "dot dot-green"} />
          <span>{statusLabel}</span>
        </div>
      </aside>

      <div className="main-col">
        <header className="topbar">
          <div className="search-wrap">
            <span aria-hidden="true">⌕</span>
            <input id="global-search" value={query} onChange={(e) => setQuery(e.target.value)}
              placeholder="Search projects, deployments, monitors…" aria-label="Global search" />
            <kbd>⌘K</kbd>
            {query.trim() && searchHits.length === 0 && (
              <ul className="search-hits"><li><span className="muted small">No results for “{query.trim()}”</span></li></ul>
            )}
            {searchHits.length > 0 && (
              <ul className="search-hits">
                {searchHits.map(([kind, label, target], i) => (
                  <li key={i}><button type="button" onClick={() => { setView(target); setQuery(""); }}>
                    <span className="muted small">{kind}</span> {label}</button></li>
                ))}
              </ul>
            )}
          </div>
          <div className="top-actions">
            <span className={openIncidents.length > 0 ? "status-pill bad" : notCheckedYet ? "status-pill" : "status-pill ok"}>
              <i className={`dot ${openIncidents.length > 0 ? "dot-red" : notCheckedYet ? "dot-grey" : "dot-green"}`} />{statusLabel}
            </span>
            <button type="button" className="ghost" onClick={() => setView("issues")}>
              Issues{openIncidents.length > 0 ? ` (${openIncidents.length})` : ""}
            </button>
          </div>
        </header>

        <main className="content">
          {error && <div className="banner banner-error" role="alert">{error} <button type="button" className="link-btn" onClick={() => setError("")}>Dismiss</button></div>}
          {notice && <div className="banner banner-ok" role="status">{notice} <button type="button" className="link-btn" onClick={() => setNotice("")}>Dismiss</button></div>}
          {loading && <p className="muted">Loading projects…</p>}

          {view === "not-found" && (
            <section className="card"><h1 className="page-title">Page not found</h1>
              <p className="muted">This DeployWatch page does not exist.</p>
              <button type="button" className="ghost" onClick={() => setView("overview")}>Go to overview</button>
            </section>
          )}
          {view === "overview" && (
            <>
              <div className="overview-grid">
                <div className="overview-left">
                  <div className="welcome-row">
                    <div>
                      <h1>{openIncidents.length > 0 ? `${detail?.name || "DeployWatch"} has an open incident`
                        : notCheckedYet ? `${detail?.name || "DeployWatch"} — health unknown`
                        : `${detail?.name || "DeployWatch"} is healthy`}</h1>
                      <p className="muted">{openIncidents.length > 0
                        ? `${openIncidents.length} open incident${openIncidents.length === 1 ? "" : "s"} need attention.`
                        : notCheckedYet
                          ? "No monitor check has run yet, so health is unknown — not healthy. Checks run every five minutes once the checker is enabled."
                          : "Everything looks healthy. Here's your project at a glance."}</p>
                    </div>
                    <span className={openIncidents.length > 0 ? "status-pill bad" : notCheckedYet ? "status-pill" : "status-pill ok"}>
                      {statusLabel}
                    </span>
                  </div>
                  <section className="kpi-row" aria-label="Key metrics">
                    <div className="card kpi"><span>Services monitored{detail ? ` · ${detail.name}` : ""}</span><strong>{loading || !detail ? "—" : monitors.length}</strong></div>
                    <div className="card kpi"><span>Latest deployment</span>
                      <strong>{shortSha(detail?.latest_deployment?.commit_sha)} {detail?.latest_deployment && <small className={detail.latest_deployment.smoke_status === "failed" ? "down" : "up"}>●</small>}</strong></div>
                    <div className="card kpi"><span>Uptime (24h)</span><strong>{fmtPct(health?.uptime_24h)}{notCheckedYet && <small className="muted"> not checked yet</small>}</strong></div>
                    <div className="card kpi"><span>Open incidents</span><strong>{loading || !detail ? "—" : (health?.open_incidents ?? openIncidents.length)} <small className="muted">{openIncidents.length > 0 ? "Investigate" : notCheckedYet ? "Unknown" : "All clear"}</small></strong></div>
                  </section>
                  <section className="card perf-card">
                    <div className="card-head"><h3>Performance</h3></div>
                    {health?.latency_median_ms == null
                      ? <p className="muted">No check data yet. Response-time and error-rate charts appear after the checker records real checks — no sample data is shown.</p>
                      : <ul className="rows"><li><span>Median response (24h)</span><strong>{fmtMs(health.latency_median_ms)}</strong></li>
                        <li><span>Uptime (24h)</span><strong>{fmtPct(health.uptime_24h)}</strong></li></ul>}
                  </section>
                </div>
                <section className="card map-card">
                  <div className="card-head"><div><h3>Code Maps</h3>
                    <p className="muted small">Real dependency map from the imported repository.</p></div></div>
                  <p className="muted">{detail ? `${detail.github_owner}/${detail.github_repo}` : "Select a project first."}</p>
                  <button type="button" className="ghost" onClick={() => setView("code-maps")}>Open code map</button>
                </section>
              </div>

              {detail && <DeploymentChart projectId={detail.id} onSelectDeployment={setSelectedDeployment} />}
              {detail && (
                <section className="card">
                  <div className="card-head"><h3>Monitors</h3>
                    <span className="muted small">{monitors.length} configured · uptime/latency from real checks</span></div>
                  {monitors.length === 0
                    ? <p className="muted">No monitors yet. Add one on the Projects page.</p>
                    : <ul className="rows">{monitors.map((m) => (
                      <li key={m.id}><span><i className={`dot ${m.current_state === "up" ? "dot-green" : m.current_state === "down" ? "dot-red" : "dot-grey"}`} />
                        <strong>{m.name}</strong> <span className="muted small">{m.url}</span></span>
                        <span className="muted small">last checked {fmtTime(m.last_checked_at)} · median {fmtMs(health?.latency_median_ms)} · uptime {fmtPct(health?.uptime_24h)}</span></li>
                    ))}</ul>}
                </section>
              )}
              <div className="bottom-grid">
                <section className="card">
                  <div className="card-head"><h3><span className="head-icon">➤</span> Recent Deployments</h3>
                    <button type="button" className="link-btn" onClick={() => setView("deployments")}>View all →</button></div>
                  {deployments.length === 0 && <p className="muted">No deployments recorded yet — record one on the Deployments page or connect the GitHub webhook; nothing is shown until real data exists.</p>}
                  <ul className="recent-list">
                    {deployments.slice(0, 3).map((d) => (
                      <li key={d.id}>
                        <span className={`deploy-dot ${d.smoke_status}`}>{d.smoke_status === "passed" ? "✓" : d.smoke_status === "failed" ? "!" : "…"}</span>
                        <div><strong>{shortSha(d.commit_sha)}</strong>
                          <span className="muted small"> {ago(d.deployed_at)} · {d.smoke_status === "passed" ? "smoke passed" : d.smoke_status}</span></div>
                      </li>
                    ))}
                  </ul>
                </section>

                <section className="card">
                  <div className="card-head"><h3><span className="head-icon">✦</span> AI Investigation <span className="beta">Beta</span></h3>
                    <button type="button" className="link-btn" onClick={() => setView("issues")}>View details →</button></div>
                  {openIncidents.length === 0 ? (
                    <>
                      <div className="invest-ok">{notCheckedYet
                        ? "No open incidents — but no check has run yet, so nothing has been verified."
                        : "✓ No open incidents. Monitoring is watching every five minutes."}</div>
                      <p className="muted small">When a check fails twice in a row, an incident opens here with the suspected deployment, changed files and cited evidence.</p>
                    </>
                  ) : (
                    <>
                      <div className="invest-alert">⦸ Open incident since {ago(openIncidents[0].opened_at)}
                        {openIncidents[0].suspected_deployment_id ? " — a recent deployment is suspected (not blamed)." : ""}</div>
                      <p className="muted small">Evidence first: changed files, affected modules and citations. AI hypotheses are labelled separately from facts.</p>
                      <button type="button" className="ghost" onClick={() => { setSelectedIncidentId(openIncidents[0].id); setView("issues"); }}>Investigate</button>
                    </>
                  )}
                </section>

                <section className="card health-card">
                  <div className="card-head"><h3><span className="head-icon">♡</span> Project Health</h3>
                    <span className={`status-pill small-pill${health?.state === "down" ? " bad" : notCheckedYet ? "" : " ok"}`}>◆ {health?.state === "down" ? "Degraded" : notCheckedYet ? "Unknown — not checked yet" : "Healthy"}</span></div>
                  <div className="health-body">
                    <div className="health-ring" style={{ "--pct": health?.uptime_24h ?? 0 }}>
                      <strong>{fmtPct(health?.uptime_24h)}</strong><span>Overall Health</span>
                    </div>
                    <ul className="health-stats">
                      <li><i className="dot dot-green" /> Uptime <strong>{fmtPct(health?.uptime_7d)}</strong></li>
                      <li><i className="dot dot-blue" /> Avg Response <strong>{fmtMs(health?.latency_median_ms)}</strong></li>
                      <li><i className="dot dot-amber" /> Error Rate <strong>{health?.uptime_24h == null ? "—" : `${(100 - health.uptime_24h).toFixed(2)}%`}</strong></li>
                    </ul>
                  </div>
                </section>
              </div>

              {!detail && !loading && addProjectForm}
              {detail && (
                <div className="project-switch card">
                  <div className="card-head"><h3>Projects</h3>
                    <button type="button" className="ghost" onClick={refresh}>Refresh</button></div>
                  <ul className="project-list">
                    {(projects || []).map((p) => (
                      <li key={p.id}><button type="button" className={p.id === selectedId ? "project active" : "project"}
                        onClick={() => setSelectedId(p.id)}>
                        <span className="project-name">{p.name}</span>
                        <span className="project-meta">{p.github_owner}/{p.github_repo}</span>
                        <StateBadge state={p.health?.state} /></button></li>
                    ))}
                  </ul>
                  {addProjectForm}
                </div>
              )}
            </>
          )}

          {view === "projects" && (
            <>
              <h1 className="page-title">Projects</h1>
              <section className="card">
                <div className="card-head"><h3>All projects</h3>
                  <button type="button" className="ghost" onClick={refresh}>Refresh</button></div>
                {(projects || []).length === 0 && !loading && (
                  <p className="muted">No projects yet. Add your first project below — its repository is imported for the code map.</p>
                )}
                <ul className="project-list">
                  {(projects || []).map((p) => (
                    <li key={p.id}><button type="button" className={p.id === selectedId ? "project active" : "project"}
                      onClick={() => setSelectedId(p.id)}>
                      <span className="project-name">{p.name}</span>
                      <span className="project-meta">{p.github_owner}/{p.github_repo}</span>
                      <StateBadge state={p.health?.state} /></button></li>
                  ))}
                </ul>
              </section>
              {addProjectForm}
              {monitorSection}
            </>
          )}

          {view === "code-maps" && (
            <>
              <h1 className="page-title">Code Maps</h1>
              <section className="card">
                <div className="card-head"><h3>Repository dependency map</h3>
                  <span className="muted small">Real import via the CodeSense engine</span></div>
                <EngineMapPage project={detail} />
              </section>
            </>
          )}

          {view === "deployments" && detail && (
            <>
              <h1 className="page-title">Deployments</h1>
              <DeploymentChart projectId={detail.id} onSelectDeployment={setSelectedDeployment} />
              {selectedDeployment?.changed_files?.length > 0 && (
                <p className="muted small">{selectedDeployment.changed_files.length} changed files on the selected deployment.</p>
              )}
              <section className="card">
                <div className="card-head"><h3>Deployment history</h3><span className="muted small">{deployments.length} recorded</span></div>
                <p className="muted small">Smoke checks wait for the deployment to go live, then retry a bounded number of times. A failed smoke check is definite; an incident after a deployment is only suspected.</p>
                {deployments.length === 0 && <p className="muted">No deployments recorded yet. Record the latest commit below, or connect the GitHub webhook.</p>}
                {deploymentList}
                <form className="form inline-form" onSubmit={(e) => {
                  e.preventDefault();
                  const form = e.currentTarget; const data = new FormData(form);
                  act(async () => {
                    await api.recordDeployment(detail.id, {
                      commit_sha: data.get("commit_sha"), branch: data.get("branch") || null, note: data.get("note") || null,
                    });
                    form.reset();
                  }, "Deployment recorded. Smoke check scheduled — refresh shortly.");
                }}>
                  <label>Commit SHA<input name="commit_sha" required pattern="[0-9a-fA-F]{7,40}" title="7-40 hex characters" placeholder="Commit SHA" /></label>
                  <input name="branch" placeholder="Branch (optional)" />
                  <input name="note" placeholder="Note (optional)" />
                  <button type="submit" className="primary" disabled={busy}>{busy ? "Working…" : "Record deployment"}</button>
                </form>
              </section>
              {monitorSection}
            </>
          )}

          {view === "issues" && (
            <>
              <h1 className="page-title">Issues &amp; Investigation</h1>
              <p className="muted">Evidence is shown separately from AI hypotheses. A suspected deployment is a correlation, not blame.</p>
              {detail ? incidentSection : <section className="card"><p className="muted">Create a project on Overview first.</p></section>}
            </>
          )}

          {view === "repository" && (
            <>
              <h1 className="page-title">Repository</h1>
              {detail ? (
                <section className="card">
                  <div className="card-head"><h3>{detail.github_owner}/{detail.github_repo}</h3><StateBadge state={health?.state} /></div>
                  <ul className="rows">
                    <li><span>Production URL</span><a href={detail.production_url} target="_blank" rel="noreferrer">{detail.production_url}</a></li>
                    <li><span>Imported commit</span><code>{shortSha(detail.imported_commit_sha)}</code></li>
                    <li><span>Latest deployment</span><code>{shortSha(detail.latest_deployment?.commit_sha)}</code></li>
                    <li><span>Monitors</span><strong>{monitors.length}</strong></li>
                  </ul>
                  <button type="button" className="ghost" onClick={() => setView("code-maps")}>Open code map</button>
                </section>
              ) : <section className="card"><p className="muted">No project selected yet.</p></section>}
              {addProjectForm}
            </>
          )}

          {view === "settings" && (
            <>
              <h1 className="page-title">Settings</h1>
              <section className="card">
                <div className="card-head"><h3>Workspace</h3></div>
                <ul className="rows">
                  <li><span>API base</span><code>{api.base}</code></li>
                  <li><span>Access mode</span><strong>Public read-only demo — writes need the access key</strong></li>
                  <li><span>Environment</span><strong>Production</strong></li>
                </ul>
                <form className="inline-form" onSubmit={(e) => { e.preventDefault(); setAccessKey(new FormData(e.target).get("access_key")?.trim() || ""); setNotice("Access key saved in this browser. Writes will use it."); }}>
                  <label>Write access key
                    <input name="access_key" type="password" autoComplete="off" defaultValue={getAccessKey()} placeholder="Paste the DeployWatch access key" />
                  </label>
                  <button type="submit" className="primary">Save key</button>
                </form>
                <p className="muted small">Reads are public. Creating, recording, investigating and deleting require this key; it is stored only in this browser and sent as a header. Hosting secrets stay in Render, Vercel and GitHub Actions.</p>
              </section>
            </>
          )}
        </main>
      </div>
    </div>
  );
}
