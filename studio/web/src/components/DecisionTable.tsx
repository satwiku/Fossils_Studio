// The data check and the 7 rows, with the row that decided highlighted. Rows above it didn't apply;
// rows below it were never checked (first match wins).
import type { MatchedRow, RuleView } from '../api'
import { PointerIcon } from '../icons'
import { ReasonCode, RouteBadge } from './ui'
import styles from './DecisionTable.module.css'

interface Props {
  rule: RuleView
  matched: MatchedRow | null
  /** The legacy system's reason code, when it differs: that row is tagged "Legacy answer". */
  legacyReason?: string | null
  compact?: boolean
}

type Line = { key: string; step: string; when: string; route: string; reason: string; order: number }

export function DecisionTable({ rule, matched, legacyReason, compact }: Props) {
  const check = rule.steps[0]
  const lines: Line[] = [
    {
      key: 'data_check',
      step: 'Data check',
      when: 'Any fact is missing or unreadable (checked before row 1)',
      route: check.route,
      reason: check.reason_code,
      order: 0,
    },
    ...rule.rows.map((r) => ({
      key: String(r.row),
      step: `Row ${r.row}`,
      when: r.when,
      route: r.route,
      reason: r.reason_code,
      order: r.row,
    })),
  ]
  const matchedOrder = matched === null ? null : matched === 'data_check' ? 0 : matched
  const legacyKey =
    legacyReason && legacyReason !== lines.find((l) => l.order === matchedOrder)?.reason
      ? lines.find((l) => l.reason === legacyReason)?.key
      : undefined

  return (
    <table className={`${styles.table} ${compact ? styles.compact : ''}`} data-testid="decision-table">
      <thead>
        <tr>
          <th scope="col">Step</th>
          <th scope="col">Applies when</th>
          <th scope="col">Route</th>
          <th scope="col">Reason code</th>
          <th scope="col">
            <span className="visually-hidden">Outcome</span>
          </th>
        </tr>
      </thead>
      <tbody>
        {lines.map((l) => {
          const state =
            matchedOrder === null
              ? 'none'
              : l.order === matchedOrder
                ? 'matched'
                : matchedOrder === 0 || l.order > matchedOrder
                  ? 'unchecked'
                  : 'skipped'
          return (
            <tr
              key={l.key}
              className={`${styles[state]} ${l.order === 0 ? styles.checkRow : ''}`}
              data-row={l.key}
              data-state={state}
              aria-current={state === 'matched' ? 'true' : undefined}
            >
              <th scope="row">{l.step}</th>
              <td>{l.when}</td>
              <td>
                <RouteBadge route={l.route} size="sm" />
              </td>
              <td>
                <ReasonCode code={l.reason} />
              </td>
              <td className={styles.outcome}>
                {state === 'matched' ? (
                  <span className={styles.decided}>
                    <PointerIcon /> Decided here
                  </span>
                ) : state === 'skipped' ? (
                  <span className={styles.quiet}>{l.order === 0 ? 'Passed' : 'Doesn’t apply'}</span>
                ) : state === 'unchecked' ? (
                  <span className={styles.quiet}>Not checked</span>
                ) : null}
                {legacyKey === l.key ? <span className={styles.legacy}>Legacy answer</span> : null}
              </td>
            </tr>
          )
        })}
      </tbody>
    </table>
  )
}
