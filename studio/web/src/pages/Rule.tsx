// The rule itself: the data check first, then the 7 rows exactly as the procedure writes them, the
// named thresholds, the assumptions still waiting for answers, and the versions.
import { useQuery } from '@tanstack/react-query'
import { api } from '../api'
import { ErrorBox, Loading, Panel, ReasonCode, RouteBadge } from '../components/ui'
import { formatDate, labelFor, parameterName, plain } from '../labels'
import { ROUTES, ROUTE_ORDER } from '../routes'
import styles from './Rule.module.css'

const LABEL_TO_ROUTE = Object.fromEntries(ROUTE_ORDER.map((r) => [ROUTES[r].label, r]))

export function Rule() {
  const query = useQuery({ queryKey: ['rule'], queryFn: api.rule, staleTime: Infinity })
  if (query.isPending) return <Loading what="the rule" />
  if (query.error) return <ErrorBox error={query.error} />
  const rule = query.data
  const check = rule.steps[0]
  const table = rule.procedure_table
  const routeCol = table.columns.indexOf('Route')
  const reasonCol = table.columns.indexOf('Reason code')

  return (
    <div className={styles.page}>
      <div className={styles.intro}>
        <h1>{rule.name}</h1>
        <p>
          Every outgoing client disbursement gets exactly one review route before it is released. This is how the rule
          decides, step by step.
        </p>
      </div>

      <Panel
        id="step1"
        title={
          <>
            <span className={styles.step}>Step 1</span> {check.label}
          </>
        }
        aside={
          <span className={styles.outcome}>
            If it fails: <RouteBadge route={check.route} size="sm" /> <ReasonCode code={check.reason_code} />
          </span>
        }
      >
        <p className={styles.lead}>
          Every fact must be present and readable. If any is missing or unreadable, the request is held and no row is
          checked. The procedure says: never guess a missing value.
        </p>
        <table className={styles.table} data-testid="data-check">
          <thead>
            <tr>
              <th scope="col">Fact</th>
              <th scope="col">What it must be</th>
              <th scope="col">Assumptions</th>
            </tr>
          </thead>
          <tbody>
            {check.checks.map((c) => (
              <tr key={c.field}>
                <th scope="row">{labelFor(c.field)}</th>
                <td>{plain(c.rule)}</td>
                <td>
                  {c.assumptions.map((a) => (
                    <a key={a} href={`#${a}`} className={styles.chip}>
                      {a}
                    </a>
                  ))}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </Panel>

      <Panel
        id="step2"
        title={
          <>
            <span className={styles.step}>Step 2</span> Routing decision table
          </>
        }
        aside={<span className={styles.hint}>As written in the procedure</span>}
      >
        <p className={styles.lead}>
          Check the rows from top to bottom. The first row whose conditions are all true sets the route and its reason
          code; later rows are not checked. A blank cell means any value.
        </p>
        <div className={styles.scroll}>
          <table className={`${styles.table} ${styles.procedure}`} data-testid="procedure-table">
            <thead>
              <tr>
                {table.columns.map((c) => (
                  <th key={c} scope="col">
                    {c}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {table.rows.map((cells) => (
                <tr key={cells[0]} data-row={cells[0]}>
                  {cells.map((cell, i) =>
                    i === 0 ? (
                      <th key={i} scope="row">
                        {cell}
                      </th>
                    ) : i === routeCol && LABEL_TO_ROUTE[cell] ? (
                      <td key={i}>
                        <RouteBadge route={LABEL_TO_ROUTE[cell]} size="sm" />
                      </td>
                    ) : i === reasonCol ? (
                      <td key={i}>
                        <ReasonCode code={cell} />
                      </td>
                    ) : (
                      <td key={i}>{cell}</td>
                    ),
                  )}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <p className={styles.source}>
          Source: {rule.procedure.title}, {rule.procedure.id} version {rule.procedure.version}.
        </p>
        <details className={styles.details}>
          <summary>How the rules engine reads each row</summary>
          <ol className={styles.reading}>
            {rule.rows.map((r) => (
              <li key={r.row} value={r.row}>
                <span className={styles.readingWhen}>{r.when}</span>
                <span className={styles.readingThen}>
                  → <RouteBadge route={r.route} size="sm" /> <ReasonCode code={r.reason_code} />
                </span>
              </li>
            ))}
          </ol>
          <p className={styles.small}>
            Row 5 also checks that a contact change is on record: the procedure says that with no contact change on
            record, row 5 does not apply.
          </p>
        </details>
      </Panel>

      <Panel id="params" title="Named thresholds" aside={<span className={styles.hint}>Change them in one place</span>}>
        <table className={styles.table} data-testid="parameters">
          <thead>
            <tr>
              <th scope="col">Threshold</th>
              <th scope="col">Value</th>
              <th scope="col">Used in</th>
            </tr>
          </thead>
          <tbody>
            {rule.parameters.map((p) => (
              <tr key={p.name}>
                <th scope="row">
                  {parameterName(p.name)} <span className={styles.code}>{p.name}</span>
                </th>
                <td className={styles.value}>{p.display}</td>
                <td>{p.used_in_rows.map((n) => `Row ${n}`).join(', ')}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </Panel>

      <Panel id="assumptions" title="Assumptions, until the procedure’s author answers">
        <p className={styles.lead}>
          Where the procedure is silent or unclear, the rules engine makes one of these assumptions. Each has an open
          question for the {rule.procedure.author}.
        </p>
        <ol className={styles.assumptions} data-testid="assumptions">
          {rule.assumptions.map((a) => (
            <li key={a.id} id={a.id}>
              <span className={styles.assumptionId}>{a.id}</span>
              <div>
                <p>{plain(a.statement)}</p>
                <p className={styles.question}>
                  <strong>Open question:</strong> {plain(a.open_question)}
                </p>
              </div>
            </li>
          ))}
        </ol>
      </Panel>

      <Panel id="versions" title="Versions">
        <dl className={styles.versions} data-testid="versions">
          <div>
            <dt>Procedure</dt>
            <dd>
              {rule.procedure.id}, version {rule.procedure.version} ({rule.procedure.status})
            </dd>
          </div>
          <div>
            <dt>Dated</dt>
            <dd>{formatDate(rule.procedure.date)}</dd>
          </div>
          <div>
            <dt>Written by</dt>
            <dd>{rule.procedure.author}</dd>
          </div>
          <div>
            <dt>Business owner</dt>
            <dd>{rule.procedure.business_owner}</dd>
          </div>
          <div>
            <dt>Rules model version</dt>
            <dd>
              <span className="mono">{rule.model_version}</span>
              <span className={styles.small}> a fingerprint of the rules model: it changes whenever the model changes</span>
            </dd>
          </div>
          <div>
            <dt>How rows are picked</dt>
            <dd>{rule.hit_policy === 'first' ? 'First matching row wins' : rule.hit_policy}</dd>
          </div>
        </dl>
        {rule.procedure.synthetic ? (
          <p className={styles.small}>Synthetic procedure for this demo: the thresholds, names and codes are invented.</p>
        ) : null}
      </Panel>
    </div>
  )
}
