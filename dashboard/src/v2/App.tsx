import { Routes, Route, Link } from "react-router-dom";
import { Layout } from "./components/Layout";
import { BotsView } from "./views/BotsView";
import { ThreadsView } from "./views/ThreadsView";
import { RoutinesView } from "./views/RoutinesView";
import { PluginsView } from "./views/PluginsView";
import { SettingsView } from "./views/SettingsView";

export default function App() {
  return (
    <Routes>
      <Route element={<Layout />}>
        <Route index element={<HomeRedirect />} />
        <Route path="/bots" element={<BotsView />} />
        <Route path="/threads" element={<ThreadsView />} />
        <Route path="/routines" element={<RoutinesView />} />
        <Route path="/plugins" element={<PluginsView />} />
        <Route path="/settings" element={<SettingsView />} />
      </Route>
    </Routes>
  );
}

function HomeRedirect() {
  return (
    <div className="h-full grid place-items-center text-center px-6">
      <div className="max-w-md">
        <div className="text-xs uppercase tracking-widest text-text-muted">v2</div>
        <h1 className="text-2xl font-semibold mt-1">Bot-first control plane</h1>
        <p className="text-text-muted text-sm mt-3">
          Each Bot runs in its own runtime with its own model chain, thinking mode, capabilities,
          and credit balance. Pick one from the sidebar to start.
        </p>
        <div className="mt-5 flex gap-2 justify-center">
          <Link to="/v2/bots" className="px-3 py-1.5 rounded-md bg-accent text-bg text-sm">
            Open Bots
          </Link>
          <Link to="/v2/threads" className="px-3 py-1.5 rounded-md border border-[var(--border)] text-text-muted text-sm">
            Open Threads
          </Link>
        </div>
      </div>
    </div>
  );
}