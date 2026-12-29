import { Routes, Route, Navigate, useLocation } from 'react-router-dom'
import { AvatarProvider } from './v2/lib/avatars'
import { Layout } from './v2/components/Layout'
import { ThreadsView } from './v2/views/ThreadsView'
import { HomeView } from './v2/views/HomeView'
import { BotsView } from './v2/views/BotsView'
import { RoutinesView } from './v2/views/RoutinesView'
import { PluginsView } from './v2/views/PluginsView'
import { OperatorView } from './v2/views/OperatorView'
import { SettingsView } from './v2/views/SettingsView'
import { CompanyView } from './v2/views/CompanyView'
import { OnboardingView } from './v2/views/OnboardingView'
import { ROUTE_PATHS, HOME_PATH, legacyPathToCanonical } from './routes'
import './v2/theme.css'

/** Every path that used to exist resolves; the query string is kept. */
function LegacyRedirect() {
  const loc = useLocation()
  const to = legacyPathToCanonical(loc.pathname)
  if (!to) return <Navigate to={HOME_PATH} replace />
  return <Navigate to={{ pathname: to, search: loc.search, hash: loc.hash }} replace />
}

export default function App() {
  return (
    <AvatarProvider>
      <Routes>
        <Route element={<Layout />}>
          <Route index element={<Navigate to={ROUTE_PATHS.work} replace />} />
          <Route path={ROUTE_PATHS.work} element={<ThreadsView />} />
          <Route path={ROUTE_PATHS.new} element={<HomeView />} />
          <Route path={ROUTE_PATHS.team} element={<BotsView />} />
          <Route path={ROUTE_PATHS.schedules} element={<RoutinesView />} />
          <Route path={ROUTE_PATHS.connections} element={<PluginsView />} />
          <Route path={ROUTE_PATHS.company} element={<CompanyView />} />
          <Route path={ROUTE_PATHS.operator} element={<OperatorView />} />
          <Route path={ROUTE_PATHS.settings} element={<SettingsView />} />
          <Route path={ROUTE_PATHS.onboarding} element={<OnboardingView />} />
        </Route>
        <Route path="*" element={<LegacyRedirect />} />
      </Routes>
    </AvatarProvider>
  )
}
