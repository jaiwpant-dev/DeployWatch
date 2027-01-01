import { useMemo } from "react";

// Health line + latency stats from real monitor checks only.
//
// Honesty rules (same as the backend health summary):
// - Only regular checks count. Smoke checks (is_smoke) never enter
//   health or latency evidence.
// - Up is green, down is red, and unknown is grey: no checks yet, a
//   single check, and gaps where the checker did not run are shown
//   as grey, never interpolated into a healthy-looking line.
// - Latency uses successful, non-cold-start checks only; failed and
//   cold-start checks are counted and named, not silently dropped.

const CHECK_INTERVAL_MS = 5 * 60 * 1000;
// More than three missed 5-minute slots is a data gap, not uptime.
const GAP_THRESHOLD_MS = 3 * CHECK_INTERVAL_MS;

function regularChecks(checks) {
  if (!Array.isArray(checks)) return null;
  return checks
    .filter((c) => c && !c.is_smoke && c.checked_at && !Number.isNaN(new Date(c.checked_at).getTime()))
    .slice()
    .sort((a, b) => new Date(a.checked_at) - new Date(b.checked_at));
}

function fmtTime(v) {
  if (!v) return "—";
  const d = new Date(v);
  return Number.isNaN(d.getTime()) ? "—" : d.toLocaleString();
}
const fmtMs = (v) => (v == null ? "—" : `${Math.round(v)}ms`);

export function HealthGraph({ checks, rangeLabel = "selected range" }) {
  const data = useMemo(() => regularChecks(checks), [checks]);

  if (data === null) {
    return <div className="health-graph-empty muted small">Loading check history…</div>;
  }
  if (data.length === 0) {
    return (
      <div className="health-graph">
        <svg className="health-line" viewBox="0 0 640 96" role="img"
          aria-label="Health unknown: no checks recorded in the selected range">
          <line x1="8" x2="632" y1="48" y2="48" className="health-seg-unknown" />
        </svg>
        <div className="health-legend muted small">
          <span><i className="legend-swatch legend-unknown" />Unknown — no checks recorded yet in the {rangeLabel}. Health is not assumed.</span>
        </div>
      </div>
    );
  }

  const up = data.filter((c) => c.ok).length;
  const down = data.length - up;
  const passedPct = Math.round((up / data.length) * 1000) / 10;
  const last = data[data.length - 1];

  // Geometry: time on x (real timestamps, so gaps take real width),
  // state on y — up near the top, down near the bottom.
  const W = 640, H = 96, PAD = 8;
  const yUp = 18, yDown = H - 18, yMid = H / 2;
  const t0 = new Date(data[0].checked_at).getTime();
  const t1 = new Date(last.checked_at).getTime();
  const span = Math.max(t1 - t0, CHECK_INTERVAL_MS);
  const x = (c) => PAD + ((new Date(c.checked_at).getTime() - t0) / span) * (W - PAD * 2);
  const y = (c) => (c.ok ? yUp : yDown);

  // Build step segments between consecutive checks. A segment takes
  // the state of the check it starts from; a long silence between
  // checks becomes a grey gap band and breaks the line.
  const segments = [];
  const gaps = [];
  for (let i = 0; i < data.length - 1; i += 1) {
    const a = data[i];
    const b = data[i + 1];
    const dt = new Date(b.checked_at).getTime() - new Date(a.checked_at).getTime();
    if (dt > GAP_THRESHOLD_MS) {
      gaps.push({ x1: x(a), x2: x(b) });
      segments.push({ d: `M ${x(a)} ${y(a)} L ${x(a)} ${yMid}`, cls: "health-seg-unknown", key: `g${i}a` });
      segments.push({ d: `M ${x(a)} ${yMid} L ${x(b)} ${yMid}`, cls: "health-seg-unknown", key: `g${i}b` });
      segments.push({ d: `M ${x(b)} ${yMid} L ${x(b)} ${y(b)}`, cls: "health-seg-unknown", key: `g${i}c` });
    } else {
      segments.push({
        d: `M ${x(a)} ${y(a)} L ${x(b)} ${y(a)} L ${x(b)} ${y(b)}`,
        cls: a.ok ? "health-seg-up" : "health-seg-down",
        key: `s${i}`,
      });
    }
  }
  // Markers: every failed check, plus the latest check. Successful
  // checks are the green line itself; marking all of them would bury it.
  const markers = data.filter((c, i) => !c.ok || i === data.length - 1);

  const summary = `Health from ${data.length} real checks in the ${rangeLabel}: `
    + `${up} passed, ${down} failed`
    + (gaps.length ? `, ${gaps.length} gap${gaps.length === 1 ? "" : "s"} with no check data` : "")
    + `. Latest check ${last.ok ? "passed" : "failed"} at ${fmtTime(last.checked_at)}.`;

  return (
    <div className="health-graph">
      <svg className="health-line" viewBox={`0 0 ${W} ${H}`} role="img" aria-label={summary}>
        <line x1={PAD} x2={W - PAD} y1={yUp} y2={yUp} className="health-rail" />
        <line x1={PAD} x2={W - PAD} y1={yDown} y2={yDown} className="health-rail" />
        {gaps.map((g, i) => (
          <rect key={i} x={g.x1} y={6} width={Math.max(1, g.x2 - g.x1)} height={H - 12} className="health-gap" />
        ))}
        {data.length === 1 && (
          <line x1={PAD} x2={W - PAD} y1={yMid} y2={yMid} className="health-seg-unknown" />
        )}
        {segments.map((s) => <path key={s.key} d={s.d} className={s.cls} />)}
        {markers.map((c, i) => (
          <circle key={i} cx={x(c)} cy={y(c)} r={c === last ? 3.4 : 2.6}
            className={c.ok ? "health-dot-up" : "health-dot-down"}>
            <title>{`${c.ok ? "Passed" : "Failed"} · ${fmtTime(c.checked_at)}`
              + (c.status_code != null ? ` · status ${c.status_code}` : "")
              + (c.latency_ms != null ? ` · ${fmtMs(c.latency_ms)}` : "")
              + (c.cold_start ? " · cold start" : "")
              + (c.error_type ? ` · ${c.error_type}` : "")}</title>
          </circle>
        ))}
      </svg>
      <div className="health-legend muted small">
        <span><i className="legend-swatch legend-up" />Up</span>
        <span><i className="legend-swatch legend-down" />Down</span>
        <span><i className="legend-swatch legend-unknown" />Unknown / no data</span>
        <span className="health-legend-note">
          {up}/{data.length} checks passed ({passedPct}%)
          {gaps.length > 0 && ` · ${gaps.length} gap${gaps.length === 1 ? "" : "s"} with no checks`}
          {data.length === 1 && " · one check so far, no trend yet"}
        </span>
      </div>
      <div className="health-axis muted small">
        <span>{fmtTime(data[0].checked_at)}</span>
        <span>Latest: {last.ok ? "passed" : "failed"} · {fmtTime(last.checked_at)}</span>
      </div>
    </div>
  );
}

