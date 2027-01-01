import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api } from "./api.js";

// Deployment chart (Phase 2 overlay): one timeline, three honest layers.
//
// - Latency as a median/p95 band. Buckets with no usable samples are
//   gaps in the band, never interpolated. Cold starts are marked, not
//   folded into the band. There is no raw latency line.
// - One node per deployment: green only on smoke pass, definite red
//   only on smoke failure, amber while smoke is pending. A deployment
//   an incident followed carries a "suspected" label — suspicion,
//   never blame.
// - Incident markers on the same timeline.
//
// Clicking a node selects the deployment and shows its detail plus the
// changed-files panel. Highlighting those files on the code flowchart
// map (the FlowMap `highlightedPaths` prop) lands with the engine
// wiring; `onSelectDeployment` is the seam the map will consume.

const WIDTH = 960;
const HEIGHT = 360;
const PAD = { left: 56, right: 34, top: 18, bottom: 64 };
const PLOT_W = WIDTH - PAD.left - PAD.right;
const PLOT_H = HEIGHT - PAD.top - PAD.bottom;
const NODE_Y = PAD.top + PLOT_H + 26;

function fmtTime(value) {
  if (!value) return "—";
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString();
}
function fmtTick(ms, range) {
  const date = new Date(ms);
  return range === "7d" || range === "30d"
    ? date.toLocaleDateString(undefined, { month: "short", day: "numeric" })
    : date.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" });
}
function shortSha(sha) {
  return sha ? sha.slice(0, 7) : "—";
}

// The checker records a fresh check about every five minutes. Poll
// the timeline once a minute so the graph grows on its own — new
// latency points, deployment nodes and smoke verdicts appear without
// a page reload or pressing Refresh.
const AUTO_REFRESH_MS = 60_000;

const NODE_FILL = { passed: "#3FB970", failed: "#E5534B", pending: "#181B1F" };
const NODE_STROKE = { passed: "#3FB970", failed: "#E5534B", pending: "#E0A030" };
const firstLine = (v) => (v ? String(v).split(/\r?\n/)[0].trim() : "");

