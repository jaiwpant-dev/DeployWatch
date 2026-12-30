import { useEffect, useRef, useState } from "react";
import FlowMap from "./FlowMap.jsx";
import { getAccessKey } from "./api.js";

// Code map page: render the flowchart dependency map with real data.
//
// Reads are public: when a project is selected its repository is
// already imported, so the map is loaded straight from
// GET /engine/repositories/{id}/map — no access key needed.
// Importing a *different* repository is a write (POST /engine/import)
// and stays access-key gated; the stored key from Settings is sent
// when present, and a 401 is explained honestly instead of surfacing
// the raw header error.

const API_BASE = (import.meta.env.VITE_API_BASE_URL || "http://localhost:8000").replace(/\/$/, "");

export default function EngineMapPage({ project = null }) {
  // Reuse the selected project's repository instead of asking for the
  // GitHub URL again; the input stays for mapping a different repo.
  const projectUrl = project ? `https://github.com/${project.github_owner}/${project.github_repo}` : "";
  const autoLoadedFor = useRef(null);
  const [githubUrl, setGithubUrl] = useState("");
  const [state, setState] = useState("idle"); // idle | importing | ready | error
  const [message, setMessage] = useState("");
  const [map, setMap] = useState(null);
  const [imported, setImported] = useState(null);

  async function loadMap(repositoryId, label) {
    const mapResponse = await fetch(
      `${API_BASE}/engine/repositories/${repositoryId}/map`,
    );
    const mapBody = await mapResponse.json();
    if (!mapResponse.ok) {
      throw new Error(mapBody?.error?.message ?? "Map could not be built.");
    }
    setMap(mapBody);
    setState("ready");
    setMessage(
      `${label}` +
        (mapBody.imported_commit_sha
          ? ` at ${mapBody.imported_commit_sha.slice(0, 7)}`
          : " (exact commit SHA unresolved)") +
        ` — ${mapBody.summary?.total_files ?? mapBody.nodes.length} files.`,
    );
  }

  async function handleSubmit(event, urlOverride = "") {
    event?.preventDefault();
    const targetUrl = urlOverride || githubUrl.trim() || projectUrl;
    setState("importing");
    setMap(null);
    try {
      // Selected project's own repo: already imported, public read.
      if (project?.repository_id && targetUrl === projectUrl) {
        setMessage("Loading code map…");
        setImported({ repository_id: project.repository_id });
        await loadMap(
          project.repository_id,
          `${project.github_owner}/${project.github_repo}`,
        );
        return;
      }
      setMessage("Importing repository — this can take a few seconds…");
      const headers = { "Content-Type": "application/json" };
      const accessKey = getAccessKey();
      if (accessKey) headers["X-Access-Key"] = accessKey;
      const importResponse = await fetch(`${API_BASE}/engine/import`, {
        method: "POST",
        headers,
        body: JSON.stringify({ github_url: targetUrl }),
      });
      const importBody = await importResponse.json();
      if (!importResponse.ok) {
        if (importResponse.status === 401 || importResponse.status === 503) {
          throw new Error(
            "Importing a new repository needs the access key — add it in Settings, then try again. Maps of existing projects load without a key.",
          );
        }
        throw new Error(
          importBody?.error?.message ?? "Repository import failed.",
        );
      }
      setImported(importBody);
      await loadMap(
        importBody.repository_id,
        `${importBody.github_owner}/${importBody.github_repo} imported`,
      );
    } catch (error) {
      setState("error");
      setMessage(error.message);
    }
  }

  useEffect(() => {
    if (projectUrl && autoLoadedFor.current !== projectUrl) {
      autoLoadedFor.current = projectUrl;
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
          {state === "importing" ? "Loading…" : "Import and map"}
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
