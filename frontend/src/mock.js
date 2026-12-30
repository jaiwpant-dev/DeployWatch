// Sample data used only where the backend has no endpoint yet
// (performance series, architecture preview). Kept separate so real
// APIs can replace it without touching components. UI labels it.
export const perfSeries = {
  "1h": [420, 510, 470, 620, 540, 480, 560, 500, 450, 520, 490, 410],
  "6h": [380, 460, 720, 640, 520, 780, 690, 540, 610, 480, 560, 430],
  "24h": [520, 680, 900, 1080, 960, 760, 840, 1020, 880, 700, 820, 640, 560, 720, 610, 480, 540, 460, 410, 380, 340, 320, 300, 280],
  "7d": [640, 820, 760, 980, 870, 720, 690, 810, 940, 780, 660, 590, 540, 610],
  "30d": [720, 680, 840, 790, 920, 860, 740, 690, 810, 760, 640, 580, 620, 540, 500],
};
export const errorSeries = [120, 180, 150, 240, 200, 160, 210, 170, 140, 190, 150, 110, 130, 100, 90, 80, 95, 85, 75, 70, 65, 60, 55, 50];
export const mapNodes = [
  { id: "services", label: "services/", sub: "(Logic)", x: 50, y: 18, kind: "core", detail: "Business logic and service layer modules." },
  { id: "api", label: "api/", sub: "(Routes)", x: 16, y: 42, kind: "related", detail: "HTTP routes and request handlers." },
  { id: "models", label: "models/", sub: "(Data)", x: 84, y: 42, kind: "related", detail: "Data models and schemas." },
  { id: "app", label: "app/", sub: "(Core)", x: 50, y: 58, kind: "core", detail: "Application entry point wiring every module." },
  { id: "utils", label: "utils/", sub: "(Helpers)", x: 24, y: 84, kind: "external", detail: "Shared helpers and utilities." },
  { id: "database", label: "database/", sub: "(ORM)", x: 76, y: 84, kind: "external", detail: "Database access and ORM layer." },
];
export const mapEdges = [["services","app"],["api","app"],["models","app"],["app","utils"],["app","database"]];
export const archNodes = [
  { id: "web", label: "Web App", sub: "(React)", x: 16, y: 24, kind: "core", detail: "Dashboard frontend served from the CDN." },
  { id: "api", label: "API Service", sub: "(FastAPI)", x: 50, y: 24, kind: "core", detail: "DeployWatch backend service." },
  { id: "db", label: "Postgres", sub: "(Supabase)", x: 84, y: 24, kind: "external", detail: "Projects, monitors, incidents, deployments." },
  { id: "checker", label: "Checker", sub: "(Cron)", x: 30, y: 68, kind: "related", detail: "Scheduled monitor checks every five minutes." },
  { id: "engine", label: "CodeSense Engine", sub: "(Import + Map)", x: 70, y: 68, kind: "related", detail: "Repository import, dependency map, investigation evidence." },
];
export const archEdges = [["web","api"],["api","db"],["checker","api"],["api","engine"]];
