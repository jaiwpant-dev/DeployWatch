import { useCallback, useEffect, useState } from "react";
import { api, clearToken, getToken, setToken } from "./api.js";
import { EmptyState, Icon, SkeletonRows } from "./ui.jsx";

// Account panel: sign in / create account, add your own website, and
// manage the websites you monitor. Contract:
//   POST /auth/register | /auth/login {email, password} -> {access_token, user}
//   GET  /auth/me (Bearer) -> {user}
//   POST /me/projects {name, url}; GET /me/projects -> {projects, limit}
// The token lives in localStorage (see api.js); logout removes it.
// Health for a new website is honestly "unknown" until its first
// real check runs — nothing here invents a status.

function friendlyError(err, fallback) {
  if (err?.code === "auth_not_configured" || err?.status === 503) {
    return "Accounts are not enabled on this deployment yet. The public dashboard still works; please try again later.";
  }
  if (err?.code === "email_taken") return "An account with this email already exists. Sign in instead.";
  if (err?.code === "invalid_credentials") return "Email or password is incorrect.";
  if (err?.code === "rate_limited" || err?.status === 429) {
    return "Too many attempts. Please wait a few minutes and try again.";
  }
  if (err?.code === "duplicate_project") return "You already monitor this URL.";
  if (err?.code === "project_limit_reached") {
    return err.message || "You have reached the website limit for this account. Remove one before adding another.";
  }
  if (err?.code === "unsafe_url") {
    return "That URL cannot be monitored. Use a public http(s) address — private, local and credential-bearing URLs are rejected.";
  }
  if (err?.status === 422) return err.message || fallback;
  return err?.message || fallback;
}

function fmtTime(v) {
  if (!v) return "—";
  const d = new Date(v);
  return Number.isNaN(d.getTime()) ? "—" : d.toLocaleString();
}

function normalizeUrl(raw) {
  const trimmed = raw.trim();
  if (!trimmed) return null;
  const withScheme = /^https?:\/\//i.test(trimmed) ? trimmed : `https://${trimmed}`;
  try {
    const parsed = new URL(withScheme);
    if (!["http:", "https:"].includes(parsed.protocol) || !parsed.hostname) return null;
    return parsed.toString().replace(/\/$/, "");
  } catch {
    return null;
  }
}

