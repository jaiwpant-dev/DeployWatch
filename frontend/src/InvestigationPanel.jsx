import { useCallback, useEffect, useState } from "react";
import { api } from "./api.js";

// Investigation panel (Phase 3 shell): consumes the frozen contract
// shape exactly — suspected_deployment_id, compare_range
// {base_sha, head_sha}, changed_files, affected_modules with reasons,
// check_first, citations path:start-end, confidence, explanation /
// llm_available. No data is invented here; every state is honest:
//
// - loading while the latest investigation is fetched
// - 501 investigation_not_available: the service is being connected
// - 404: no investigation is available yet
// - low confidence with empty changed_files (unknown SHAs) says so
// - llm_available false shows deterministic evidence only
//
// Seam for the code flowchart map: changed files are reported up via
// onHighlightPaths, which App holds as `highlightedPaths` state. At
// engine merge that state feeds FlowMap's `highlightedPaths` prop,
// the same way DeploymentChart's onSelectDeployment feeds selection.

function fmtTime(value) {
  if (!value) return "—";
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString();
}
function shortSha(sha) {
  return sha ? sha.slice(0, 7) : "unknown";
}

function ConfidenceBadge({ confidence }) {
  const level = ["low", "medium", "high"].includes(confidence) ? confidence : "low";
  return <span className={`badge badge-confidence-${level}`}>{level} confidence</span>;
}

