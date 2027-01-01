import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api, clearToken, getToken } from "./api.js";
import AccountPanel from "./AccountPanel.jsx";
import { HealthGraph, LatencyStats } from "./HealthGraph.jsx";
import EngineMapPage from "./EngineMapPage.jsx";
import DeploymentChart from "./DeploymentChart.jsx";
import InvestigationPanel from "./InvestigationPanel.jsx";
import { EmptyState, Icon, SkeletonRows, Toasts } from "./ui.jsx";

// DeployWatch shell — calm, precise engineering tool. Neutral grey
// surfaces; green/amber/red are reserved for status only.
// Real API data only; health is honest unknown until checks run.

const NAV = [
  ["overview", "Overview"],
  ["projects", "Projects"],
  ["code-maps", "Code Maps"],
  ["deployments", "Deployments"],
  ["issues", "Issues"],
  ["repository", "Repository"],
  ["account", "My Websites"],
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
// Commit messages: first line only, so co-author trailers never render.
const firstLine = (v) => (v ? String(v).split(/\r?\n/)[0].trim() : "");
const isMac = typeof navigator !== "undefined" && /Mac|iPhone|iPad/.test(navigator.platform || navigator.userAgent || "");
// URL-only projects (added by a signed-in user) have no repository;
// never render "null/null" for them.
const repoLabel = (p) => (p?.github_owner && p?.github_repo
  ? `${p.github_owner}/${p.github_repo}`
  : p?.production_url || "Website monitor");
// Checker cadence is every 5 minutes; this is an expectation from the
// last real check, not a promise — overdue is shown honestly.
function nextCheckLabel(v) {
  if (!v) return "Next check: awaiting first check";
  const due = new Date(v).getTime() + 5 * 60000;
  const mins = Math.round((due - Date.now()) / 60000);
  if (mins > 0) return `Next check in ~${mins}m`;
  if (mins === 0) return "Next check due now";
  return `Next check overdue by ~${-mins}m`;
}

function StateBadge({ state }) {
  return <span className={`badge badge-${state || "unknown"}`}>{state || "unknown"}</span>;
}
function SmokeBadge({ status }) {
  const label = { passed: "smoke passed", failed: "smoke failed", pending: "smoke pending" }[status] || status;
  return <span className={`badge badge-smoke-${status}`}>{label}</span>;
}

function OverviewSkeleton() {
  return (
    <div aria-busy="true" aria-label="Loading project data">
      <div className="skeleton skeleton-title" />
      <section className="kpi-row" aria-hidden="true">
        {[0, 1, 2, 3].map((i) => <div key={i} className="card kpi skeleton-card" />)}
      </section>
      <div className="card skeleton-card skeleton-chart" aria-hidden="true" />
      <p className="muted small">Loading real project data…</p>
    </div>
  );
}

export default function App() {
  const viewFromHash = () => {
    // Hash routes may carry a query (e.g. the GitHub OAuth callback returns
    // to #/account?github=<session>); the view is only the part before it.
    const slug = window.location.hash.replace(/^#\/?/, "").split(/[?&#]/)[0];
    if (!slug) return "overview";
    return NAV.some(([id]) => id === slug) ? slug : "not-found";
  };
  const [view, setViewState] = useState(viewFromHash);
  const setView = useCallback((next) => {
    window.location.hash = next === "overview" ? "/" : `/${next}`;
  }, []);
  useEffect(() => { window.scrollTo({ top: 0 }); }, [view]);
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
  const [loading, setLoading] = useState(true);
  const [detailLoading, setDetailLoading] = useState(false);
  const [checksByMonitor, setChecksByMonitor] = useState({});
  const [selectedIncidentId, setSelectedIncidentId] = useState(null);
  const [highlightedPaths, setHighlightedPaths] = useState([]);
  const [selectedDeployment, setSelectedDeployment] = useState(null);
  const [query, setQuery] = useState("");
  const [fileHits, setFileHits] = useState([]);
  const [commits, setCommits] = useState(null);
  const [navOpen, setNavOpen] = useState(false);
  const [toasts, setToasts] = useState([]);
  const toastId = useRef(0);
  const pushToast = useCallback((message, kind = "ok") => {
    const id = ++toastId.current;
    setToasts((cur) => [...cur.slice(-2), { id, message, kind }]);
    setTimeout(() => setToasts((cur) => cur.filter((t) => t.id !== id)), 4500);
  }, []);
  const [user, setUser] = useState(null);
  const [authChecked, setAuthChecked] = useState(() => !getToken());
  // Restore a saved session: token in localStorage -> GET /auth/me.
  // Only a definite 401 clears the token; a network/cold-start error
  // keeps it so opening My Websites can retry instead of logging out.
  useEffect(() => {
    if (!getToken()) { setAuthChecked(true); return; }
    let cancelled = false;
    api.me()
      .then((body) => { if (!cancelled) setUser(body.user); })
      .catch((err) => { if (!cancelled && err?.status === 401) clearToken(); })
      .finally(() => { if (!cancelled) setAuthChecked(true); });
    return () => { cancelled = true; };
  }, []);
  const handleAuthChange = useCallback((nextUser) => {
    // Switching identity must never flash the previous workspace:
    // demo projects disappear on sign-in, own projects on sign-out.
    setProjects(null); setSelectedId(null); setDetail(null);
    setMonitors([]); setIncidents([]); setDeployments([]);
    setUser(nextUser); setAuthChecked(true);
  }, []);
  const [range, setRange] = useState("1h");
  const [, setNowTick] = useState(0);
  useEffect(() => { const t = setInterval(() => setNowTick((v) => v + 1), 30000); return () => clearInterval(t); }, []);

  const loadProjects = useCallback(async () => {
    // Signed-in users see only their own websites. The public demo
    // workspace is for signed-out visitors evaluating DeployWatch.
    const body = user ? await api.listMyProjects() : await api.listProjects();
    setProjects(body.projects);
    setSelectedId((cur) => (cur && body.projects.some((p) => p.id === cur) ? cur : body.projects[0]?.id || null));
  }, [user]);
  // Guard against out-of-order responses when switching projects fast:
  // only the latest selection may write detail/monitors/deployments, so
  // e.g. the land project can never show another project's deployments.
  const detailRequest = useRef(0);
  const loadDetail = useCallback(async (id) => {
    const requestId = ++detailRequest.current;
    if (!id) { setDetail(null); setMonitors([]); setIncidents([]); setDeployments([]); setDetailLoading(false); return; }
    setDetailLoading(true);
    try {
      const [project, m, i, d] = await Promise.all([
        api.getProject(id), api.listMonitors(id), api.listIncidents(id), api.listDeployments(id),
      ]);
      if (detailRequest.current !== requestId) return;
      setDetail(project); setMonitors(m.monitors); setIncidents(i.incidents); setDeployments(d.deployments);
    } finally {
      if (detailRequest.current === requestId) setDetailLoading(false);
    }
  }, []);
  const refresh = useCallback(async (announce = false) => {
    setError("");
    try {
      await loadProjects();
      if (announce) pushToast("Dashboard data refreshed.");
    } catch (err) {
      setError(err.message); setProjects([]);
      if (announce) pushToast("Refresh failed. Check the error above.", "error");
    } finally { setLoading(false); }
  }, [loadProjects, pushToast]);

  useEffect(() => { if (authChecked) refresh(); }, [refresh, authChecked]);
  useEffect(() => {
    setSelectedIncidentId(null); setHighlightedPaths([]); setSelectedDeployment(null);
    // Clear the previous project's data immediately: showing its
    // deployments/monitors under the newly selected project (the land
    // table bug) is worse than a brief skeleton.
    setDetail(null); setMonitors([]); setIncidents([]); setDeployments([]); setChecksByMonitor({});
    if (selectedId) loadDetail(selectedId).catch((err) => setError(err.message));
  }, [selectedId, loadDetail]);
  // Sparkline data: real checks per monitor for the selected range.
  useEffect(() => {
    if (!monitors.length) return;
    let cancelled = false;
    monitors.forEach((m) => {
      api.listChecks(m.id, range)
        .then((body) => { if (!cancelled) setChecksByMonitor((cur) => ({ ...cur, [m.id]: body.checks })); })
        .catch(() => { if (!cancelled) setChecksByMonitor((cur) => ({ ...cur, [m.id]: [] })); });
    });
    return () => { cancelled = true; };
  }, [monitors, range]);
  useEffect(() => {
    const onKey = (e) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault(); document.getElementById("global-search")?.focus();
      }
      if (e.key === "Escape") {
        if (navOpen) setNavOpen(false);
        else if (query) { setQuery(""); document.getElementById("global-search")?.blur(); }
        else if (selectedIncidentId) setSelectedIncidentId(null);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [query, selectedIncidentId, navOpen]);


  const rangeLabel = { "1h": "last hour", "24h": "last 24 hours", "7d": "last 7 days", "30d": "last 30 days" }[range] || "selected range";
  const health = detail?.health;
  const openIncidents = incidents.filter((i) => !i.closed_at);
  // Honest state: no regular check has run yet (health unknown / no
  // uptime) is "not checked yet", never "healthy/operational".
  const notCheckedYet = !health || health.state === "unknown" || health.uptime_24h == null;
  const statusLabel = loading || detailLoading ? "Loading…"
    : openIncidents.length > 0 ? "Incident Open"
    : notCheckedYet ? "Not checked yet" : "All Systems Operational";
  const selectedIncident = incidents.find((i) => i.id === selectedIncidentId) || null;
  // Bell counts open incidents across ALL projects (from each project's
  // health summary), not just the selected one — otherwise it can show
  // no badge while another project has an open incident.
  const totalOpenIncidents = (projects || []).reduce(
    (sum, p) => sum + (p.health?.open_incidents ?? (p.id === selectedId ? openIncidents.length : 0)), 0);
  const openBell = () => {
    if (openIncidents.length === 0 && totalOpenIncidents > 0) {
      const target = (projects || []).find((p) => (p.health?.open_incidents ?? 0) > 0);
      if (target) setSelectedId(target.id);
    }
    setView("issues");
  };
  // File search: lazily read the selected project's code map once a
  // query is typed, then match real file paths from it.
  useEffect(() => {
    const q = query.trim().toLowerCase();
    if (q.length < 2 || !detail?.repository_id) { setFileHits([]); return; }
    let cancelled = false;
    const t = setTimeout(() => {
      api.getCodeMap(detail.repository_id).then((body) => {
        if (cancelled) return;
        setFileHits((body.nodes || []).filter((n) => n.path && n.path.toLowerCase().includes(q)).slice(0, 4).map((n) => n.path));
      }).catch(() => { if (!cancelled) setFileHits([]); });
    }, 350);
    return () => { cancelled = true; clearTimeout(t); };
  }, [query, detail?.repository_id]);
  useEffect(() => {
    setCommits(null);
    if (view !== "repository" || !detail?.id) return;
    let cancelled = false;
    api.getCommits(detail.id).then((b) => { if (!cancelled) setCommits(b); })
      .catch((err) => { if (!cancelled) setCommits({ commits: [], reason: err.message }); });
    return () => { cancelled = true; };
  }, [view, detail?.id]);
  const searchHits = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return [];
    const hits = [];
    NAV.forEach(([id, label]) => { if (label.toLowerCase().includes(q)) hits.push(["Page", label, id, selectedId]); });
    (projects || []).forEach((p) => { if (p.name.toLowerCase().includes(q)) hits.push(["Project", p.name, "overview", p.id]); });
    deployments.forEach((d) => { if ((d.commit_sha || "").toLowerCase().includes(q) || firstLine(d.message || d.note).toLowerCase().includes(q) || (d.branch || "").toLowerCase().includes(q)) hits.push(["Deployment", `${shortSha(d.commit_sha)} ${firstLine(d.message || d.note)}`.trim(), "deployments", selectedId]); });
    monitors.forEach((m) => { if (m.name.toLowerCase().includes(q)) hits.push(["Monitor", m.name, "projects", selectedId]); });
    fileHits.forEach((path) => hits.push(["File", path, "code-maps", selectedId, path]));
    return hits.slice(0, 8);
  }, [query, projects, deployments, monitors, selectedId, fileHits]);


  const monitorSection = detail && (
    <section className="card">
      <div className="card-head"><h3>Monitors</h3><span className="muted small">{monitors.length} configured · last check shown per monitor</span></div>
      {monitors.length === 0 && <EmptyState title="No monitors configured">Monitors for this project will appear here once configured.</EmptyState>}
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
            {firstLine(d.message || d.note) && <p className="muted">{firstLine(d.message || d.note)}</p>}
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
      {incidents.length === 0 && <EmptyState title="No incidents recorded">An incident opens after two consecutive failed checks and closes after two consecutive successes.</EmptyState>}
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
        <InvestigationPanel incident={selectedIncident} deployments={deployments} canRun={Boolean(user)}
          onHighlightPaths={setHighlightedPaths} onClose={() => setSelectedIncidentId(null)} />
      )}
      {highlightedPaths.length > 0 && (
        <p className="muted small">{highlightedPaths.length} changed file{highlightedPaths.length === 1 ? "" : "s"} from the investigation — open Code Maps to see the dependency graph.</p>
      )}
    </section>
  );

  return (
    <div className="shell">
      {navOpen && <button type="button" className="nav-scrim" aria-label="Close navigation" onClick={() => setNavOpen(false)} />}
      <aside className={navOpen ? "sidebar open" : "sidebar"} aria-label="Sidebar">
        <div className="brand">
          <span className="brand-mark" aria-hidden="true">D</span>
          <div className="brand-text"><strong className="truncate">DeployWatch</strong><span>Powered by CodeSense engine</span></div>
          <button type="button" className="drawer-close" aria-label="Close navigation" onClick={() => setNavOpen(false)}><Icon name="close" /></button>
        </div>
        <label className="project-switcher">
          <span className="muted small">Project</span>
          <select value={selectedId || ""} onChange={(e) => setSelectedId(e.target.value)} aria-label="Switch project">
            {(projects || []).length === 0 && <option value="">No projects yet</option>}
            {(projects || []).map((pr) => <option key={pr.id} value={pr.id}>{pr.name}</option>)}
          </select>
          <Icon name="swap" size={15} />
        </label>
          <div className="search-wrap sidebar-search">
            <Icon name="search" size={16} />
            <input id="global-search" value={query} onChange={(e) => setQuery(e.target.value)}
              placeholder="Search…" aria-label="Global search" />
            <kbd>{isMac ? "⌘K" : "Ctrl K"}</kbd>
            {query.trim() && searchHits.length === 0 && (
              <ul className="search-hits"><li><span className="muted small">No results for “{query.trim()}”</span></li></ul>
            )}
            {searchHits.length > 0 && (
              <ul className="search-hits">
                {searchHits.map(([kind, label, target, projectId, filePath], i) => (
                  <li key={i}><button type="button" onClick={() => { if (projectId) setSelectedId(projectId); if (filePath) setHighlightedPaths([filePath]); setView(target); setQuery(""); setNavOpen(false); window.scrollTo({ top: 0 }); }}>
                    <span className="search-kind">{kind}</span><span className="truncate">{label}</span></button></li>
                ))}
              </ul>
            )}
          </div>
        <nav aria-label="Primary">
          {NAV.map(([id, label]) => (
            <button key={id} type="button" className={view === id ? "nav-item active" : "nav-item"} aria-current={view === id ? "page" : undefined}
              onClick={() => { setView(id); setNavOpen(false); }}><Icon name={id} />{label}</button>
          ))}
        </nav>
        <div className="drawer-actions">
          <label className="drawer-range"><span className="muted small">Time range</span>
            <select value={range} onChange={(e) => setRange(e.target.value)} aria-label="Time range">
              <option value="1h">Last hour</option>
              <option value="24h">Last 24 hours</option>
              <option value="7d">Last 7 days</option>
              <option value="30d">Last 30 days</option>
            </select></label>
          <button type="button" className="ghost" onClick={() => { setView("issues"); setNavOpen(false); }}>View issues</button>
          <button type="button" className="ghost" onClick={() => refresh(true)}><Icon name="refresh" size={15} /> Refresh</button>
        </div>
        <div className="workspace">
          <span className="workspace-label">{user ? "Your workspace" : "Demo workspace"}</span>
          {(projects || []).length === 0
            ? <span className="muted small">{loading ? "Loading…" : "No projects yet"}</span>
            : (projects || []).map((p) => (
              <button key={p.id} type="button" className={p.id === selectedId ? "workspace-item active" : "workspace-item"} aria-current={p.id === selectedId ? "true" : undefined}
                onClick={() => { setSelectedId(p.id); window.scrollTo({ top: 0 }); }}>
                <i className={`dot ${p.health?.state === "up" ? "dot-green" : p.health?.state === "down" ? "dot-red" : "dot-grey"}`} />
                <span className="truncate" title={p.name}>{p.name}</span>
              </button>
            ))}
        </div>
        <div className="sidebar-foot">
          <div className="profile-row">
            {user ? (
              <>
                <div className="profile-main">
                  <strong className="truncate" title={user.email}>{user.email}</strong>
                  <span className="muted small">Your websites</span>
                </div>
                <button type="button" className="link-btn" onClick={() => setView("account")}>Manage</button>
              </>
            ) : (
              <>
                <div className="profile-main">
                  <strong>Monitor your website</strong>
                  <span className="muted small">Free account, checks every 5 minutes</span>
                </div>
                <button type="button" className="ghost" onClick={() => setView("account")}>Sign in</button>
              </>
            )}
          </div>
        </div>
      </aside>

      <div className="main-col">
        <header className="topbar">
          <button type="button" className="icon-btn menu-btn" aria-label="Open navigation"
            aria-expanded={navOpen} onClick={() => setNavOpen(true)}><Icon name="menu" /></button>
          <label className="topbar-project">
            <span className="sr-only">Switch project</span>
            <select value={selectedId || ""} onChange={(e) => setSelectedId(e.target.value)} aria-label="Switch project">
              {(projects || []).length === 0 && <option value="">No projects yet</option>}
              {(projects || []).map((pr) => <option key={pr.id} value={pr.id}>{pr.name}</option>)}
            </select>
          </label>
          <div className="topbar-title"><strong>{detail?.name || "DeployWatch"}</strong><span className="topbar-status muted small"><i className={`dot ${openIncidents.length > 0 ? "dot-red" : notCheckedYet ? "dot-grey" : "dot-green"}`} />{statusLabel}</span></div>
          <div className="top-actions">
            <select value={range} onChange={(e) => setRange(e.target.value)} aria-label="Time range" className="range-select">
              <option value="1h">Last hour</option>
              <option value="24h">Last 24 hours</option>
              <option value="7d">Last 7 days</option>
              <option value="30d">Last 30 days</option>
            </select>
            <button type="button" className="ghost" onClick={() => setView("issues")}>View issues</button>
            <button type="button" className="white-btn" onClick={() => refresh(true)}><Icon name="refresh" size={15} /> Refresh</button>
            <button type="button" className="ghost account-btn" onClick={() => setView("account")}
              title={user ? `Signed in as ${user.email}` : "Sign in to monitor your own website"}>
              {user ? <span className="truncate">{user.email}</span> : "Sign in"}
            </button>
            <button type="button" className="icon-btn" title={totalOpenIncidents > 0 ? `${totalOpenIncidents} open incident${totalOpenIncidents === 1 ? "" : "s"} across all projects` : "No open incidents"}
              aria-label={totalOpenIncidents > 0 ? `Issues, ${totalOpenIncidents} open across all projects` : "Issues, no open incidents"} onClick={openBell}>
              <Icon name="bell" />{totalOpenIncidents > 0 && <span className="bell-badge">{totalOpenIncidents}</span>}
            </button>
          </div>
        </header>

        <main className="content">
          {!user && authChecked && view !== "account" && (
            <div className="banner" role="note">You are viewing the public demo workspace. <button type="button" className="link-btn" onClick={() => setView("account")}>Sign in</button> to monitor only your own websites.</div>
          )}
          {error && <div className="banner banner-error" role="alert">{error} <button type="button" className="link-btn" onClick={() => setError("")}>Dismiss</button></div>}

          {view === "not-found" && (
            <section className="card"><h1 className="page-title">Page not found</h1>
              <p className="muted">This DeployWatch page does not exist.</p>
              <button type="button" className="ghost" onClick={() => setView("overview")}>Go to overview</button>
            </section>
          )}
          {view === "overview" && (loading || detailLoading || (!detail && (projects || []).length > 0)) && !error && <OverviewSkeleton />}
          {view === "overview" && !loading && !detailLoading && !detail && (projects || []).length === 0 && !error && (
            <section className="card"><EmptyState title={user ? "Add your first website" : "No demo projects yet"}>{user ? "Your workspace is empty. Add a website to start monitoring it." : "Demo projects will appear here once they are available."}</EmptyState>{user && <button type="button" className="primary" onClick={() => setView("account")}>Add your website</button>}</section>
          )}
          {view === "overview" && detail && !detailLoading && (
            <>
              <div className="overview-grid">
                <div className="overview-left">
                  <div className="welcome-row status-strip">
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
                      <strong><code>{shortSha(detail?.latest_deployment?.commit_sha)}</code> {detail?.latest_deployment && <small className={`dot ${detail.latest_deployment.smoke_status === "failed" ? "dot-red" : detail.latest_deployment.smoke_status === "passed" ? "dot-green" : "dot-amber"}`} aria-hidden="true" />}</strong></div>
                    <div className="card kpi"><span>Uptime (24h)</span><strong>{fmtPct(health?.uptime_24h)}{notCheckedYet && <small className="muted"> not checked yet</small>}</strong></div>
                    <div className="card kpi"><span>Open incidents</span><strong>{loading || !detail ? "—" : (health?.open_incidents ?? openIncidents.length)} <small className="muted">{openIncidents.length > 0 ? "Investigate" : notCheckedYet ? "Unknown" : "All clear"}</small></strong></div>
                  </section>
                  <section className="card perf-card">
                    <div className="card-head"><h3>Performance</h3></div>
                    {health?.latency_median_ms == null
                      ? <p className="muted">No check data yet. Response-time and error-rate charts appear after the checker records real checks — no sample data is shown.</p>
                      : <ul className="rows"><li><span>Median response (24h)</span><strong className="mono">{fmtMs(health.latency_median_ms)}</strong></li></ul>}
                  </section>
                </div>
                <section className="card map-card">
                  <div className="card-head"><div><h3>Code Maps</h3>
                    <p className="muted small">Real dependency map from the imported repository.</p></div></div>
                  {detail?.github_owner && detail?.github_repo ? (
                    <>
                      <p className="muted">{repoLabel(detail)}</p>
                      <button type="button" className="ghost" onClick={() => setView("code-maps")}>Open code map</button>
                    </>
                  ) : (
                    <p className="muted">No repository is connected to this website monitor, so there is no code map. Health and latency below come from real checks of {detail?.production_url || "the site"}.</p>
                  )}
                </section>
              </div>

              {detail && (
                <div className="chart-monitors-grid">
                  <DeploymentChart projectId={detail.id} onSelectDeployment={setSelectedDeployment} range={range} onRangeChange={setRange} />
                  <section className="card monitors-panel">
                    <div className="card-head"><h3>Monitors</h3>
                      <span className="muted small">{monitors.length} configured</span></div>
                    {monitors.length === 0
                      ? <p className="muted">No monitors are configured for this project yet.</p>
                      : <ul className="monitor-rows">{monitors.map((m) => (
                        <li key={m.id}>
                          <div className="monitor-top">
                            <span><i className={`dot ${m.current_state === "up" ? "dot-green" : m.current_state === "down" ? "dot-red" : "dot-grey"}`} />
                              <strong>{m.name}</strong></span>
                            <StateBadge state={m.current_state} />
                          </div>
                          <HealthGraph checks={checksByMonitor[m.id]} rangeLabel={rangeLabel} />
                          <LatencyStats checks={checksByMonitor[m.id]} />
                          <div className="muted small">{nextCheckLabel(m.last_checked_at)} · last checked {fmtTime(m.last_checked_at)}</div>
                        </li>
                      ))}</ul>}
                    <p className="muted small">Health line and latency are per monitor, from real checks in the {rangeLabel} only. Grey means no check data — never assumed healthy.</p>
                  </section>
                </div>
              )}
              <div className="bottom-grid">
                <section className="card deployments-table-card">
                  <div className="card-head"><h3><span className="head-icon"><Icon name="deployments" size={16} /></span> Recent deployments</h3>
                    <button type="button" className="link-btn" onClick={() => setView("deployments")}>View all</button></div>
                  <div className="table-wrap"><table className="deploy-table">
                    <thead><tr><th>Status</th><th>Service</th><th>Version</th><th>Commit</th><th>Source</th><th>Smoke attempts</th><th>Time</th></tr></thead>
                    <tbody>
                      {deployments.length === 0 && (
                        <tr><td colSpan="7" className="muted">No deployments recorded yet. Real deployment rows appear here once webhook data arrives — no sample rows are shown.</td></tr>
                      )}
                      {deployments.slice(0, 8).map((d) => (
                        <tr key={d.id}>
                          <td data-label="Status"><SmokeBadge status={d.smoke_status} /></td>
                          <td data-label="Service">{detail?.name || "—"}</td>
                          <td data-label="Version">{d.branch || "—"}</td>
                          <td data-label="Commit"><code>{shortSha(d.commit_sha)}</code></td>
                          <td data-label="Source">{d.source || "—"}</td>
                          <td data-label="Smoke attempts">{d.smoke_attempts ?? "—"}</td>
                          <td data-label="Time">{ago(d.deployed_at)}<span className="muted small"> · {fmtTime(d.deployed_at)}</span></td>
                        </tr>
                      ))}
                    </tbody>
                  </table></div>
                </section>

                <section className="card">
                  <div className="card-head"><h3><span className="head-icon"><Icon name="spark" size={16} /></span> AI Investigation <span className="beta">Beta</span></h3>
                    <button type="button" className="link-btn" onClick={() => setView("issues")}>View details</button></div>
                  {openIncidents.length === 0 ? (
                    <>
                      <div className="invest-ok">{notCheckedYet
                        ? "No open incidents — but no check has run yet, so nothing has been verified."
                        : "No open incidents. Monitoring is watching every five minutes."}</div>
                      <p className="muted small">When a check fails twice in a row, an incident opens here with the suspected deployment, changed files and cited evidence.</p>
                    </>
                  ) : (
                    <>
                      <div className="invest-alert">Open incident since {ago(openIncidents[0].opened_at)}
                        {openIncidents[0].suspected_deployment_id ? " — a recent deployment is suspected (not blamed)." : ""}</div>
                      <p className="muted small">Evidence first: changed files, affected modules and citations. AI hypotheses are labelled separately from facts.</p>
                      <button type="button" className="ghost" onClick={() => { setSelectedIncidentId(openIncidents[0].id); setView("issues"); }}>Investigate</button>
                    </>
                  )}
                </section>

                <section className="card health-card">
                  <div className="card-head"><h3><span className="head-icon"><Icon name="heart" size={16} /></span> Project Health</h3>
                    <span className={`status-pill small-pill${health?.state === "down" ? " bad" : notCheckedYet ? "" : " ok"}`}>{health?.state === "down" ? "Degraded" : notCheckedYet ? "Unknown — not checked yet" : "Healthy"}</span></div>
                  <div className="health-body">
                    <div className="health-ring" role="img"
                      aria-label={health?.uptime_24h == null ? "Overall health unknown" : `Overall health ${health.uptime_24h} percent`}>
                      <svg viewBox="0 0 100 100" aria-hidden="true">
                        <circle className="ring-track" cx="50" cy="50" r="42" />
                        <circle className="ring-value" cx="50" cy="50" r="42"
                          strokeDasharray={`${2.64 * Math.min(100, Math.max(0, health?.uptime_24h ?? 0))} 264`} />
                      </svg>
                      <div className="ring-label"><strong>{fmtPct(health?.uptime_24h)}</strong><span>Overall Health</span></div>
                    </div>
                    <ul className="health-stats">
                      <li><span><i className={`dot ${health?.uptime_7d == null ? "dot-grey" : health.uptime_7d >= 99 ? "dot-green" : health.uptime_7d >= 95 ? "dot-amber" : "dot-red"}`} /> Uptime (7d)</span><strong>{fmtPct(health?.uptime_7d)}</strong></li>
                      <li><span><i className={`dot ${health?.uptime_24h == null ? "dot-grey" : health.uptime_24h >= 100 ? "dot-green" : health.uptime_24h >= 95 ? "dot-amber" : "dot-red"}`} /> Error rate (24h)</span><strong>{health?.uptime_24h == null ? "—" : `${(100 - health.uptime_24h).toFixed(2)}%`}</strong></li>
                    </ul>
                  </div>
                </section>
              </div>

              {detail && (
                <div className="project-switch card">
                  <div className="card-head"><h3>Projects</h3>
                    <button type="button" className="ghost" onClick={() => refresh(true)}>Refresh</button></div>
                  <ul className="project-list">
                    {(projects || []).map((p) => (
                      <li key={p.id}><button type="button" className={p.id === selectedId ? "project active" : "project"}
                        onClick={() => { setSelectedId(p.id); window.scrollTo({ top: 0 }); }}>
                        <span className="project-name">{p.name}</span>
                        <span className="project-meta">{repoLabel(p)}</span>
                        <StateBadge state={p.health?.state} /></button></li>
                    ))}
                  </ul>
                </div>
              )}
            </>
          )}

          {view === "projects" && (
            <>
              <h1 className="page-title">Projects</h1>
              <section className="card">
                <div className="card-head"><h3>{user ? "Your projects" : "Demo projects"}</h3>
                  <button type="button" className="ghost" onClick={() => refresh(true)}>Refresh</button></div>
                {loading && <SkeletonRows label="Loading projects" />}
                {(projects || []).length === 0 && !loading && (
                  <EmptyState title={user ? "No websites yet" : "No demo projects yet"}>{user ? "Add your first website from My Websites." : "Demo projects will appear here once they are available."}</EmptyState>
                )}
                <ul className="project-list">
                  {(projects || []).map((p) => (
                    <li key={p.id}><button type="button" className={p.id === selectedId ? "project active" : "project"}
                      onClick={() => { setSelectedId(p.id); window.scrollTo({ top: 0 }); }}>
                      <span className="project-name">{p.name}</span>
                      <span className="project-meta">{repoLabel(p)}</span>
                      <StateBadge state={p.health?.state} /></button></li>
                  ))}
                </ul>
              </section>
              {monitorSection}
            </>
          )}

          {view === "code-maps" && (
            <>
              <h1 className="page-title">Code Maps</h1>
              <section className="card">
                <div className="card-head"><h3>Repository dependency map</h3>
                  <span className="muted small">Real import via the CodeSense engine</span></div>
                <EngineMapPage project={detail} highlightedPaths={highlightedPaths} user={user} onConnected={() => { refresh(); if (selectedId) loadDetail(selectedId); }} onSignIn={() => setView("account")} />
              </section>
            </>
          )}

          {view === "deployments" && !detail && (
            <><h1 className="page-title">Deployments</h1>
              <section className="card">{loading || detailLoading
                ? <SkeletonRows rows={4} label="Loading deployments" />
                : <EmptyState title="No project selected">Select a project to view its deployments.</EmptyState>}</section></>
          )}
          {view === "deployments" && detail && (
            <>
              <h1 className="page-title">Deployments</h1>
              <DeploymentChart projectId={detail.id} onSelectDeployment={setSelectedDeployment} range={range} onRangeChange={setRange} />
              {selectedDeployment?.changed_files?.length > 0 && (
                <p className="muted small">{selectedDeployment.changed_files.length} changed files on the selected deployment.</p>
              )}
              <section className="card">
                <div className="card-head"><h3>Deployment history</h3><span className="muted small">{deployments.length} recorded</span></div>
                <p className="muted small">Smoke checks wait for the deployment to go live, then retry a bounded number of times. A failed smoke check is definite; an incident after a deployment is only suspected.</p>
                {deployments.length === 0 && <EmptyState title="No deployments recorded yet">Deployment history will appear here once real deployment data is available.</EmptyState>}
                {deploymentList}
              </section>
              {monitorSection}
            </>
          )}

          {view === "issues" && (
            <>
              <h1 className="page-title">Issues &amp; Investigation</h1>
              <p className="muted">Evidence is shown separately from AI hypotheses. A suspected deployment is a correlation, not blame.</p>
              {detail ? incidentSection : <section className="card">{loading || detailLoading ? <SkeletonRows label="Loading issues" /> : <EmptyState title="No project selected">Select a project to view its issues.</EmptyState>}</section>}
            </>
          )}

          {view === "repository" && (
            <>
              <h1 className="page-title">Repository</h1>
              {detail ? (
                <section className="card">
                  <div className="card-head"><h3>{repoLabel(detail)}</h3><StateBadge state={health?.state} /></div>
                  <ul className="rows">
                    <li><span>Production URL</span><a href={detail.production_url} target="_blank" rel="noreferrer">{detail.production_url}</a></li>
                    <li><span>Imported commit</span><code>{shortSha(detail.imported_commit_sha)}</code></li>
                    <li><span>Latest deployment</span><code>{shortSha(detail.latest_deployment?.commit_sha)}</code></li>
                    <li><span>Monitors</span><strong>{monitors.length}</strong></li>
                  </ul>
                  {detail.github_owner && detail.github_repo
                    ? <button type="button" className="ghost" onClick={() => setView("code-maps")}>Open code map</button>
                    : <p className="muted small">This is a website monitor without a connected repository.</p>}
                  <h3 className="commits-title">Recent commits</h3>
                  {!commits ? <p className="muted small">Loading recent commits…</p>
                    : commits.commits?.length ? (
                      <ul className="rows commit-rows">{commits.commits.map((c) => (
                        <li key={c.sha}><span><code>{shortSha(c.sha)}</code> {firstLine(c.message)}<span className="muted small"> · {c.author || "unknown"} · {fmtTime(c.date)}</span></span>
                        {c.url && <a href={c.url} target="_blank" rel="noreferrer">View</a>}</li>))}
                      </ul>)
                    : <p className="muted small">{commits.reason || "No recent commits available."}</p>}
                </section>
              ) : <section className="card">{loading || detailLoading ? <SkeletonRows label="Loading repository" /> : <EmptyState title="No project selected yet" />}</section>}
            </>
          )}

          {view === "account" && (
            <>
              <h1 className="page-title">My Websites</h1>
              <AccountPanel
                user={user}
                onAuthChange={handleAuthChange}
                onProjectsChanged={refresh}
                onToast={pushToast}
                onOpenProject={(id) => { setSelectedId(id); setView("overview"); refresh(); }}
              />
            </>
          )}

        </main>
      </div>
      <Toasts toasts={toasts} onDismiss={(id) => setToasts((cur) => cur.filter((t) => t.id !== id))} />
    </div>
  );
}