export default function AccountPanel({ user, onAuthChange, onOpenProject, onProjectsChanged, onToast }) {
  const [mode, setMode] = useState("login");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [authBusy, setAuthBusy] = useState(false);
  const [authError, setAuthError] = useState("");
  const [fieldErrors, setFieldErrors] = useState({});
  const [showPassword, setShowPassword] = useState(false);
  const [capsLock, setCapsLock] = useState(false);
  const [notice, setNotice] = useState("");

  const [mine, setMine] = useState(null);
  const [limit, setLimit] = useState(null);
  const [mineError, setMineError] = useState("");
  const [siteName, setSiteName] = useState("");
  const [siteUrl, setSiteUrl] = useState("");
  const [siteRepo, setSiteRepo] = useState("");
  const [adding, setAdding] = useState(false);
  const [addError, setAddError] = useState("");
  const [siteFieldErrors, setSiteFieldErrors] = useState({});
  const [confirmRemoveId, setConfirmRemoveId] = useState(null);
  const [editingId, setEditingId] = useState(null);
  const [editName, setEditName] = useState("");
  const [editUrl, setEditUrl] = useState("");
  const [editBusy, setEditBusy] = useState(false);
  const [editError, setEditError] = useState("");
  const [removingId, setRemovingId] = useState(null);
  const [deploySha, setDeploySha] = useState({});
  const [recordingId, setRecordingId] = useState(null);
  const [githubConfigured, setGithubConfigured] = useState(false);
  const [githubConnection, setGithubConnection] = useState(null);
  const [githubRepos, setGithubRepos] = useState(null);
  const [githubRepo, setGithubRepo] = useState("");
  const [githubName, setGithubName] = useState("");
  const [githubUrl, setGithubUrl] = useState("");
  const [githubBusy, setGithubBusy] = useState(false);
  const [githubError, setGithubError] = useState("");

  const signOut = useCallback((message = "") => {
    // Revoke server-side too; local clear happens regardless.
    api.logout().catch(() => {});
    clearToken();
    setMine(null);
    setLimit(null);
    setPassword("");
    setConfirmRemoveId(null);
    onAuthChange(null);
    if (message) setNotice(message);
  }, [onAuthChange]);

  // If a token survived a reload but the shell has not restored the
  // user yet (or its restore hit a network error), retry here.
  useEffect(() => {
    if (user || !getToken()) return;
    let cancelled = false;
    api.me()
      .then((body) => { if (!cancelled) onAuthChange(body.user); })
      .catch((err) => {
        if (cancelled) return;
        if (err?.status === 401) signOut("Your session has expired. Please sign in again.");
      });
    return () => { cancelled = true; };
  }, [user, onAuthChange, signOut]);

  const loadMine = useCallback(async () => {
    setMineError("");
    try {
      const body = await api.listMyProjects();
      setMine(body.projects || []);
      setLimit(body.limit ?? null);
    } catch (err) {
      if (err?.status === 401) {
        signOut("Your session has expired. Please sign in again.");
        return;
      }
      setMine([]);
      setMineError(friendlyError(err, "Could not load your websites. Please retry."));
    }
  }, [signOut]);

  useEffect(() => {
    if (user) loadMine();
  }, [user, loadMine]);

  useEffect(() => {
    api.githubStatus().then((b) => setGithubConfigured(Boolean(b.configured))).catch(() => {});
    if (/[?&]github=connected/.test(window.location.hash)) {
      window.history.replaceState(null, "", "#/account");
      setNotice("GitHub connected. It stays connected until you disconnect it.");
    }
  }, []);

  useEffect(() => {
    if (!user) { setGithubConnection(null); setGithubRepos(null); return; }
    api.githubConnection()
      .then((b) => setGithubConnection(b))
      .catch(() => setGithubConnection({ connected: false, login: null }));
  }, [user]);

  useEffect(() => {
    if (!user || !githubConnection?.connected) return;
    api.githubRepos()
      .then((body) => {
        setGithubRepos(body.repos || []);
        if (body.repos?.length) {
          setGithubRepo(body.repos[0].full_name);
          setGithubName(body.repos[0].full_name.split("/")[1] || "");
          setGithubUrl(body.repos[0].homepage || "");
        }
      })
      .catch((err) => {
        setGithubError(friendlyError(err, "Could not load GitHub repositories. Please retry."));
        if (err?.code === "github_reconnect_needed" || err?.code === "github_not_connected") {
          setGithubConnection({ connected: false, login: null });
          setGithubRepos(null);
        }
      });
  }, [user, githubConnection?.connected]);

  async function connectGithub() {
    setGithubError("");
    setGithubBusy(true);
    try {
      const body = await api.githubStart();
      window.location.href = body.authorize_url;
    } catch (err) {
      setGithubError(friendlyError(err, "Could not start GitHub connect. Please retry."));
      setGithubBusy(false);
    }
  }

  async function disconnectGithub() {
    setGithubBusy(true);
    setGithubError("");
    try {
      await api.githubDisconnect();
      setGithubConnection({ connected: false, login: null });
      setGithubRepos(null);
      setNotice("GitHub disconnected.");
      onToast?.("GitHub disconnected.");
    } catch (err) {
      setGithubError(friendlyError(err, "Could not disconnect GitHub. Please retry."));
    } finally {
      setGithubBusy(false);
    }
  }

  async function submitGithubSetup(event) {
    event.preventDefault();
    const url = normalizeUrl(githubUrl);
    if (!githubRepo || !githubName.trim() || !url) {
      setGithubError("Pick a repository, give it a name, and enter its public website URL.");
      return;
    }
    setGithubBusy(true);
    setGithubError("");
    try {
      const created = await api.githubSetup(githubRepo, githubName.trim(), url);
      await loadMine();
      onProjectsChanged?.();
      setNotice(`“${created.name}” is set up — monitoring, code map and webhook (${created.webhook}) are live. No manual webhook needed.`);
      onToast?.("GitHub setup complete.");
    } catch (err) {
      setGithubError(friendlyError(err, "GitHub setup failed. Please retry."));
    } finally {
      setGithubBusy(false);
    }
  }

  async function submitAuth(event) {
    event.preventDefault();
    setAuthError("");
    setNotice("");
    const cleanEmail = email.trim().toLowerCase();
    const errors = {};
    if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(cleanEmail)) errors.email = "Enter a valid email address.";
    if (!password) errors.password = "Enter your password.";
    else if (mode === "register" && password.length < 10) errors.password = "Password must be at least 10 characters.";
    setFieldErrors(errors);
    if (Object.keys(errors).length) {
      document.getElementById(errors.email ? "auth-email" : "auth-password")?.focus();
      return;
    }
    setAuthBusy(true);
    try {
      const body = mode === "register"
        ? await api.register(cleanEmail, password)
        : await api.login(cleanEmail, password);
      if (!body?.access_token || !body?.user) {
        throw new Error("The server did not return a session. Please retry.");
      }
      setToken(body.access_token);
      setPassword("");
      onAuthChange(body.user);
      setNotice(mode === "register" ? "Account created. Add your first website below." : "Signed in.");
      onToast?.(mode === "register" ? "Account created. Welcome to DeployWatch." : "Signed in successfully.");
    } catch (err) {
      setAuthError(friendlyError(err, "Could not sign in. Please retry."));
    } finally {
      setAuthBusy(false);
    }
  }

  async function submitSite(event) {
    event.preventDefault();
    setAddError("");
    setNotice("");
    const name = siteName.trim();
    const url = normalizeUrl(siteUrl);
    const errors = {};
    if (!name) errors.name = "Give the website a name.";
    if (!url) errors.url = "Enter a valid public website URL, for example https://example.com.";
    setSiteFieldErrors(errors);
    if (Object.keys(errors).length) {
      document.getElementById(errors.name ? "site-name" : "site-url")?.focus();
      return;
    }
    setAdding(true);
    try {
      const repo = siteRepo.trim();
      if (repo && !/^https:\/\/(www\.)?github\.com\/[^/\s]+\/[^/\s]+/.test(repo)) {
        setSiteFieldErrors({ repo: "Paste a public GitHub repository URL, or leave this blank and connect later from Code Maps." });
        document.getElementById("site-repo")?.focus();
        return;
      }
      const created = await api.createMyProject(name, url, repo || undefined);
      setSiteName("");
      setSiteUrl("");
      setSiteRepo("");
      await loadMine();
      onProjectsChanged?.();
      onToast?.(`“${created.name}” added for monitoring.`);
      setNotice(created.github_owner
        ? `“${created.name}” added with repository ${created.github_owner}/${created.github_repo} connected — open Code Maps to see its dependency map.`
        : `“${created.name}” added. Its first check runs within about five minutes; health stays unknown until then.`);
    } catch (err) {
      if (err?.status === 401) {
        signOut("Your session has expired. Please sign in again.");
        return;
      }
      setAddError(friendlyError(err, "Could not add this website. Please retry."));
    } finally {
      setAdding(false);
    }
  }

  function startEdit(project) {
    setEditingId(project.id);
    setEditName(project.name);
    setEditUrl(project.production_url);
    setEditError("");
    setConfirmRemoveId(null);
  }

  async function submitEdit(event, project) {
    event.preventDefault();
    const name = editName.trim();
    const url = normalizeUrl(editUrl);
    if (!name) { setEditError("Give the website a name."); return; }
    if (!url) { setEditError("Enter a valid public website URL."); return; }
    setEditBusy(true);
    setEditError("");
    try {
      const updated = await api.updateMyProject(project.id, { name, url });
      setEditingId(null);
      await loadMine();
      onProjectsChanged?.();
      setNotice(`“${updated.name}” updated. If the URL changed, health stays unknown until the next real check.`);
      onToast?.(`“${updated.name}” updated.`);
    } catch (err) {
      if (err?.status === 401) { signOut("Your session has expired. Please sign in again."); return; }
      setEditError(friendlyError(err, "Could not update this website. Please retry."));
    } finally { setEditBusy(false); }
  }

  async function removeSite(project) {
    setRemovingId(project.id);
    setMineError("");
    try {
      await api.deleteMyProject(project.id);
      setConfirmRemoveId(null);
      await loadMine();
      onProjectsChanged?.();
      setNotice(`“${project.name}” removed from your websites.`);
      onToast?.(`“${project.name}” removed.`);
    } catch (err) {
      if (err?.status === 401) {
        signOut("Your session has expired. Please sign in again.");
        return;
      }
      setMineError(friendlyError(err, "Could not remove this website. Please retry."));
    } finally {
      setRemovingId(null);
    }
  }

  async function recordDeployment(project) {
    const sha = (deploySha[project.id] ?? project.imported_commit_sha ?? "").trim();
    if (!/^[0-9a-fA-F]{7,64}$/.test(sha)) {
      setMineError("Enter the deployed commit SHA (7-64 hex characters) before recording a deployment.");
      return;
    }
    setRecordingId(project.id);
    setMineError("");
    try {
      await api.recordMyDeployment(project.id, sha);
      onProjectsChanged?.();
      setNotice(`Deployment ${sha.slice(0, 7)} recorded for “${project.name}” — a smoke check runs against the live site, and a later incident can suspect this deployment.`);
      onToast?.("Deployment recorded.");
    } catch (err) {
      if (err?.status === 401) {
        signOut("Your session has expired. Please sign in again.");
        return;
      }
      setMineError(friendlyError(err, "Could not record this deployment. Please retry."));
    } finally {
      setRecordingId(null);
    }
  }

  if (!user) {
    return (
      <section className="card account-card auth-card">
        <div className="card-head">
          <div>
            <h3>Monitor your own website</h3>
            <p className="muted small">
              Create a free account, add your website URL, and DeployWatch checks it
              every five minutes. Health is shown only from real checks.
            </p>
          </div>
        </div>
        {notice && <div className="banner banner-ok" role="status">{notice}</div>}
        <div className="auth-tabs" role="tablist" aria-label="Account">
          <button type="button" role="tab" aria-selected={mode === "login"}
            className={mode === "login" ? "auth-tab active" : "auth-tab"}
            onClick={() => { setMode("login"); setAuthError(""); setFieldErrors({}); }}>Sign in</button>
          <button type="button" role="tab" aria-selected={mode === "register"}
            className={mode === "register" ? "auth-tab active" : "auth-tab"}
            onClick={() => { setMode("register"); setAuthError(""); setFieldErrors({}); }}>Create account</button>
        </div>
        <form className="form auth-form" onSubmit={submitAuth} noValidate>
          <div className="field">
            <label htmlFor="auth-email">Email</label>
            <input id="auth-email" type="email" autoComplete="email" value={email} required
              aria-invalid={fieldErrors.email ? "true" : undefined}
              aria-describedby={fieldErrors.email ? "auth-email-error" : undefined}
              onChange={(e) => { setEmail(e.target.value); setFieldErrors((c) => ({ ...c, email: "" })); }}
              onBlur={() => { if (email && !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email.trim())) setFieldErrors((c) => ({ ...c, email: "Enter a valid email address." })); }}
              placeholder="you@example.com" />
            {fieldErrors.email && <span id="auth-email-error" className="field-error" role="alert">{fieldErrors.email}</span>}
          </div>
          <div className="field">
            <label htmlFor="auth-password">Password</label>
            <div className="password-wrap">
              <input id="auth-password" type={showPassword ? "text" : "password"} value={password} required
                autoComplete={mode === "register" ? "new-password" : "current-password"}
                aria-invalid={fieldErrors.password ? "true" : undefined}
                aria-describedby={[fieldErrors.password && "auth-password-error", mode === "register" && "auth-password-hint", capsLock && "auth-caps"].filter(Boolean).join(" ") || undefined}
                onChange={(e) => { setPassword(e.target.value); setFieldErrors((c) => ({ ...c, password: "" })); }}
                onKeyUp={(e) => setCapsLock(Boolean(e.getModifierState?.("CapsLock")))}
                onBlur={() => setCapsLock(false)}
                placeholder={mode === "register" ? "At least 10 characters" : "Your password"} />
              <button type="button" className="password-toggle"
                aria-label={showPassword ? "Hide password" : "Show password"}
                aria-pressed={showPassword} onClick={() => setShowPassword((v) => !v)}>
                <Icon name={showPassword ? "eye-off" : "eye"} size={17} />
              </button>
            </div>
            {mode === "register" && <span id="auth-password-hint" className="muted small">At least 10 characters. No other composition rules.</span>}
            {capsLock && <span id="auth-caps" className="field-warn">Caps Lock is on.</span>}
            {fieldErrors.password && <span id="auth-password-error" className="field-error" role="alert">{fieldErrors.password}</span>}
          </div>
          {authError && <div className="banner banner-error" role="alert">{authError}</div>}
          <button type="submit" className="primary btn-loading" disabled={authBusy} aria-busy={authBusy}>
            {authBusy && <span className="spinner" aria-hidden="true" />}
            {authBusy ? (mode === "register" ? "Creating account…" : "Signing in…") : mode === "register" ? "Create account" : "Sign in"}
          </button>
          <p className="muted small">
            Your session token is stored in this browser so you stay signed in.
            Your password is never stored here.
          </p>
        </form>
      </section>
    );
  }

  const atLimit = limit != null && mine != null && mine.length >= limit;

  return (
    <div className="account-stack">
      <section className="card account-card">
        <div className="card-head">
          <div>
            <h3>Your account</h3>
            <p className="muted small">Signed in as {user.email}</p>
          </div>
          <button type="button" className="ghost" onClick={() => signOut("Signed out.")}>Log out</button>
        </div>
        {notice && <div className="banner banner-ok" role="status">{notice}</div>}
      </section>

      <section className="card account-card">
        <div className="card-head">
          <div>
            <h3>One-click GitHub setup</h3>
            <p className="muted small">
              Connect GitHub, pick your repository, and DeployWatch creates the
              monitor, code map and webhook automatically — no manual webhook.
            </p>
          </div>
        </div>
        {githubError && <div className="banner banner-error" role="alert">{githubError}</div>}
        {githubConnection?.connected && (
          <p className="muted small">
            GitHub connected{githubConnection.login ? ` as @${githubConnection.login}` : ""} — it
            stays connected until you disconnect.{" "}
            <button type="button" className="ghost" disabled={githubBusy}
              onClick={disconnectGithub}>
              {githubBusy ? "Working…" : "Disconnect GitHub"}
            </button>
          </p>
        )}
        {!githubConnection?.connected && (
          githubConfigured ? (
            <button type="button" className="primary btn-loading" disabled={githubBusy || atLimit}
              onClick={connectGithub} aria-busy={githubBusy}>
              {githubBusy && <span className="spinner" aria-hidden="true" />}
              {githubBusy ? "Opening GitHub…" : "Connect GitHub"}
            </button>
          ) : (
            <p className="muted small">One-click GitHub setup is not enabled on this deployment yet. You can still add a website manually below.</p>
          )
        )}
        {githubConnection?.connected && githubRepos === null && !githubError && (
          <SkeletonRows label="Loading your GitHub repositories" />
        )}
        {githubConnection?.connected && githubRepos !== null && (
          <form className="form add-site-form" onSubmit={submitGithubSetup} noValidate>
            <div className="field">
              <label htmlFor="github-repo">Repository</label>
              <select id="github-repo" value={githubRepo}
                onChange={(e) => {
                  setGithubRepo(e.target.value);
                  const repo = githubRepos.find((r) => r.full_name === e.target.value);
                  setGithubName(e.target.value.split("/")[1] || "");
                  if (repo?.homepage) setGithubUrl(repo.homepage);
                }}>
                {githubRepos.map((repo) => (
                  <option key={repo.full_name} value={repo.full_name}>
                    {repo.full_name}{repo.private ? " (private)" : ""}
                  </option>
                ))}
              </select>
              {githubRepos.length === 0 && (
                <span className="muted small">No repositories with admin access found on this GitHub account.</span>
              )}
            </div>
            <div className="field">
              <label htmlFor="github-name">Website name</label>
              <input id="github-name" value={githubName} maxLength={200}
                onChange={(e) => setGithubName(e.target.value)} placeholder="My portfolio" />
            </div>
            <div className="field">
              <label htmlFor="github-url">Website URL</label>
              <input id="github-url" value={githubUrl} inputMode="url"
                onChange={(e) => setGithubUrl(e.target.value)} placeholder="https://example.com" />
            </div>
            <button type="submit" className="primary btn-loading"
              disabled={githubBusy || githubRepos.length === 0} aria-busy={githubBusy}>
              {githubBusy && <span className="spinner" aria-hidden="true" />}
              {githubBusy ? "Setting up…" : "Set up monitoring"}
            </button>
          </form>
        )}
      </section>

      <section className="card account-card">
        <div className="card-head">
          <div>
            <h3>Add a website</h3>
            <p className="muted small">
              DeployWatch checks the URL every five minutes and records real up/down
              history. {limit != null && mine != null
                ? `You monitor ${mine.length} of ${limit} websites on this account.`
                : ""}
            </p>
          </div>
        </div>
        <form className="form add-site-form" onSubmit={submitSite} noValidate>
          <div className="field">
            <label htmlFor="site-name">Website name</label>
            <input id="site-name" value={siteName}
              aria-invalid={siteFieldErrors.name ? "true" : undefined}
              aria-describedby={siteFieldErrors.name ? "site-name-error" : undefined}
              onChange={(e) => { setSiteName(e.target.value); setSiteFieldErrors((c) => ({ ...c, name: "" })); }}
              placeholder="My portfolio" maxLength={200} disabled={atLimit} />
            {siteFieldErrors.name && <span id="site-name-error" className="field-error" role="alert">{siteFieldErrors.name}</span>}
          </div>
          <div className="field">
            <label htmlFor="site-url">Website URL</label>
            <input id="site-url" value={siteUrl}
              aria-invalid={siteFieldErrors.url ? "true" : undefined}
              aria-describedby={siteFieldErrors.url ? "site-url-error site-url-hint" : "site-url-hint"}
              onChange={(e) => { setSiteUrl(e.target.value); setSiteFieldErrors((c) => ({ ...c, url: "" })); }}
              placeholder="https://example.com" inputMode="url" disabled={atLimit} />
            <span id="site-url-hint" className="muted small">Public http(s) URLs only. If you omit the scheme, https:// is assumed.</span>
            {siteFieldErrors.url && <span id="site-url-error" className="field-error" role="alert">{siteFieldErrors.url}</span>}
          </div>
          <div className="field">
            <label htmlFor="site-repo">GitHub repository (optional)</label>
            <input id="site-repo" value={siteRepo}
              aria-invalid={siteFieldErrors.repo ? "true" : undefined}
              aria-describedby={siteFieldErrors.repo ? "site-repo-error site-repo-hint" : "site-repo-hint"}
              onChange={(e) => { setSiteRepo(e.target.value); setSiteFieldErrors((c) => ({ ...c, repo: "" })); }}
              placeholder="https://github.com/owner/repository" inputMode="url" disabled={atLimit} />
            <span id="site-repo-hint" className="muted small">Public repositories only — connecting enables the Code Maps dependency map. You can also connect later from Code Maps.</span>
            {siteFieldErrors.repo && <span id="site-repo-error" className="field-error" role="alert">{siteFieldErrors.repo}</span>}
          </div>
          {addError && <div className="banner banner-error" role="alert">{addError}</div>}
          {atLimit && (
            <p className="muted small">
              You have reached the limit of {limit} websites. Remove one below before adding another.
            </p>
          )}
          <button type="submit" className="primary btn-loading" disabled={adding || atLimit} aria-busy={adding}>
            {adding && <span className="spinner" aria-hidden="true" />}
            {adding ? (siteRepo.trim() ? "Importing repository…" : "Adding website…") : "Add website"}
          </button>
        </form>
      </section>

      <section className="card account-card">
        <div className="card-head">
          <h3>My websites</h3>
          <button type="button" className="ghost" onClick={loadMine}>Refresh</button>
        </div>
        {mineError && <div className="banner banner-error" role="alert">{mineError}</div>}
        {mine === null && !mineError && <SkeletonRows label="Loading your websites" />}
        {mine !== null && mine.length === 0 && !mineError && (
          <EmptyState title="No websites yet">Add your first website above — its health stays unknown until the first real check runs.</EmptyState>
        )}
        {mine !== null && mine.length > 0 && (
          <ul className="rows my-sites">
            {mine.map((project) => {
              const state = project.health?.state || "unknown";
              const monitor = project.monitors?.[0];
              const checked = state !== "unknown" && project.health?.uptime_24h != null;
              return (
                <li key={project.id}>
                  <div className="my-site-main">
                    <strong>{project.name}</strong>
                    <a href={project.production_url} target="_blank" rel="noreferrer">{project.production_url}</a>
                    {project.github_owner && project.github_repo && (
                      <span className="muted small">Repo connected: {project.github_owner}/{project.github_repo}</span>
                    )}
                    <span className="muted small">
                      {checked
                        ? `Uptime (24h) ${project.health.uptime_24h}%`
                          + (project.health.latency_median_ms != null
                            ? ` · median ${project.health.latency_median_ms}ms` : "")
                        : "Not checked yet — health unknown"}
                      {monitor?.last_checked_at
                        ? ` · last checked ${fmtTime(monitor.last_checked_at)}`
                        : " · awaiting first check"}
                    </span>
                  </div>
                  <span className={`badge badge-${state}`}>{state}</span>
                  <div className="my-site-actions">
                    <button type="button" className="ghost" onClick={() => onOpenProject?.(project.id)}>
                      Open dashboard
                    </button>
                    <button type="button" className="link-btn" onClick={() => startEdit(project)}>Edit</button>
                    {project.github_owner && (
                      <span className="record-deployment">
                        <input
                          aria-label={`Deployed commit SHA for ${project.name}`}
                          placeholder="Deployed commit SHA"
                          value={deploySha[project.id] ?? project.imported_commit_sha ?? ""}
                          onChange={(e) => setDeploySha((cur) => ({ ...cur, [project.id]: e.target.value }))}
                        />
                        <button type="button" className="ghost"
                          disabled={recordingId === project.id}
                          onClick={() => recordDeployment(project)}>
                          {recordingId === project.id ? "Recording…" : "Record deployment"}
                        </button>
                      </span>
                    )}
                    {confirmRemoveId === project.id ? (
                      <>
                        <button type="button" className="ghost danger"
                          disabled={removingId === project.id}
                          onClick={() => removeSite(project)}>
                          {removingId === project.id ? "Removing…" : "Confirm remove"}
                        </button>
                        <button type="button" className="link-btn"
                          onClick={() => setConfirmRemoveId(null)}>Cancel</button>
                      </>
                    ) : (
                      <button type="button" className="link-btn"
                        onClick={() => setConfirmRemoveId(project.id)}>Remove</button>
                    )}
                  </div>
                  {editingId === project.id && (
                    <form className="form edit-site-form" onSubmit={(e) => submitEdit(e, project)} noValidate>
                      <div className="field">
                        <label htmlFor={`edit-name-${project.id}`}>Website name</label>
                        <input id={`edit-name-${project.id}`} value={editName} maxLength={200}
                          onChange={(e) => setEditName(e.target.value)} />
                      </div>
                      <div className="field">
                        <label htmlFor={`edit-url-${project.id}`}>Website URL</label>
                        <input id={`edit-url-${project.id}`} value={editUrl} inputMode="url"
                          onChange={(e) => setEditUrl(e.target.value)} />
                      </div>
                      {editError && <div className="banner banner-error" role="alert">{editError}</div>}
                      <div className="my-site-actions">
                        <button type="submit" className="primary" disabled={editBusy}>
                          {editBusy ? "Saving…" : "Save changes"}
                        </button>
                        <button type="button" className="link-btn" onClick={() => setEditingId(null)}>Cancel</button>
                      </div>
                    </form>
                  )}
                </li>
              );
            })}
          </ul>
        )}
      </section>
    </div>
  );
}
