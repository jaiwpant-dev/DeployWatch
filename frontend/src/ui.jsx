// Shared presentational primitives: inline SVG icons (no icon
// dependency), toast notifications, empty states and skeletons.
// No data or business logic lives here.

const PATHS = {
  overview: <><rect x="3" y="3" width="7" height="9" rx="1.5" /><rect x="14" y="3" width="7" height="5" rx="1.5" /><rect x="14" y="12" width="7" height="9" rx="1.5" /><rect x="3" y="16" width="7" height="5" rx="1.5" /></>,
  projects: <><path d="M12 3l9 5-9 5-9-5 9-5z" /><path d="M3 13l9 5 9-5" /></>,
  "code-maps": <><circle cx="6" cy="6" r="2.5" /><circle cx="6" cy="18" r="2.5" /><circle cx="18" cy="8" r="2.5" /><path d="M6 8.5v7M18 10.5c0 4-6 3.5-9.5 5" /></>,
  deployments: <><path d="M5 12h14M13 6l6 6-6 6" /></>,
  issues: <><circle cx="12" cy="12" r="9" /><circle cx="12" cy="12" r="3" /></>,
  repository: <><path d="M5 4a2 2 0 0 1 2-2h13v18H7a2 2 0 0 0-2 2V4z" /><path d="M5 20a2 2 0 0 1 2-2h13" /></>,
  account: <><rect x="3" y="4" width="18" height="14" rx="2" /><path d="M3 9h18M7 21h10" /></>,
  search: <><circle cx="11" cy="11" r="7" /><path d="M20 20l-3.5-3.5" /></>,
  bell: <><path d="M18 16v-5a6 6 0 1 0-12 0v5l-2 3h16l-2-3z" /><path d="M10 21a2.2 2.2 0 0 0 4 0" /></>,
  refresh: <><path d="M20 12a8 8 0 1 1-2.3-5.6" /><path d="M20 3v4h-4" /></>,
  menu: <><path d="M4 7h16M4 12h16M4 17h16" /></>,
  close: <><path d="M6 6l12 12M18 6L6 18" /></>,
  chevron: <><path d="M6 9l6 6 6-6" /></>,
  swap: <><path d="M8 5L4 9l4 4M4 9h16M16 15l4 4-4 4M20 19H4" transform="translate(0,-2)" /></>,
  eye: <><path d="M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12z" /><circle cx="12" cy="12" r="3" /></>,
  "eye-off": <><path d="M4 4l16 16" /><path d="M9.9 6.2A9.6 9.6 0 0 1 12 6c6 0 9.5 6 9.5 6a17.6 17.6 0 0 1-3.3 3.7M6 8.5A16.8 16.8 0 0 0 2.5 12S6 18 12 18c1.2 0 2.3-.2 3.3-.6" /></>,
  check: <><path d="M4 12.5l5 5L20 6.5" /></>,
  alert: <><path d="M12 4L2.5 20h19L12 4z" /><path d="M12 10v4M12 17.5v.5" /></>,
  spark: <><path d="M12 3l1.8 5.2L19 10l-5.2 1.8L12 17l-1.8-5.2L5 10l5.2-1.8L12 3z" /><path d="M19 15l.9 2.1L22 18l-2.1.9L19 21l-.9-2.1L16 18l2.1-.9L19 15z" /></>,
  heart: <><path d="M12 20.5S4 15.5 4 9.8A4.4 4.4 0 0 1 12 7a4.4 4.4 0 0 1 8 2.8c0 5.7-8 10.7-8 10.7z" /><path d="M6.5 12h3l1.5-3 2 5 1.5-2h3" /></>,
  inbox: <><path d="M3 13l3-8h12l3 8v6a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1v-6z" /><path d="M3 13h6l1.5 2h3L15 13h6" /></>,
};

export function Icon({ name, size = 17 }) {
  return (
    <svg className="icon" width={size} height={size} viewBox="0 0 24 24" fill="none"
      stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round"
      aria-hidden="true" focusable="false">{PATHS[name] || PATHS.overview}</svg>
  );
}

export function Toasts({ toasts, onDismiss }) {
  if (!toasts.length) return null;
  return (
    <div className="toast-stack" aria-live="polite">
      {toasts.map((t) => (
        <div key={t.id} className={`toast toast-${t.kind}`} role="status">
          <Icon name={t.kind === "error" ? "alert" : "check"} size={16} />
          <span>{t.message}</span>
          <button type="button" className="toast-close" aria-label="Dismiss notification"
            onClick={() => onDismiss(t.id)}><Icon name="close" size={14} /></button>
        </div>
      ))}
    </div>
  );
}

export function EmptyState({ title, children, action }) {
  return (
    <div className="empty-state">
      <span className="empty-icon"><Icon name="inbox" size={20} /></span>
      <strong>{title}</strong>
      {children && <p className="muted small">{children}</p>}
      {action}
    </div>
  );
}

export function SkeletonRows({ rows = 3, label = "Loading" }) {
  return (
    <div aria-busy="true" aria-label={label}>
      {Array.from({ length: rows }, (_, i) => (
        <div key={i} className="skeleton skeleton-row" aria-hidden="true" />
      ))}
      <p className="muted small">{label}…</p>
    </div>
  );
}
