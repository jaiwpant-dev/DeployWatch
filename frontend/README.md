# DeployWatch Frontend

React + Vite, dashboard-first. Dashboard shell: project list, project
health (state, uptime, latency median/p95, open incidents), monitors,
incidents, and the deployments timeline list with smoke status. Above
the list sits the deployment chart (`src/DeploymentChart.jsx`, SVG, no
chart library): median/p95 latency band with cold-start marks and gaps
preserved, one node per deployment (green only on smoke pass, definite
red only on smoke failure, "suspected" label when an incident followed),
incident markers, and a click-to-select detail with the changed-files
panel. The Code map view renders the CodeSense engine flowchart for an
imported repository; highlighting changed files on it lands with the
investigation wiring (`onSelectDeployment` is the seam), and the
investigation view is Phase 3. Every control works against the real
API; there are no placeholder buttons.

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
