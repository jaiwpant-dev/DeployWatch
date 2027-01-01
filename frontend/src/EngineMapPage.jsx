import { useCallback, useEffect, useState } from "react";
import { api } from "./api.js";
import FlowMap from "./FlowMap.jsx";

// Code map page: flowchart dependency map for the selected project's
// repository. Signed-in owners can connect a GitHub repository to
// their own project; demo projects stay public read-only.

export default function EngineMapPage({ project = null, highlightedPaths = [], user = null, onConnected, onSignIn }) {
  const [state, setState] = useState("idle");
  const [message, setMessage] = useState("");
  const [map, setMap] = useState(null);
  const [githubUrl, setGithubUrl] = useState("");
  const [connecting, setConnecting] = useState(false);
  const [connectError, setConnectError] = useState("");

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

  const connect = async (event) => {
    event.preventDefault();
    const url = githubUrl.trim();
    if (!url || connecting) return;
    setConnecting(true);
    setConnectError("");
    try {
      await api.connectRepository(project.id, url);
      setGithubUrl("");
      onConnected?.();
    } catch (error) {
      setConnectError(error.message);
    } finally {
      setConnecting(false);
    }
  };

  if (!project) return <p className="muted">Select a project to view its code map.</p>;

  const connectForm = user ? (
    <form onSubmit={connect} aria-label="Connect repository">
      <input
        type="url"
        value={githubUrl}
        onChange={(e) => setGithubUrl(e.target.value)}
        placeholder="https://github.com/owner/repository"
        aria-label="GitHub repository URL"
        required
      />
      <button type="submit" disabled={connecting || !githubUrl.trim()}>
        {connecting ? "Connecting…" : "Connect repository"}
      </button>
      {connectError && <p className="engine-error" role="alert">{connectError}</p>}
    </form>
  ) : (
    <p className="muted">
      Sign in to connect your own repository and see its dependency map.{" "}
      <button type="button" className="ghost" onClick={onSignIn}>Sign in</button>
    </p>
  );

  if (!project.repository_id || !project.github_owner || !project.github_repo) {
    return (
      <section className="engine-map">
        <p className="muted">
          No repository is connected to {project.name} yet. Connect a public
          GitHub repository to see its full dependency map — files, imports,
          and how everything connects. Your map stays private to your account.
        </p>
        {connectForm}
      </section>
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
      {user && (
        <details>
          <summary className="muted small">Connect a different repository</summary>
          {connectForm}
        </details>
      )}
    </section>
  );
}