export default function InvestigationPanel({ incident, deployments, onHighlightPaths, onClose, canRun = false }) {
  // status: loading | unavailable | none | error | ready
  const [status, setStatus] = useState("loading");
  const [investigation, setInvestigation] = useState(null);
  const [error, setError] = useState("");
  const [running, setRunning] = useState(false);
  const [runError, setRunError] = useState("");

  const applyResult = useCallback(
    (body) => {
      setInvestigation(body);
      setStatus("ready");
      if (onHighlightPaths) onHighlightPaths(body.changed_files || []);
    },
    [onHighlightPaths],
  );

  const load = useCallback(async () => {
    setStatus("loading");
    setError("");
    try {
      applyResult(await api.getInvestigation(incident.id));
    } catch (err) {
      if (err.status === 501 || err.code === "investigation_not_available") {
        setStatus("unavailable");
      } else if (err.status === 404) {
        setStatus("none");
      } else {
        setError(err.message);
        setStatus("error");
      }
    }
  }, [incident.id, applyResult]);

  async function run() {
    setRunning(true);
    setRunError("");
    try {
      applyResult(await api.runInvestigation(incident.id));
    } catch (err) {
      setRunError(
        err?.status === 429
          ? "Too many investigation runs. Please wait a few minutes and try again."
          : err?.message || "Investigation could not be run. Please retry.",
      );
    } finally {
      setRunning(false);
    }
  }

  useEffect(() => {
    load();
    return () => {
      if (onHighlightPaths) onHighlightPaths([]);
    };
  }, [load, onHighlightPaths]);


  const suspected = investigation?.suspected_deployment_id
    ? (deployments || []).find((d) => d.id === investigation.suspected_deployment_id)
    : null;
  const changedFiles = investigation?.changed_files || [];
  const affected = investigation?.affected_modules || [];
  const checkFirst = investigation?.check_first || [];
  const citations = investigation?.citations || [];
  const range = investigation?.compare_range || {};

  return (
    <section className="investigation" aria-label="Failure investigation">
      <div className="investigation-head">
        <div>
          <h4>Failure investigation</h4>
          <p className="muted small">
            {incident.closed_at ? "Closed" : "Open"} incident · opened {fmtTime(incident.opened_at)}
            {incident.opening_check?.status_code
              ? ` · opening check returned ${incident.opening_check.status_code}`
              : ""}
            {incident.opening_check?.error_type
              ? ` (${incident.opening_check.error_type})`
              : ""}
          </p>
        </div>
        <div className="investigation-actions">
          {status === "ready" && <ConfidenceBadge confidence={investigation.confidence} />}
          <button type="button" className="ghost" onClick={onClose}>Close</button>
        </div>
      </div>

      {status === "loading" && <p className="muted">Loading investigation…</p>}

      {status === "unavailable" && (
        <div className="investigation-empty">
          <p><strong>Investigation service is being connected.</strong></p>
          <p className="muted">
            Changed files, affected modules, and cited evidence will appear here once the
            engine wiring lands. Nothing is estimated in the meantime — the incident and
            deployment records above are the current evidence.
          </p>
        </div>
      )}

      {status === "none" && (
        <div className="investigation-empty">
          <p className="muted">
            No investigation has run for this incident yet.
            {canRun
              ? " Run one to compare the suspected deployment with the previous one and see changed files, affected modules and cited evidence."
              : " The website owner can run one after signing in; demo incidents are view-only."}
          </p>
          {runError && <p className="banner banner-error" role="alert">{runError}</p>}
          {canRun && (
            <button type="button" className="primary" disabled={running} onClick={run}>
              {running ? "Investigating…" : "Run investigation"}
            </button>
          )}
        </div>
      )}

      {status === "error" && (
        <div className="investigation-empty">
          <p className="banner banner-error">{error || "Investigation could not be loaded."}</p>
          <button type="button" className="ghost" onClick={load}>Try again</button>
        </div>
      )}

      {status === "ready" && investigation && (
        <div className="investigation-body">
          <div className="investigation-summary">
            <div>
              <span className="kpi-label">Suspected deployment</span>
              {investigation.suspected_deployment_id ? (
                <p>
                  <code>{shortSha(suspected?.commit_sha || range.head_sha)}</code>
                  {suspected?.branch ? <span className="muted"> · {suspected.branch}</span> : null}
                  {suspected?.deployed_at
                    ? <span className="muted"> · {fmtTime(suspected.deployed_at)}</span>
                    : null}
                  <span className="badge badge-suspected">suspected</span>
                </p>
              ) : (
                <p className="muted">None — no deployment is suspected for this incident.</p>
              )}
              <p className="muted small">
                Suspected is suspicion, not blame: a third party can also fall.
              </p>
            </div>
            <div>
              <span className="kpi-label">Compare range</span>
              <p>
                <code>{shortSha(range.base_sha)}</code>
                <span className="muted"> → </span>
                <code>{shortSha(range.head_sha)}</code>
              </p>
              <p className="muted small">Previous deployment to suspected deployment.</p>
            </div>
          </div>

          {investigation.llm_available && investigation.explanation ? (
            <div className="investigation-explanation">
              <h5>Hypothesis</h5>
              <p>{investigation.explanation}</p>
            </div>
          ) : (
            <p className="muted small">
              No written hypothesis: the explanation model is unavailable, so this panel
              shows deterministic evidence only.
            </p>
          )}

          {changedFiles.length === 0 ? (
            <div className="investigation-empty">
              <p><strong>No changed files to show.</strong></p>
              <p className="muted">
                {investigation.confidence === "low"
                  ? "Confidence is low because the compare commits are not both known, so the changed-file list cannot be computed honestly."
                  : "The compare range produced no changed files."}
              </p>
            </div>
          ) : (
            <>
              {checkFirst.length > 0 && (
                <div>
                  <h5>Check these files first</h5>
                  <ol className="path-list">
                    {checkFirst.map((path) => (
                      <li key={path}><code>{path}</code></li>
                    ))}
                  </ol>
                </div>
              )}
              <div>
                <h5>Changed files ({changedFiles.length})</h5>
                <ul className="path-list">
                  {changedFiles.map((path) => (
                    <li key={path}><code>{path}</code></li>
                  ))}
                </ul>
                <p className="muted small">
                  These paths feed the flowchart map highlight when the engine map is
                  connected to this dashboard.
                </p>
              </div>
            </>
          )}

          {affected.length > 0 && (
            <div>
              <h5>Affected modules</h5>
              <ul className="rows">
                {affected.map((module) => (
                  <li key={module.path}>
                    <code>{module.path}</code>
                    <span className="muted small">{module.reason}</span>
                  </li>
                ))}
              </ul>
            </div>
          )}

          {citations.length > 0 && (
            <div>
              <h5>Evidence</h5>
              <ul className="path-list">
                {citations.map((citation, index) => (
                  <li key={`${citation.path}-${citation.start_line}-${index}`}>
                    <code>
                      {citation.path}:{citation.start_line}
                      {citation.end_line && citation.end_line !== citation.start_line
                        ? `–${citation.end_line}`
                        : ""}
                    </code>
                  </li>
                ))}
              </ul>
            </div>
          )}

          {runError && <p className="banner banner-error" role="alert">{runError}</p>}
          <div className="investigation-foot">
            <p className="muted small">
              Investigated {fmtTime(investigation.created_at)} · confidence{" "}
              {investigation.confidence || "low"}
            </p>
            {canRun && (
              <button type="button" className="ghost" disabled={running} onClick={run}>
                {running ? "Investigating…" : "Re-run investigation"}
              </button>
            )}
          </div>
        </div>
      )}
    </section>
  );
}