function median(sorted) {
  const mid = Math.floor(sorted.length / 2);
  return sorted.length % 2 ? sorted[mid] : (sorted[mid - 1] + sorted[mid]) / 2;
}
function percentile95(sorted) {
  // Nearest-rank: the value at or below which 95% of checks fell.
  return sorted[Math.max(0, Math.ceil(0.95 * sorted.length) - 1)];
}

export function LatencyStats({ checks }) {
  const data = useMemo(() => regularChecks(checks), [checks]);

  if (data === null) {
    return <div className="latency-stats muted small">Loading response times…</div>;
  }
  const usable = data.filter((c) => c.ok && !c.cold_start && c.latency_ms != null);
  const failed = data.filter((c) => !c.ok).length;
  const cold = data.filter((c) => c.ok && c.cold_start).length;

  if (usable.length === 0) {
    return (
      <div className="latency-stats">
        <p className="muted small">
          {data.length === 0
            ? "No response-time data yet. Latest, median and p95 appear after the first successful check."
            : `No successful check latency yet (${failed} failed${cold ? `, ${cold} cold-start` : ""} of ${data.length} checks). Nothing is estimated.`}
        </p>
      </div>
    );
  }

  const values = usable.map((c) => c.latency_ms).slice().sort((a, b) => a - b);
  const latest = usable[usable.length - 1];
  const stats = [
    ["Latest", fmtMs(latest.latency_ms)],
    ["Median", fmtMs(median(values))],
    ["p95", fmtMs(percentile95(values))],
  ];
  return (
    <div className="latency-stats">
      <dl className="latency-grid">
        {stats.map(([label, value]) => (
          <div key={label} className="latency-stat">
            <dt>{label}</dt>
            <dd>{value}</dd>
          </div>
        ))}
      </dl>
      <p className="muted small">
        From {usable.length} successful check{usable.length === 1 ? "" : "s"}
        {failed > 0 && ` · ${failed} failed excluded`}
        {cold > 0 && ` · ${cold} cold-start excluded`}
        {` · latest successful check ${fmtTime(latest.checked_at)}`}
      </p>
    </div>
  );
}

export default HealthGraph;
