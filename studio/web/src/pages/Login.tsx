// Sign in as one of the three demo users. No passwords: this is a demo.
import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Navigate, useLocation, useNavigate } from 'react-router-dom'
import { api } from '../api'
import { ErrorBox, Loading, Notice } from '../components/ui'
import { personName } from '../labels'
import { setSession, takeEndedMessage, useSession } from '../session'
import styles from './Login.module.css'

const ROLE_WORDS: Record<string, string> = {
  runner: 'Runs the rule extraction and the checks.',
  sme: 'Reviews the rules and approves or corrects them.',
  general: 'Reads the rules and asks questions about them.',
}

export function Login() {
  const session = useSession()
  const navigate = useNavigate()
  const location = useLocation()
  const [ended] = useState(takeEndedMessage)
  const [error, setError] = useState<unknown>(null)
  const [busy, setBusy] = useState<string | null>(null)
  const options = useQuery({ queryKey: ['sign-in-options'], queryFn: api.signInOptions })
  const from = (location.state as { from?: string } | null)?.from ?? '/'

  if (session) return <Navigate to={from === '/login' ? '/' : from} replace />

  async function signIn(username: string) {
    setBusy(username)
    setError(null)
    try {
      setSession(await api.login(username))
      navigate(from === '/login' ? '/' : from, { replace: true })
    } catch (e) {
      setError(e)
    } finally {
      setBusy(null)
    }
  }

  return (
    <div className={styles.page}>
      <div className={styles.card}>
        <div className={styles.head}>
          <span className={styles.logo} aria-hidden="true">
            F
          </span>
          <div>
            <h1>Fossils Studio</h1>
            <p className={styles.tag}>Disbursement review routing</p>
          </div>
        </div>
        {ended ? <Notice kind="warn">{ended}</Notice> : null}
        <h2 className={styles.question}>Who is signing in?</h2>
        {options.isPending ? <Loading what="the sign-in list" /> : null}
        {options.error ? <ErrorBox error={options.error} /> : null}
        <div className={styles.users}>
          {options.data?.users.map((u) => (
            <button
              key={u.username}
              type="button"
              className={styles.user}
              onClick={() => signIn(u.username)}
              disabled={busy !== null}
            >
              <span className={styles.userName}>{personName(u.display)}</span>
              <span className={styles.userRole}>{u.role_label}</span>
              <span className={styles.userWords}>{ROLE_WORDS[u.role] ?? ''}</span>
              {busy === u.username ? <span className={styles.busy}>Signing in…</span> : null}
            </button>
          ))}
        </div>
        {error ? <ErrorBox error={error} /> : null}
        <p className={styles.small}>
          This is a demo sign-in: there are no passwords. You stay signed in for 24 hours, and you can refresh your
          session at any time. Every role sees every screen for now.
        </p>
      </div>
    </div>
  )
}
