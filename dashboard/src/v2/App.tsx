import { Routes, Route, Link } from "react-router-dom";
import { Layout } from "./components/Layout";
import { HomeView } from "./views/HomeView";
import { BotsView } from "./views/BotsView";
import { ThreadsView } from "./views/ThreadsView";
import { RoutinesView } from "./views/RoutinesView";
import { PluginsView } from "./views/PluginsView";
import { SettingsView } from "./views/SettingsView";
import { OperatorView } from "./views/OperatorView";
import { AvatarProvider } from "./lib/avatars";

export default function App() {
  return (
    // The avatar map is fetched once, here, and shared with every
    // portrait on every screen.
    <AvatarProvider>
      <Routes>
        <Route element={<Layout />}>
          <Route index element={<HomeView />} />
          <Route path="home" element={<HomeView />} />
          <Route path="team" element={<BotsView />} />
          <Route path="bots" element={<BotsView />} />
          <Route path="work" element={<ThreadsView />} />
          <Route path="threads" element={<ThreadsView />} />
          <Route path="schedules" element={<RoutinesView />} />
          <Route path="routines" element={<RoutinesView />} />
          <Route path="connections" element={<PluginsView />} />
          <Route path="plugins" element={<PluginsView />} />
          <Route path="settings" element={<SettingsView />} />
          <Route path="operator" element={<OperatorView />} />
        </Route>
      </Routes>
    </AvatarProvider>
  );
}