export default function DeploymentChart({ projectId, onSelectDeployment, range: rangeProp, onRangeChange }) {
  const [rangeState, setRangeState] = useState("1h");
  const range = rangeProp || rangeState;
  const setRange = (v) => { setRangeState(v); onRangeChange?.(v); };
  const [timeline, setTimeline] = useState(null);
  const [selectedId, setSelectedId] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [changed, setChanged] = useState(null);
  const [updatedAt, setUpdatedAt] = useState(null);
  const requestRef = useRef(0);
  const [narrow, setNarrow] = useState(() => typeof window !== "undefined" && window.innerWidth < 640);
  useEffect(() => {
    const onResize = () => setNarrow(window.innerWidth < 640);
    window.addEventListener("resize", onResize);
    return () => window.removeEventListener("resize", onResize);
  }, []);

  const load = useCallback(async (silent = false) => {
    const requestId = ++requestRef.current;
    if (!silent) {
      setLoading(true);
      setError("");
    }
    try {
      const body = await api.getTimeline(projectId, range);
      if (requestRef.current !== requestId) return;
      setTimeline(body);
      setUpdatedAt(new Date());
      setError("");
      // Keep the deployment the user is inspecting; only fall back to
      // the newest node when the selection left the window.
      setSelectedId((current) =>
        body.deployments.some((d) => d.id === current)
          ? current
          : body.deployments[body.deployments.length - 1]?.id || null,
      );
    } catch (err) {
      if (requestRef.current !== requestId) return;
      // A failed background poll keeps the last good graph on screen;
      // the next poll retries. Only a foreground load reports errors.
      if (!silent) {
        setError(err.message);
        setTimeline(null);
      }
    } finally {
      if (requestRef.current === requestId) setLoading(false);
    }
  }, [projectId, range]);

  useEffect(() => {
    load();
  }, [load]);

  // Live growth: silent poll while the tab is visible, plus an
  // immediate catch-up when the user returns to the tab.
  useEffect(() => {
    const tick = () => {
      if (!document.hidden) load(true);
    };
    const timer = setInterval(tick, AUTO_REFRESH_MS);
    const onVisible = () => {
      if (!document.hidden) load(true);
    };
    document.addEventListener("visibilitychange", onVisible);
    return () => {
      clearInterval(timer);
      document.removeEventListener("visibilitychange", onVisible);
    };
  }, [load]);

  const selected = useMemo(
    () => timeline?.deployments.find((d) => d.id === selectedId) || null,
    [timeline, selectedId],
  );

  useEffect(() => {
    if (onSelectDeployment) onSelectDeployment(selected);
  }, [selected, onSelectDeployment]);
  useEffect(() => {
    setChanged(null);
    if (!selected?.id || !projectId) return;
    let cancelled = false;
    api.getChangedFiles(projectId, selected.id)
      .then((body) => { if (!cancelled) setChanged(body); })
      .catch((err) => { if (!cancelled) setChanged({ changed_files: [], reason: err.message }); });
    return () => { cancelled = true; };
  }, [projectId, selected?.id]);

  const geometry = useMemo(() => {
    if (!timeline) return null;
    const start = new Date(timeline.window_start).getTime();
    const end = new Date(timeline.window_end).getTime();
    const x = (value) =>
      PAD.left + ((new Date(value).getTime() - start) / (end - start)) * PLOT_W;
    // Robust scale: one p95 spike must not flatten the whole band.
    // Scale to the upper quartile of p95 values (and at least 1.6x the
    // highest median); rarer spikes clip at the top, labels stay honest.
    const p95s = timeline.latency_buckets.map((b) => b.p95_ms).filter((v) => v != null).sort((a, b) => a - b);
    const medians = timeline.latency_buckets.map((b) => b.median_ms).filter((v) => v != null);
    const q75 = p95s.length ? p95s[Math.min(p95s.length - 1, Math.floor(p95s.length * 0.75))] : 100;
    const yMax = Math.max(120, q75 * 1.2, (medians.length ? Math.max(...medians) : 0) * 1.6);
    const y = (ms) => PAD.top + PLOT_H - (ms / yMax) * PLOT_H;

    // Band segments break at gap buckets (null median/p95).
    const segments = [];
    let current = [];
    for (const bucket of timeline.latency_buckets) {
      if (bucket.median_ms == null || bucket.p95_ms == null) {
        if (current.length) segments.push(current);
        current = [];
      } else {
        const mid =
          (new Date(bucket.bucket_start).getTime() +
            new Date(bucket.bucket_end).getTime()) /
          2;
        current.push({ x: x(mid), median: bucket.median_ms, p95: bucket.p95_ms });
      }
    }
    if (current.length) segments.push(current);

    // Spread clustered deployment nodes (e.g. all in one day at 30D)
    // so every node stays clickable; true time is in the tooltip/detail.
    const nodeX = new Map();
    let lastX = -Infinity;
    [...timeline.deployments].sort((a,b)=>new Date(a.deployed_at)-new Date(b.deployed_at)).forEach((d)=>{
      let cx = Math.max(PAD.left+10, Math.min(WIDTH-PAD.right-10, x(d.deployed_at)));
      if (cx - lastX < 30) cx = Math.min(WIDTH-PAD.right-10, lastX + 30);
      nodeX.set(d.id, cx); lastX = cx;
    });
    const tickCount = narrow ? 4 : 7;
    const ticks = Array.from({ length: tickCount }, (_, i) => start + ((end - start) * i) / (tickCount - 1));
    return { start, end, x, y, yMax, segments, ticks, nodeX };
  }, [timeline, narrow]);

  const hasData =
    timeline &&
    (timeline.deployments.length > 0 ||
      timeline.incidents.length > 0 ||
      timeline.latency_buckets.some((b) => b.check_count > 0));

  return (
    <section className="card chart-card">
      <div className="chart-head">
        <div>
          <h3>Deployment timeline</h3>
          <p className="muted small">
            What happened, and when. Latency is a median/p95 band with cold
            starts marked and gaps shown as gaps. Green means the smoke check
            passed; red means it definitely failed. An incident after a
            deployment is labelled suspected, never blamed.
          </p>
          <p className="muted small" aria-live="polite">
            Live — new checks appear automatically
            {updatedAt
              ? ` · updated ${updatedAt.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit", second: "2-digit" })}`
              : ""}
          </p>
        </div>
        <div className="chart-controls" role="group" aria-label="Timeline range">
          {[["1h","1H"],["24h","24H"],["7d","7D"],["30d","30D"]].map(([value,label]) => (
            <button
              key={value}
              type="button"
              className={range === value ? "active" : ""}
              aria-pressed={range === value}
              onClick={() => setRange(value)}
            >
              {label}
            </button>
          ))}
          <button type="button" className="chart-refresh" onClick={() => load()}>
            Refresh
          </button>
        </div>
      </div>

      {loading && <p className="muted">Loading timeline…</p>}
      {error && <div className="banner banner-error">{error}</div>}
      {!loading && !error && timeline && !hasData && (
        <p className="muted">
          Nothing on this timeline yet. Once monitors record checks and a
          deployment is marked, the latency band, deployment nodes, and any
          incident markers appear here.
        </p>
      )}

      {!loading && !error && timeline && hasData && geometry && (
        <>
          <svg
            className="deployment-chart"
            viewBox={`0 0 ${WIDTH} ${HEIGHT}`}
            role="img"
            aria-label={`Deployment timeline for the last ${range}: ${timeline.deployments.length} deployments, ${timeline.incidents.length} incidents`}
          >
            <defs>
              <clipPath id="chart-plot-clip">
                <rect x={PAD.left} y={PAD.top} width={PLOT_W} height={PLOT_H} />
              </clipPath>
            </defs>
            {/* Latency gridlines */}
            {[0, 0.5, 1].map((fraction) => {
              const ms = geometry.yMax * fraction;
              const yy = geometry.y(ms);
              return (
                <g key={fraction}>
                  <line x1={PAD.left} x2={WIDTH - PAD.right} y1={yy} y2={yy} className="chart-grid" />
                  <text x={PAD.left - 8} y={yy + 4} textAnchor="end" className="chart-label">
                    {Math.round(ms)} ms
                  </text>
                </g>
              );
            })}

            {/* Median/p95 band, broken at gaps */}
            {geometry.segments.map((segment, index) => {
              const top = segment.map((p) => `${p.x},${geometry.y(p.p95)}`).join(" ");
              const bottom = [...segment]
                .reverse()
                .map((p) => `${p.x},${geometry.y(p.median)}`)
                .join(" ");
              const medianLine = segment
                .map((p) => `${p.x},${geometry.y(p.median)}`)
                .join(" ");
              return (
                <g key={index} clipPath="url(#chart-plot-clip)">
                  {segment.length > 1 && (
                    <polygon points={`${top} ${bottom}`} className="chart-band" />
                  )}
                  {segment.length > 1 ? (
                    <polyline points={medianLine} className="chart-median" />
                  ) : (
                    <circle
                      cx={segment[0].x}
                      cy={geometry.y(segment[0].median)}
                      r={3}
                      className="chart-median-dot"
                    />
                  )}
                </g>
              );
            })}

            {/* Latest latency point — the live edge of the graph */}
            {geometry.segments.length > 0 && (() => {
              const lastSegment = geometry.segments[geometry.segments.length - 1];
              const point = lastSegment[lastSegment.length - 1];
              return (
                <circle cx={point.x} cy={geometry.y(point.median)} r={4} className="chart-median-dot">
                  <title>Latest median latency {Math.round(point.median)} ms</title>
                </circle>
              );
            })()}

            {/* Cold-start marks */}
            {timeline.latency_buckets.flatMap((bucket) =>
              bucket.cold_start_marks.map((mark) => (
                <path
                  key={mark}
                  d={`M ${geometry.x(mark)} ${PAD.top + 2} l 5 8 l -10 0 z`}
                  className="chart-cold"
                >
                  <title>Cold start at {fmtTime(mark)} (excluded from the band)</title>
                </path>
              )),
            )}

            {/* Incident markers */}
            {timeline.incidents.map((incident) => {
              const openedX = geometry.x(incident.opened_at);
              if (openedX < PAD.left || openedX > WIDTH - PAD.right) return null;
              return (
                <g key={incident.id}>
                  <line
                    x1={openedX}
                    x2={openedX}
                    y1={PAD.top}
                    y2={NODE_Y}
                    className="chart-incident-line"
                  />
                  <path
                    d={`M ${openedX} ${PAD.top + PLOT_H - 2} l 6 10 l -12 0 z`}
                    className="chart-incident"
                  >
                    <title>
                      Incident opened {fmtTime(incident.opened_at)}
                      {incident.suspected_deployment_id
                        ? " — a recent deployment is suspected"
                        : ""}
                    </title>
                  </path>
                  {incident.closed_at && (
                    <circle
                      cx={geometry.x(incident.closed_at)}
                      cy={PAD.top + PLOT_H - 2}
                      r={3.5}
                      className="chart-incident-closed"
                    >
                      <title>Incident closed {fmtTime(incident.closed_at)}</title>
                    </circle>
                  )}
                </g>
              );
            })}

            {/* Deployment node rail */}
            <line
              x1={PAD.left}
              x2={WIDTH - PAD.right}
              y1={NODE_Y}
              y2={NODE_Y}
              className="chart-rail"
            />
            {timeline.deployments.map((deployment) => {
              const cx = geometry.nodeX.get(deployment.id) ?? geometry.x(deployment.deployed_at);
              const isSelected = deployment.id === selectedId;
              return (
                <g
                  key={deployment.id}
                  className="chart-node"
                  role="button"
                  tabIndex={0}
                  aria-label={`Deployment ${shortSha(deployment.commit_sha)}, smoke ${deployment.smoke_status}${deployment.suspected ? ", suspected" : ""}`}
                  onClick={() => setSelectedId(deployment.id)}
                  onKeyDown={(event) => {
                    if (event.key === "Enter" || event.key === " ") {
                      event.preventDefault();
                      setSelectedId(deployment.id);
                    }
                  }}
                >
                  <title>
                    {shortSha(deployment.commit_sha)} · {fmtTime(deployment.deployed_at)} ·
                    smoke {deployment.smoke_status}
                    {deployment.suspected ? " · suspected" : ""}
                  </title>
                  {deployment.suspected && (
                    <circle cx={cx} cy={NODE_Y} r={13} className="chart-suspected-halo" />
                  )}
                  {isSelected && (
                    <circle cx={cx} cy={NODE_Y} r={11} className="chart-selected-ring" />
                  )}
                  <circle cx={cx} cy={NODE_Y} r={22} fill="transparent" />
                  <circle
                    cx={cx}
                    cy={NODE_Y}
                    r={8}
                    fill={NODE_FILL[deployment.smoke_status] || NODE_FILL.pending}
                    stroke={NODE_STROKE[deployment.smoke_status] || NODE_STROKE.pending}
                    strokeWidth={2.5}
                  />
                  {deployment.suspected && (
                    <text x={cx} y={NODE_Y + 30} textAnchor="middle" className="chart-suspected-label">
                      suspected
                    </text>
                  )}
                </g>
              );
            })}

            {/* Time axis */}
            {geometry.ticks.map((tick, i) => (
              <text
                key={tick}
                x={geometry.x(tick)}
                y={HEIGHT - 8}
                textAnchor={i === 0 ? "start" : i === geometry.ticks.length - 1 ? "end" : "middle"}
                className="chart-label"
              >
                {fmtTick(tick, range)}
              </text>
            ))}
          </svg>

          <ul className="chart-legend muted small">
            <li><span className="legend-node legend-passed" /> Smoke passed</li>
            <li><span className="legend-node legend-failed" /> Smoke failed</li>
            <li><span className="legend-node legend-pending" /> Smoke pending</li>
            <li><span className="legend-suspected" /> Suspected (incident followed)</li>
            <li><span className="legend-incident" /> Incident opened</li>
            <li><span className="legend-cold" /> Cold start</li>
            <li>Band: median to p95 latency</li>
          </ul>

          {selected ? (
            <div className="chart-detail">
              <div>
                <h4>
                  Deployment <code>{shortSha(selected.commit_sha)}</code>
                  {selected.suspected && (
                    <span className="badge badge-smoke-pending">suspected</span>
                  )}
                </h4>
                <p className="muted small">
                  {selected.branch || "—"} · {selected.source} · deployed{" "}
                  {fmtTime(selected.deployed_at)} · smoke {selected.smoke_status}
                  {selected.smoke_checked_at
                    ? ` (checked ${fmtTime(selected.smoke_checked_at)})`
                    : ""}
                </p>
                {firstLine(selected.message || selected.note) && (
                  <p className="muted">{firstLine(selected.message || selected.note)}</p>
                )}
                {selected.suspected && (
                  <p className="muted small">
                    An incident opened after this deployment, so it is labelled
                    suspected. That is suspicion, not blame — investigation
                    checks the evidence before pointing at code.
                  </p>
                )}
              </div>
              <div className="chart-changed">
                <h4>Changed files</h4>
                <p className="muted small">
                  Compared <code>{shortSha(selected.compare_range?.base_sha)}</code>
                  {" → "}
                  <code>{shortSha(selected.compare_range?.head_sha)}</code>
                </p>
                <div className="chart-nav">
                  <button type="button" className="ghost" disabled={timeline.deployments.findIndex(d=>d.id===selected.id)<=0} onClick={()=>{const i=timeline.deployments.findIndex(d=>d.id===selected.id); setSelectedId(timeline.deployments[i-1].id);}}>← Previous deployment</button>
                  <button type="button" className="ghost" disabled={timeline.deployments.findIndex(d=>d.id===selected.id)>=timeline.deployments.length-1} onClick={()=>{const i=timeline.deployments.findIndex(d=>d.id===selected.id); setSelectedId(timeline.deployments[i+1].id);}}>Next deployment →</button>
                </div>
                {!changed ? <p className="muted small">Loading changed files…</p> :
                Array.isArray(changed.changed_files) &&
                changed.changed_files.length > 0 ? (
                  <ul className="smoke-list">
                    {changed.changed_files.map((path) => (
                      <li key={path}>
                        <code>{path}</code>
                      </li>
                    ))}
                  </ul>
                ) : (
                  <p className="muted small">
                    {changed?.reason || "No changed files in this comparison."}
                  </p>
                )}
              </div>
            </div>
          ) : (
            <p className="muted small">
              No deployment in this window. Widen the range or record a
              deployment to see its node here.
            </p>
          )}
        </>
      )}
    </section>
  );
}
