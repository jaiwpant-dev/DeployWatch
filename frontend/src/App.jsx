import EngineMapPage from "./EngineMapPage.jsx";

export default function App() {
  return (
    <main className="page">
      <h1>DeployWatch</h1>
      <p className="tagline">
        When a deployment breaks your site, see which deployment did it, which
        files changed, and which modules were affected — with evidence.
      </p>
      <p className="status">
        Phase 1: DeployWatch core and the CodeSense engine spike are in
        progress. The dashboard arrives with the core slice.
      </p>
      <EngineMapPage />
    </main>
  );
}
