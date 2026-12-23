// One case in detail: its inputs, both answers side by side, why the rules engine decided as it did,
// and the decision table with the row that decided highlighted.
import type { ReactNode } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Link, useParams, useSearchParams } from 'react-router-dom'
import { api, type ComparisonCase } from '../api'
import { DecisionTable } from '../components/DecisionTable'
import { InputsList } from '../components/InputsList'
import { ErrorBox, Loading, MatchPill, MockBadge, Notice, Panel, ReasonCode, RouteBadge } from '../components/ui'
import { DiffIcon } from '../icons'
import { rowName, splitTitle } from '../labels'
import { differs } from './Compare'
import styles from './CompareCase.module.css'

const FIELD_WORDS: Record<string, string> = { route: 'the route', reason_code: 'the reason code' }

function disagreement(c: ComparisonCase): string {
  const words = c.differences.map((d) => FIELD_WORDS[d.field] ?? d.field)
  return words.length > 1 ? `${words.slice(0, -1).join(', ')} and ${words[words.length - 1]}` : words[0]
}

export function CompareCase() {
  const { caseId } = useParams()
  const [params] = useSearchParams()
  const onlyDifferences = params.get('show') === 'differences'
  const comparison = useQuery({ queryKey: ['comparison'], queryFn: api.comparison })
  const rule = useQuery({ queryKey: ['rule'], queryFn: api.rule, staleTime: Infinity })

  if (comparison.isPending) return <Loading what="the case" />
  if (comparison.error) return <ErrorBox error={comparison.error} />
  const list = onlyDifferences ? comparison.data.cases.filter((c) => !c.match) : comparison.data.cases
  const index = list.findIndex((c) => c.id === caseId)
  const c = list[index] ?? comparison.data.cases.find((x) => x.id === caseId)
  const back = `/${onlyDifferences ? '?show=differences' : ''}`
  if (!c) {
    return (
      <div className={styles.page}>
        <Link to={back}>← All cases</Link>
        <Notice kind="warn">There is no case {caseId}.</Notice>
      </div>
    )
  }
  const { title, note } = splitTitle(c.title)
  const suffix = onlyDifferences ? '?show=differences' : ''
  const prev = index > 0 ? list[index - 1] : null
  const next = index >= 0 && index < list.length - 1 ? list[index + 1] : null

  return (
    <div className={styles.page} data-testid="case-detail">
      <nav className={styles.topNav} aria-label="Cases">
        <Link to={back}>← All cases</Link>
        <span className={styles.prevNext}>
          {prev ? <Link to={`/compare/${prev.id}${suffix}`}>‹ Previous ({prev.id})</Link> : <span />}
          {next ? <Link to={`/compare/${next.id}${suffix}`}>Next ({next.id}) ›</Link> : <span />}
        </span>
      </nav>

      <header className={styles.head}>
        <span className={styles.caseId}>Case {c.id}</span>
        <h1>{title}</h1>
        <div className={`${styles.verdict} ${c.match ? '' : styles.verdictDiffers}`} data-testid="verdict">
          <MatchPill match={c.match} />
          <span>
            {c.match
              ? 'The legacy system and the rules engine agree.'
              : `The legacy system and the rules engine disagree on ${disagreement(c)}.`}
          </span>
        </div>
        {comparison.data.mock && note ? (
          <div className={styles.mockNote}>
            <MockBadge />
            <span>Why this sample case differs: {note}.</span>
          </div>
        ) : null}
      </header>

      <div className={styles.sides}>
        <Side title="Legacy system" subtitle="what the old code decided">
          <Answer label="Route" diff={differs(c, 'route')}>
            <RouteBadge route={c.legacy.route} size="lg" />
          </Answer>
          <Answer label="Reason code" diff={differs(c, 'reason_code')}>
            <span className={styles.bigCode}>
              <ReasonCode code={c.legacy.reason_code} />
            </span>
          </Answer>
          {comparison.data.mock ? <p className={styles.sideNote}>Sample answer, written by hand (mock data).</p> : null}
        </Side>
        <Side title="Rules engine" subtitle="what the procedure says">
          <Answer label="Route" diff={differs(c, 'route')}>
            <RouteBadge route={c.engine.route} size="lg" />
          </Answer>
          <Answer label="Reason code" diff={differs(c, 'reason_code')}>
            <span className={styles.bigCode}>
              <ReasonCode code={c.engine.reason_code} />
            </span>
          </Answer>
          <Answer label="Decided by" diff={false}>
            <strong>{rowName(c.engine.matched_row)}</strong>
          </Answer>
        </Side>
      </div>

      <Panel title="Why the rules engine decided this" id="why">
        <p className={styles.explanation} data-testid="explanation">
          {c.engine.explanation}
        </p>
      </Panel>

      <Panel title="The request" id="inputs">
        <InputsList inputs={c.inputs} />
      </Panel>

      <Panel title="The decision table" id="table" aside={<span className={styles.hint}>First matching row wins</span>}>
        {rule.data ? (
          <DecisionTable rule={rule.data} matched={c.engine.matched_row} legacyReason={c.match ? null : c.legacy.reason_code} />
        ) : rule.error ? (
          <ErrorBox error={rule.error} />
        ) : (
          <Loading what="the decision table" />
        )}
        {!c.match && rule.data ? (
          <p className={styles.tableNote}>
            The highlighted row is where the rules engine stopped. The row tagged “Legacy answer” is the one whose
            reason code the legacy system gave.
          </p>
        ) : null}
      </Panel>
    </div>
  )
}

function Side({ title, subtitle, children }: { title: string; subtitle: string; children: ReactNode }) {
  return (
    <section className={styles.side} aria-label={title}>
      <h2>
        {title} <small>{subtitle}</small>
      </h2>
      <div className={styles.answers}>{children}</div>
    </section>
  )
}

function Answer({ label, diff, children }: { label: string; diff: boolean; children: ReactNode }) {
  return (
    <div className={`${styles.answer} ${diff ? styles.answerDiff : ''}`} data-diff={diff ? 'true' : undefined}>
      <span className={styles.answerLabel}>{label}</span>
      <span className={styles.answerValue}>{children}</span>
      {diff ? (
        <span className={styles.diffTag}>
          <DiffIcon /> Different
        </span>
      ) : null}
    </div>
  )
}
