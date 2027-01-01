import { useCallback, useEffect, useState } from "react";
import { api } from "./api.js";
import FlowMap from "./FlowMap.jsx";

// Code map page: render the flowchart dependency map for the selected
// project's already-imported repository. Read-only for visitors.


export default function EngineMapPage({ project = null, highlightedPaths = [] }) {
  const [state, setState] = useState("idle");
  const [message, setMessage] = useState("");
  const [map, setMap] = useState(null);

  const load = useCallback(() => {
    if (!project?.repository_id) return;
    setState("loading");
    setMessage("Loading code map…");
    api.getCodeMap(project.repository_id)
      .then((body) => {
        setMap(body);
        setState("ready");
        setMessage(
          `${project.github_owner}/${project.github_repo}` +
            (body.imported_commit_sha ? ` at ${body.imported_commit_sha.slice(0, 7)}` : "") +
            ` — ${body.summary?.total_files ?? body.nodes.length} files.`,
        );
      })
      .catch((error) => {
        setState("error");
        setMessage(error.message);
      });
  }, [project?.repository_id, project?.github_owner, project?.github_repo, project?.imported_commit_sha]);
  useEffect(() => { load(); }, [load]);

  if (!project) return <p className="muted">Select a project to view its code map.</p>;
  // URL-only website monitors have no imported repository to map.
  if (!project.repository_id || !project.github_owner || !project.github_repo) {
    return (
      <p className="muted">
        No repository is connected to {project.name}, so there is no code map.
        This project is monitored by website checks of {project.production_url} only.
      </p>
    );
  }

  return (
    <section className="engine-map">
      <h2>Codebase map — {project.github_owner}/{project.github_repo}</h2>
      {message && <p className={state === "error" ? "engine-error" : "status"}>{message}</p>}
      <div className="map-actions"><button type="button" className="ghost" onClick={load} disabled={state === "loading"}>{state === "loading" ? "Refreshing…" : "Refresh map"}</button>
      {project.latest_deployment?.commit_sha && map?.imported_commit_sha && project.latest_deployment.commit_sha !== map.imported_commit_sha && (
        <span className="muted small">Map snapshot {map.imported_commit_sha.slice(0,7)} is older than latest deployment {project.latest_deployment.commit_sha.slice(0,7)} — refresh re-reads the snapshot; re-import is needed for newer code.</span>)}
      </div>
      {map && map.nodes.length > 0 && (
        <FlowMap nodes={map.nodes} edges={map.edges} groups={map.groups} highlightedPaths={highlightedPaths} />
      )}
      {map && map.nodes.length === 0 && <p>No mappable files were found in this repository.</p>}
    </section>
  );
}
