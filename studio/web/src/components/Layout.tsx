// The frame around every signed-in view: name, navigation, who is signed in, and the session buttons.
import { useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { NavLink, Outlet } from 'react-router-dom'
import { api } from '../api'
import { formatDateTime, personName } from '../labels'
import { clearSession, setSession, useSession } from '../session'
import styles from './Layout.module.css'

const NAV = [
  { to: '/', label: 'Compare', end: true },
  { to: '/decide', label: 'Decide' },
  { to: '/rule', label: 'Rule' },
  { to: '/checks', label: 'Checks' },
  { to: '/graph', label: 'Graph' },
]

export function Layout() {
  const session = useSession()
  const queryClient = useQueryClient()
  const [refreshNote, setRefreshNote] = useState<string | null>(null)
  const [refreshing, setRefreshing] = useState(false)
  const rule = useQuery({ queryKey: ['rule'], queryFn: api.rule, staleTime: Infinity })

  if (!session) return null

  async function refresh() {
    setRefreshing(true)
    setRefreshNote(null)
    try {
      setSession(await api.refresh())
      setRefreshNote('Session refreshed')
    } catch (e) {
      setRefreshNote(e instanceof Error ? e.message : 'Could not refresh the session.')
    } finally {
      setRefreshing(false)
    }
  }

  function signOut() {
    queryClient.clear()
    clearSession()
  }

  return (
    <div className={styles.shell}>
      <header className={styles.header}>
        <div className={styles.brand}>
          <span className={styles.logo} aria-hidden="true">
            F
          </span>
          <div>
            <div className={styles.product}>Fossils Studio</div>
            <div className={styles.subtitle}>Disbursement review routing</div>
          </div>
        </div>
        <nav className={styles.nav} aria-label="Views">
          {NAV.map((n) => (
            <NavLink key={n.to} to={n.to} end={n.end} className={({ isActive }) => (isActive ? styles.active : '')}>
              {n.label}
            </NavLink>
          ))}
        </nav>
        <div className={styles.user} data-testid="user-box">
          <div className={styles.who}>
            <span className={styles.name}>{personName(session.user.display)}</span>
            <span className={styles.role}>{session.user.role_label}</span>
          </div>
          <div className={styles.until} data-testid="session-until">
            Signed in until {formatDateTime(session.expiresAt)}
            {refreshNote ? <span className={styles.note} role="status"> · {refreshNote}</span> : null}
          </div>
          <div className={styles.buttons}>
            <button type="button" onClick={refresh} disabled={refreshing}>
              {refreshing ? 'Refreshing…' : 'Refresh session'}
            </button>
            <button type="button" onClick={signOut}>
              Sign out
            </button>
          </div>
        </div>
      </header>
      <main className={styles.main}>
        <Outlet />
      </main>
      <footer className={styles.footer}>
        Synthetic demo data, not firm policy · Procedure DISB-ROUTE-001, version 0.1 (draft)
        {rule.data ? (
          <>
            {' '}
            · Rules model <span className="mono">{rule.data.model_version}</span>
          </>
        ) : null}
      </footer>
    </div>
  )
}
