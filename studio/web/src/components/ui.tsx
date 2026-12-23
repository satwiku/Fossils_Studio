// Small building blocks shared by the views.
import type { CSSProperties, ReactNode } from 'react'
import type { Route } from '../api'
import { DiffIcon, FailIcon, InfoIcon, PassIcon, SameIcon, WarnIcon } from '../icons'
import { ROUTES, isRoute } from '../routes'
import styles from './ui.module.css'

/** A route with its colour, icon and label. Unknown values are shown as plain text. */
export function RouteBadge({ route, size = 'md' }: { route: Route | string | null; size?: 'sm' | 'md' | 'lg' }) {
  if (!isRoute(route)) {
    return <span className={`${styles.badge} ${styles[size]} ${styles.unknown}`}>{route ?? 'No answer'}</span>
  }
  const r = ROUTES[route]
  const style = { '--route-color': r.color, '--route-bg': r.background, '--route-border': r.border } as CSSProperties
  return (
    <span className={`${styles.badge} ${styles[size]}`} style={style} data-route={route}>
      <r.Icon />
      <span>{r.label}</span>
    </span>
  )
}

/** A reason code, set in a fixed-width face so codes line up. */
export function ReasonCode({ code }: { code: string | null }) {
  return <span className={styles.reason}>{code ?? '—'}</span>
}

/** "Same" or "Different": always an icon and a word, never colour alone. */
export function MatchPill({ match }: { match: boolean }) {
  return match ? (
    <span className={`${styles.pill} ${styles.same}`}>
      <SameIcon /> Same
    </span>
  ) : (
    <span className={`${styles.pill} ${styles.different}`}>
      <DiffIcon /> Different
    </span>
  )
}

export function PassFail({ passed }: { passed: boolean }) {
  return passed ? (
    <span className={`${styles.pill} ${styles.pass}`}>
      <PassIcon /> Pass
    </span>
  ) : (
    <span className={`${styles.pill} ${styles.fail}`}>
      <FailIcon /> Fail
    </span>
  )
}

export function MockBadge() {
  return (
    <span className={styles.mock} title="Sample data written by hand for this demo">
      <WarnIcon /> MOCK DATA
    </span>
  )
}

export function Notice({ kind = 'info', children }: { kind?: 'info' | 'warn' | 'error'; children: ReactNode }) {
  const Icon = kind === 'info' ? InfoIcon : WarnIcon
  return (
    <div className={`${styles.notice} ${styles[kind]}`} role={kind === 'error' ? 'alert' : undefined}>
      <Icon className={styles.noticeIcon} />
      <div>{children}</div>
    </div>
  )
}

export function Panel({ title, aside, children, id }: { title?: ReactNode; aside?: ReactNode; children: ReactNode; id?: string }) {
  return (
    <section className={styles.panel} aria-labelledby={id}>
      {title ? (
        <header className={styles.panelHead}>
          <h2 id={id}>{title}</h2>
          {aside}
        </header>
      ) : null}
      {children}
    </section>
  )
}

export function Loading({ what }: { what: string }) {
  return <p className={styles.loading}>Loading {what}…</p>
}

export function ErrorBox({ error }: { error: unknown }) {
  const message = error instanceof Error ? error.message : 'Something went wrong.'
  return <Notice kind="error">{message}</Notice>
}
