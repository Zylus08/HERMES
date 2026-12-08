import { useEffect, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import { SESSION_ENDED, unlock, useResource } from "./api";
import { Applications, Interventions } from "./applications";
import { Intake, Opportunities } from "./opportunities";
import { Candidate, Communications } from "./people";
import { Analytics, Deadlines, Discovery, Health, Overview, Settings } from "./workspaces";
import { CommandPalette, go, routes, type Page, Status } from "./ui";
import "./style.css";

function locationPage() {
  const [key, rawId] = location.hash.slice(1).split("/");
  let id: string | undefined;
  try { id = rawId ? decodeURIComponent(rawId) : undefined; } catch { id = undefined; }
  return { page: Object.hasOwn(routes, key) ? key as Page : "overview" as Page, id };
}
function Workspace({ page, id }: { page: Page; id?: string }) {
  switch (page) {
    case "overview": return <Overview />;
    case "intake": return <Intake />;
    case "opportunities": return <Opportunities id={id} />;
    case "applications": return <Applications id={id} />;
    case "interventions": return <Interventions />;
    case "communications": return <Communications id={id} />;
    case "discovery": return <Discovery />;
    case "candidate": return <Candidate />;
    case "deadlines": return <Deadlines id={id} />;
    case "analytics": return <Analytics />;
    case "settings": return <Settings />;
    case "health": return <Health />;
  }
}
function Frame() {
  const [locationState, setLocationState] = useState(locationPage);
  const [search, setSearch] = useState(false);
  const [menu, setMenu] = useState(false);
  const { page, id } = locationState;
  const health = useResource("settings");
  const initialNavigation = useRef(true);
  useEffect(() => {
    const update = () => { setMenu(false); setLocationState(locationPage()); };
    const keys = (event: KeyboardEvent) => {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "k") {
        event.preventDefault();
        if (!document.querySelector("dialog[open]")) setSearch(true);
      }
      if (event.key === "Escape") setMenu(false);
    };
    window.addEventListener("hashchange", update);
    window.addEventListener("keydown", keys);
    return () => { window.removeEventListener("hashchange", update); window.removeEventListener("keydown", keys); };
  }, []);
  useEffect(() => {
    document.title = routes[page][0] + " · HERMES";
    if (page !== "overview") document.getElementById("workspace-content")?.focus({ preventScroll: true });
    window.scrollTo(0, 0);
    if (initialNavigation.current) initialNavigation.current = false;
    else health.refresh();
  }, [page, id, health.refresh]);
  return <div className="app-shell">
    <a className="skip" href="#workspace-content" onClick={(event) => { event.preventDefault(); document.getElementById("workspace-content")?.focus(); }}>Skip to workspace</a>
    <aside className={menu ? "sidebar open" : "sidebar"} id="workspace-navigation">
      <a href="#overview" className="identity" aria-label="HERMES Mission Control"><span className="wordmark-icon" aria-hidden="true"><i /><i /><i /></span>
        <span><strong>HERMES</strong><small>Career operations</small></span></a>
      <nav aria-label="Primary navigation">
        {["Operations", "Intelligence", "System"].map((group) => <div className="nav-group" key={group}><p>{group}</p>
          {Object.entries(routes).filter(([, route]) => route[2] === group).map(([path, [name, icon]]) =>
            <a href={"#" + path} key={path} aria-current={page === path ? "page" : undefined} onClick={() => setMenu(false)}>
              <span aria-hidden="true">{icon}</span>{name}</a>)}</div>)}
      </nav>
      <button className="sidebar-footer" onClick={() => go("health")}><span className="pulse" aria-hidden="true" /><span>Local workspace<small>127.0.0.1</small></span><span aria-hidden="true">↗</span></button>
    </aside>
    {menu && <button className="menu-mask" aria-label="Close navigation" onClick={() => setMenu(false)} />}
    <div className="main-frame">
      <div className="topbar"><button className="mobile-menu" aria-label="Toggle navigation" aria-expanded={menu} aria-controls="workspace-navigation" onClick={() => setMenu(!menu)}>☰</button>
        <div className="context"><span>NEXUS</span><span aria-hidden="true">/</span><strong>{routes[page][0]}</strong></div>
        <button className="global-search" onClick={() => setSearch(true)} aria-label="Search HERMES"><span aria-hidden="true">⌕</span><span>Search HERMES</span><kbd>Ctrl K</kbd></button>
        <button className="top-status" onClick={() => go("settings")}><Status value={health.data?.stopped ? "Stopped" : health.data ? "Local mode" : "Checking"} /></button>
      </div>
      <main className="workspace" id="workspace-content" tabIndex={-1}><Workspace page={page} id={id} /></main>
    </div>
    {search && <CommandPalette close={() => setSearch(false)} />}
  </div>;
}
function App() {
  const [ready, setReady] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => {
    const expire = () => {
      setReady(false);
      setError("Your local session ended.");
    };
    window.addEventListener(SESSION_ENDED, expire);
    void unlock().then(() => setReady(true)).catch((failure) => setError(failure.message));
    return () => window.removeEventListener(SESSION_ENDED, expire);
  }, []);
  return ready ? <Frame /> : <div className="locked"><div className="identity"><span className="wordmark-icon" aria-hidden="true"><i /><i /><i /></span><strong>HERMES</strong></div>
    <h1>{error ? "Open your local workspace" : "Opening Mission Control"}</h1>
    <p role={error ? "alert" : "status"}>{error || "Checking your local HERMES session…"}</p>{error && <p>Run <code>.\start-hermes.ps1</code> from the HERMES folder. The launcher opens a one-use session in your browser.</p>}</div>;
}

createRoot(document.getElementById("root")!).render(<App />);
