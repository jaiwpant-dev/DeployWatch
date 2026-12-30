import { useEffect, useRef, useState } from "react";
import FlowMap from "./FlowMap.jsx";

// Code map page: import a public GitHub repository through the engine
// endpoints and render its flowchart dependency map with real data.

const API_BASE = (import.meta.env.VITE_API_BASE_URL || "http://localhost:8000").replace(/\/$/, "");

export default function EngineMapPage({ project = null }) {
  // Reuse the selected project's repository instead of asking for the
  // GitHub URL again; the input stays for mapping a different repo.
  const projectUrl = project ? `https://github.com/${project.github_owner}/${project.github_repo}` : "";
  const autoImportedFor = useRef(null);
  const [githubUrl, setGithubUrl] = useState("");
  const [state, setState] = useState("idle"); // idle | importing | ready | error
  const [message, setMessage] = useState("");
  const [map, setMap] = useState(null);
  const [imported, setImported] = useState(null);

  async function handleSubmit(event, urlOverride = "") {
    event?.preventDefault();
    setState("importing");
    setMessage("Importing repository — this can take a few seconds…");
    setMap(null);
    try {
      const importResponse = await fetch(`${API_BASE}/engine/import`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
        },
        body: JSON.stringify({ github_url: (urlOverride || githubUrl.trim() || projectUrl) }),
      });
      const importBody = await importResponse.json();
      if (!importResponse.ok) {
        throw new Error(
          importBody?.error?.message ?? "Repository import failed.",
        );
      }
      setImported(importBody);
      const mapResponse = await fetch(
        `${API_BASE}/engine/repositories/${importBody.repository_id}/map`,
      );
      const mapBody = await mapResponse.json();
      if (!mapResponse.ok) {
        throw new Error(mapBody?.error?.message ?? "Map could not be built.");
      }
      setMap(mapBody);
      setState("ready");
      setMessage(
        `${importBody.github_owner}/${importBody.github_repo} imported` +
          (importBody.imported_commit_sha
            ? ` at ${importBody.imported_commit_sha.slice(0, 7)}`
            : " (exact commit SHA unresolved)") +
          ` — ${importBody.file_count} files.`,
      );
    } catch (error) {
      setState("error");
      setMessage(error.message);
    }
  }

  useEffect(() => {
    if (projectUrl && autoImportedFor.current !== projectUrl) {
      autoImportedFor.current = projectUrl;
      setGithubUrl(projectUrl);
      handleSubmit(null, projectUrl);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [projectUrl]);

  return (
    <section className="engine-map">
      <h2>Codebase map{project ? ` — ${project.github_owner}/${project.github_repo}` : ""}</h2>
      {project && <p className="muted small">Using the selected project's repository automatically. Paste a different URL only to map another repo.</p>}
      <form onSubmit={handleSubmit}>
        <input
          type="url"
          required
          placeholder="https://github.com/owner/repository"
          value={githubUrl}
          onChange={(event) => setGithubUrl(event.target.value)}
          aria-label="GitHub repository URL"
        />
        <button type="submit" disabled={state === "importing"}>
          {state === "importing" ? "Importing…" : "Import and map"}
        </button>
      </form>
      {message && (
        <p className={state === "error" ? "engine-error" : "status"}>{message}</p>
      )}
      {map && map.nodes.length > 0 && (
        <FlowMap nodes={map.nodes} edges={map.edges} groups={map.groups} />
      )}
      {map && map.nodes.length === 0 && (
        <p>No mappable files were found in this repository.</p>
      )}
      {imported && state === "ready" && (
        <p>
          Repository ID: <code>{imported.repository_id}</code>
        </p>
      )}
    </section>
  );
}
