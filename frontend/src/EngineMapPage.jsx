import { useEffect, useRef, useState } from "react";
import FlowMap from "./FlowMap.jsx";

// Code map page: render the flowchart dependency map for the selected
// project's already-imported repository. Read-only for visitors.

const API_BASE = (import.meta.env.VITE_API_BASE_URL || "http://localhost:8000").replace(/\/$/, "");

export default function EngineMapPage({ project = null }) {
  const loadedFor = useRef(null);
  const [state, setState] = useState("idle");
  const [message, setMessage] = useState("");
  const [map, setMap] = useState(null);

  useEffect(() => {
    if (!project?.repository_id || loadedFor.current === project.repository_id) return;
    loadedFor.current = project.repository_id;
    setState("loading");
    setMap(null);
    setMessage("Loading code map…");
    fetch(`${API_BASE}/engine/repositories/${project.repository_id}/map`)
      .then(async (response) => {
        const body = await response.json();
        if (!response.ok) throw new Error(body?.error?.message ?? "Map could not be built.");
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
  }, [project]);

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
      {map && map.nodes.length > 0 && (
        <FlowMap nodes={map.nodes} edges={map.edges} groups={map.groups} />
      )}
      {map && map.nodes.length === 0 && <p>No mappable files were found in this repository.</p>}
    </section>
  );
}
