import React from "react";
import { createRoot } from "react-dom/client";
import App from "./App.jsx";
import CleanupPanel from "./CleanupPanel.jsx";
import "./styles.css";
import "./cleanup.css";

createRoot(document.getElementById("root")).render(
  <React.StrictMode>
    <CleanupPanel />
    <App />
  </React.StrictMode>,
);
