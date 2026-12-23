// The demo's centrepiece: for each case, what the legacy system decided beside what the rules engine
// decided, like a diff. Each difference is highlighted and labelled, never shown by colour alone.
import type { ReactNode } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Link, useSearchParams } from 'react-router-dom'
import { api, type ComparisonCase } from '../api'
import { ErrorBox, Loading, MatchPill, MockBadge, ReasonCode, RouteBadge } from '../components/ui'
import { DiffIcon } from '../icons'
import { rowName, splitTitle } from '../labels'
import styles from './Compare.module.css'

export function differs(c: ComparisonCase, field: string): boolean {
  return c.differences.some((d) => d.field === field)
}

export function Compare() {
  const query = useQuery({ queryKey: ['comparison'], queryFn: api.comparison })
  const [params, setParams] = useSearchParams()
  const onlyDifferences = params.get('show') === 'differences'

  if (query.isPending) return <Loading what="the comparison" />
  if (query.error) return <ErrorBox error={query.error} />
  const report = query.data
  const { cases, matching, differing } = report.summary
  const shown = onlyDifferences ? report.cases.filter((c) => !c.match) : report.cases

  return (
    <div className={styles.page}>
      <div className={styles.intro}>
        <h1>Legacy system vs rules engine</h1>
        <p>
          Each case is run through both: the legacy system and the new rules engine built from the written
          procedure. Where they disagree, the difference is highlighted.
        </p>
      </div>

      <section className={styles.banner} aria-label="Summary">
        <div className={styles.counts}>
          <p className={styles.summary} data-testid="compare-summary">
            {cases} cases · {matching} match · {differing} differ
          </p>
          {differing > 0 ? (
            <p className={styles.summaryHint}>
              <DiffIcon /> {differing === 1 ? '1 case needs' : `${differing} cases need`} a closer look
            </p>
          ) : null}
        </div>
        {report.mock ? (
          <div className={styles.mockBox} data-testid="mock-notice">
            <MockBadge />
            <p>
              The legacy results on this page are <strong>sample data written by hand</strong> for this demo. They
              are not from the legacy system yet, and will be replaced with its real results.
            </p>
          </div>
        ) : null}
      </section>

      <div className={styles.filter} role="group" aria-label="Which cases to show">
        <span className={styles.filterLabel}>Show:</span>
        <button type="button" aria-pressed={!onlyDifferences} onClick={() => setParams({}, { replace: true })}>
          All cases ({cases})
        </button>
        <button
          type="button"
          aria-pressed={onlyDifferences}
          onClick={() => setParams({ show: 'differences' }, { replace: true })}
        >
          Only differences ({differing})
        </button>
      </div>

      <div className={styles.list} role="table" aria-label="Cases">
        <div className={`${styles.row} ${styles.headRow}`} role="row">
          <span role="columnheader">Result</span>
          <span role="columnheader">Case</span>
          <span role="columnheader">
            Legacy system
            <small>what the old code decided</small>
          </span>
          <span role="columnheader">
            Rules engine
            <small>what the procedure says</small>
          </span>
          <span role="columnheader">
            <span className="visually-hidden">Details</span>
          </span>
        </div>
        {shown.map((c) => {
          const { title } = splitTitle(c.title)
          return (
            <Link
              key={c.id}
              to={`/compare/${c.id}${onlyDifferences ? '?show=differences' : ''}`}
              className={`${styles.row} ${c.match ? '' : styles.rowDiffers}`}
              role="row"
              data-testid="case-row"
              data-case={c.id}
              data-match={String(c.match)}
            >
              <span role="cell">
                <MatchPill match={c.match} />
              </span>
              <span role="cell" className={styles.caseCell}>
                <span className={styles.caseId}>{c.id}</span>
                <span className={styles.caseTitle}>{title}</span>
              </span>
              <span role="cell" className={styles.side}>
                <Field label="Route" diff={differs(c, 'route')}>
                  <RouteBadge route={c.legacy.route} size="sm" />
                </Field>
                <Field label="Reason code" diff={differs(c, 'reason_code')}>
                  <ReasonCode code={c.legacy.reason_code} />
                </Field>
              </span>
              <span role="cell" className={styles.side}>
                <Field label="Route" diff={differs(c, 'route')}>
                  <RouteBadge route={c.engine.route} size="sm" />
                </Field>
                <Field label="Reason code" diff={differs(c, 'reason_code')}>
                  <ReasonCode code={c.engine.reason_code} />
                  <span className={styles.rowRef}>{rowName(c.engine.matched_row)}</span>
                </Field>
              </span>
              <span role="cell" className={styles.more} aria-hidden="true">
                Details ›
              </span>
            </Link>
          )
        })}
      </div>
    </div>
  )
}

function Field({ label, diff, children }: { label: string; diff: boolean; children: ReactNode }) {
  return (
    <span className={`${styles.field} ${diff ? styles.fieldDiff : ''}`} data-diff={diff ? 'true' : undefined}>
      <span className="visually-hidden">
        {label}
        {diff ? ' (different)' : ''}:{' '}
      </span>
      {children}
      {diff ? <DiffIcon className={styles.fieldIcon} title="Different" /> : null}
    </span>
  )
}
