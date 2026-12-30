# DeployWatch Frontend

React + Vite, dashboard-first. Dashboard shell: project list, project
health (state, uptime, latency median/p95, open incidents), monitors,
incidents, and the deployments timeline list with smoke status. Above
the list sits the deployment chart (`src/DeploymentChart.jsx`, SVG, no
chart library): median/p95 latency band with cold-start marks and gaps
preserved, one node per deployment (green only on smoke pass, definite
red only on smoke failure, "suspected" label when an incident followed),
incident markers, and a click-to-select detail with the changed-files
panel. Highlighting changed files on the code flowchart map lands with
the engine wiring (`onSelectDeployment` is the seam). Selecting an
incident opens the investigation panel (`src/InvestigationPanel.jsx`),
which consumes the frozen contract shape: suspected deployment,
compare range, changed files, affected modules with reasons,
check-first order, citations, and confidence. Until the investigation
service is wired in the API answers `501 investigation_not_available`
and the panel says so honestly; changed files feed the dashboard's
`highlightedPaths` state, the seam FlowMap consumes at engine merge.
Every control works against the real API; there are no placeholder
buttons.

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
