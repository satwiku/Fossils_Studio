import { Suspense, lazy, type ReactNode } from 'react'
import { Navigate, Route, Routes, useLocation } from 'react-router-dom'
import { Layout } from './components/Layout'
import { Checks } from './pages/Checks'
import { Compare } from './pages/Compare'
import { CompareCase } from './pages/CompareCase'
import { Decide } from './pages/Decide'
import { Login } from './pages/Login'
import { Rule } from './pages/Rule'
import { useSession } from './session'

// The graph library is large, so the Graph view loads only when it is opened.
const Graph = lazy(() => import('./pages/Graph').then((m) => ({ default: m.Graph })))

function RequireSession({ children }: { children: ReactNode }) {
  const session = useSession()
  const location = useLocation()
  if (!session) return <Navigate to="/login" replace state={{ from: location.pathname }} />
  return <>{children}</>
}

export function App() {
  return (
    <Routes>
      <Route path="/login" element={<Login />} />
      <Route
        element={
          <RequireSession>
            <Layout />
          </RequireSession>
        }
      >
        <Route index element={<Compare />} />
        <Route path="compare/:caseId" element={<CompareCase />} />
        <Route path="decide" element={<Decide />} />
        <Route path="rule" element={<Rule />} />
        <Route path="checks" element={<Checks />} />
        <Route
          path="graph"
          element={
            <Suspense fallback={<p>Loading the graph…</p>}>
              <Graph />
            </Suspense>
          }
        />
      </Route>
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  )
}
