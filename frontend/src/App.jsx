import { useCallback, useEffect, useMemo, useState } from "react";
import { api, getAccessKey, setAccessKey } from "./api.js";
import EngineMapPage from "./EngineMapPage.jsx";
import DeploymentChart from "./DeploymentChart.jsx";
import InvestigationPanel from "./InvestigationPanel.jsx";
import { perfSeries, errorSeries, mapNodes, mapEdges, archNodes, archEdges } from "./mock.js";

// CodeSense x DeployWatch shell. Layout follows the approved dashboard
// reference: slim sidebar, top search bar, welcome + KPI row and
// performance chart on the left, Code Maps panel on the right, and
// Recent Deployments / AI Investigation / Project Health along the
// bottom. Real API data drives projects, monitors, deployments,
// incidents and investigation; sample series (mock.js, labelled in
// the UI) fill only what the backend does not expose yet.

const NAV = [
  ["overview", "Overview", "⌂"],
  ["projects", "Projects", "▦"],
  ["code-maps", "Code Maps", "⑂"],
  ["deployments", "Deployments", "➤"],
  ["issues", "Issues & Investigation", "◎"],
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

function PerformanceChart() {
  const [range, setRange] = useState("24h");
  const data = perfSeries[range];
  const max = 1500;
  return (
    <section className="card perf-card">
      <div className="card-head">
        <h3><span className="head-icon">▥</span> Performance Overview</h3>
        <div className="range-tabs" role="tablist" aria-label="Time range">
          {Object.keys(perfSeries).map((r) => (
            <button key={r} type="button" role="tab" aria-selected={range === r}
              className={range === r ? "range active" : "range"} onClick={() => setRange(r)}>{r}</button>
          ))}
        </div>
      </div>
      <div className="chart-legend-row">
        <span><i className="dot dot-blue" /> Response Time</span>
        <span><i className="dot dot-green" /> Error Rate</span>
        <span className="muted small">sample series</span>
      </div>
      <div className="perf-plot">
        <div className="perf-y"><span>1.5s</span><span>1s</span><span>500ms</span><span>0ms</span></div>
        <svg viewBox="0 0 560 150" preserveAspectRatio="none" className="perf-svg" aria-label="Response time and error rate">
          {[0, 50, 100, 150].map((y) => <line key={y} x1="0" x2="560" y1={y} y2={y} className="grid-line" />)}
          <polyline points={line(errorSeries.slice(0, data.length), 560, 150, max)} className="line-green" />
          <polyline points={line(data, 560, 150, max)} className="line-blue" />
        </svg>
        <div className="perf-tip"><strong>410ms</strong><span className="down">↓ 12%</span></div>
      </div>
      <div className="perf-x"><span>12AM</span><span>4AM</span><span>8AM</span><span>12PM</span><span>4PM</span><span>8PM</span></div>
    </section>
  );
}

function MapPreview({ compact = false }) {
  const [mode, setMode] = useState("codebase");
  const [selected, setSelected] = useState("app");
  const [zoom, setZoom] = useState(1);
  const nodes = mode === "codebase" ? mapNodes : archNodes;
  const edges = mode === "codebase" ? mapEdges : archEdges;
  const byId = Object.fromEntries(nodes.map((n) => [n.id, n]));
  const current = byId[selected] || nodes[0];
  return (
    <section className="card map-card">
      <div className="card-head">
        <div>
          <h3><span className="head-icon blue">⑂</span> Code Maps</h3>
          <p className="muted small">Explore your codebase architecture</p>
        </div>
        <div className="map-tabs">
          <button type="button" className={mode === "codebase" ? "map-tab active" : "map-tab"}
            onClick={() => { setMode("codebase"); setSelected("app"); }}>Codebase Map</button>
          <button type="button" className={mode === "architecture" ? "map-tab active" : "map-tab"}
            onClick={() => { setMode("architecture"); setSelected("api"); }}>Architecture Map</button>
        </div>
      </div>
      <div className="map-canvas">
        <svg viewBox="0 0 100 100" preserveAspectRatio="none" className="map-edges"
          style={{ transform: `scale(${zoom})` }}>
          {edges.map(([a, b]) => (
            <line key={`${a}-${b}`} x1={byId[a].x} y1={byId[a].y} x2={byId[b].x} y2={byId[b].y} className="map-edge" />
          ))}
        </svg>
        <div className="map-nodes" style={{ transform: `scale(${zoom})` }}>
          {nodes.map((n) => (
            <button key={n.id} type="button" onClick={() => setSelected(n.id)}
              className={`map-node kind-${n.kind}${selected === n.id ? " selected" : ""}`}
              style={{ left: `${n.x}%`, top: `${n.y}%` }}>
              <strong>{n.label}</strong><span>{n.sub}</span>
            </button>
          ))}
        </div>
        <div className="map-zoom">
          <button type="button" aria-label="Zoom in" onClick={() => setZoom((z) => Math.min(1.6, z + 0.15))}>+</button>
          <button type="button" aria-label="Zoom out" onClick={() => setZoom((z) => Math.max(0.6, z - 0.15))}>−</button>
          <button type="button" aria-label="Fit to screen" onClick={() => setZoom(1)}>⛶</button>
        </div>
        <div className="map-legend">
          <span><i className="dot dot-blue" /> Core</span>
          <span><i className="dot dot-violet" /> Related</span>
          <span><i className="dot dot-green" /> External</span>
        </div>
      </div>
      {!compact && current && (
        <p className="muted small map-detail"><strong>{current.label}</strong> {current.detail}</p>
      )}
    </section>
  );
}

function Sparkline({ tone = "green" }) {
  const pts = tone === "amber" ? [30, 22, 34, 26, 36, 28, 32] : [26, 18, 30, 20, 28, 16, 22];
  return (
    <svg viewBox="0 0 120 40" className="spark" aria-hidden="true">
      <polyline points={line(pts, 120, 40, 44)} className={tone === "amber" ? "line-amber" : "line-green"} />
    </svg>
  );
}

export default function App() {
  const [view, setView] = useState("overview");
  const [projects, setProjects] = useState(null);
  const [selectedId, setSelectedId] = useState(null);
  const [detail, setDetail] = useState(null);
  const [monitors, setMonitors] = useState([]);
  const [incidents, setIncidents] = useState([]);
  const [deployments, setDeployments] = useState([]);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [loading, setLoading] = useState(true);
  const [selectedIncidentId, setSelectedIncidentId] = useState(null);
  const [highlightedPaths, setHighlightedPaths] = useState([]);
  const [selectedDeployment, setSelectedDeployment] = useState(null);
  const [query, setQuery] = useState("");
  const [theme, setTheme] = useState("dark");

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
    setError(""); setNotice("");
    try {
      await action(); await loadProjects();
      if (selectedId) await loadDetail(selectedId);
      setNotice(success);
    } catch (err) { setError(err.message); }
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
    monitors.forEach((m) => { if (m.name.toLowerCase().includes(q)) hits.push(["Monitor", m.name, "deployments"]); });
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
      <button type="submit" className="primary">Create project</button>
      <p className="muted small">Repository import is synchronous and can take tens of seconds.</p>
    </form>
  );

  const monitorSection = detail && (
    <section className="card">
      <div className="card-head"><h3>Monitors</h3><span className="muted small">{monitors.length} configured · checked every 5 minutes</span></div>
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
        <input name="name" required placeholder="Monitor name" />
        <input name="url" required placeholder="https://example.vercel.app/health" />
        <input name="expected_status" type="number" defaultValue={200} min={100} max={599} />
        <input name="keyword" placeholder="Keyword (optional)" />
        <button type="submit" className="primary">Add monitor</button>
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
    <div className={`shell theme-${theme}`}>
      <aside className="sidebar">
        <div className="brand">
          <span className="brand-mark" aria-hidden="true">C</span>
          <div><strong>CodeSense</strong><span>× DeployWatch</span></div>
        </div>
        <nav aria-label="Primary">
          {NAV.map(([id, label, icon]) => (
            <button key={id} type="button" className={view === id ? "nav-item active" : "nav-item"}
              onClick={() => setView(id)}><span aria-hidden="true">{icon}</span>{label}</button>
          ))}
        </nav>
        <div className="sidebar-foot">
          <strong>Ship. Monitor.<br />Understand.</strong>
          <span>Powered by CodeSense AI</span>
          <svg viewBox="0 0 120 40" className="spark" aria-hidden="true">
            <polyline points={line([30, 24, 34, 18, 28, 12, 20], 120, 40, 44)} className="line-blue" />
          </svg>
        </div>
      </aside>

      <div className="main-col">
        <header className="topbar">
          <div className="search-wrap">
            <span aria-hidden="true">⌕</span>
            <input id="global-search" value={query} onChange={(e) => setQuery(e.target.value)}
              placeholder="Search across your codebase, deployments, and logs…" aria-label="Global search" />
            <kbd>⌘K</kbd>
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
            <select aria-label="Environment" defaultValue="Production" className="env-select">
              <option>Production</option><option>Staging</option><option>Development</option>
            </select>
            <button type="button" className="icon-btn" aria-label="Notifications"
              onClick={() => setView("issues")}>🔔{openIncidents.length > 0 && <i className="notif-dot" />}</button>
            <button type="button" className="icon-btn" aria-label="Toggle theme"
              onClick={() => setTheme(theme === "dark" ? "dim" : "dark")}>☀</button>
          </div>
        </header>

        <main className="content">
          {error && <div className="banner banner-error">{error}</div>}
          {notice && <div className="banner banner-ok">{notice}</div>}
          {loading && <p className="muted">Loading projects…</p>}

          {view === "overview" && (
            <>
              <div className="overview-grid">
                <div className="overview-left">
                  <div className="welcome-row">
                    <div>
                      <h1>Welcome back{detail ? `, ${detail.name}` : ""} 👋</h1>
                      <p className="muted">{openIncidents.length > 0
                        ? `${openIncidents.length} open incident${openIncidents.length === 1 ? "" : "s"} need attention.`
                        : notCheckedYet
                          ? "No monitor check has run yet, so health is unknown — not healthy. Checks run every five minutes once the checker is enabled."
                          : "Everything looks healthy. Here's your project at a glance."}</p>
                    </div>
                    <span className={openIncidents.length > 0 ? "status-pill bad" : notCheckedYet ? "status-pill" : "status-pill ok"}>
                      ∿ {statusLabel}
                    </span>
                  </div>
                  <section className="kpi-row" aria-label="Key metrics">
                    <div className="card kpi"><span className="kpi-icon blue">&lt;/&gt;</span>
                      <span>Services Monitored</span><strong>{monitors.length}</strong></div>
                    <div className="card kpi"><span className="kpi-icon blue">➤</span>
                      <span>Latest Deployment</span>
                      <strong>{shortSha(detail?.latest_deployment?.commit_sha)} {detail?.latest_deployment && <small className="up">●</small>}</strong></div>
                    <div className="card kpi"><span className="kpi-icon blue">∿</span>
                      <span>API Health</span><strong>{fmtPct(health?.uptime_24h)}{notCheckedYet && <small className="muted"> not checked yet</small>}</strong></div>
                    <div className="card kpi"><span className="kpi-icon amber">⚠</span>
                      <span>Open Incidents</span><strong>{health?.open_incidents ?? openIncidents.length} <small className="muted">{openIncidents.length === 0 ? "All Clear" : "Investigate"}</small></strong></div>
                  </section>
                  <PerformanceChart />
                </div>
                <MapPreview compact />
              </div>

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
                          <span className="muted small"> {ago(d.deployed_at)} · {d.smoke_status === "passed" ? "100% healthy" : d.smoke_status}</span></div>
                        <Sparkline tone={d.smoke_status === "failed" ? "amber" : "green"} />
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
                  <Sparkline />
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
              <MapPreview />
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
                  <input name="commit_sha" required placeholder="Commit SHA" />
                  <input name="branch" placeholder="Branch (optional)" />
                  <input name="note" placeholder="Note (optional)" />
                  <button type="submit" className="primary">Record deployment</button>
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
                  <li><span>Theme</span><button type="button" className="ghost" onClick={() => setTheme(theme === "dark" ? "dim" : "dark")}>{theme}</button></li>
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
