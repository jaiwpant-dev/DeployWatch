# DeployWatch Frontend

React + Vite, dashboard-first. Phase 1 slice 2 dashboard shell: project
list, project health (state, uptime, latency median/p95, open incidents),
monitors, incidents, and the deployments timeline list with smoke status.
The Code map view renders the CodeSense engine flowchart for an
imported repository. The deployment chart overlay (Phase 2) and
investigation view (Phase 3) build on this shell. Every control works against the real API; there are
no placeholder buttons.

## Run locally

Start the backend first (see [../backend/README.md](../backend/README.md)),
then:

```bash
cd frontend
npm ci
npm run dev
```

The API base URL comes from `VITE_API_BASE_URL` (see `.env.example`);
the local default is `http://localhost:8000`. If the API requires a write
access key, enter it in the dashboard's "Write access key" panel — it is
stored in this browser's local storage and sent only on writes.

## Build

```bash
npm run build
```
