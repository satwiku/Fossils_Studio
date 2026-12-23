// Run every test case through the rules engine and show, case by case, what was expected, what came
// back, and whether it passed.
import { useMutation, useQuery } from '@tanstack/react-query'
import { api, type TestCaseResult } from '../api'
import { ErrorBox, Notice, Panel, PassFail, ReasonCode, RouteBadge } from '../components/ui'
import { FailIcon, PassIcon } from '../icons'
import { labelFor, rowName } from '../labels'
import styles from './Checks.module.css'

function Outcome({ o }: { o: Record<string, unknown> }) {
  if (Array.isArray(o.request_error)) {
    return (
      <span className={styles.rejected}>
        Not routed: the request itself is wrong ({(o.request_error as string[]).map(labelFor).join(', ')})
      </span>
    )
  }
  const problems = Array.isArray(o.data_problems) ? (o.data_problems as string[]) : []
  return (
    <span className={styles.outcome}>
      <RouteBadge route={(o.route as string) ?? null} size="sm" />
      <ReasonCode code={(o.reason_code as string) ?? null} />
      <span className={styles.row}>{rowName(o.matched_row as number | 'data_check' | undefined)}</span>
      {problems.length ? <span className={styles.problems}>Missing or unreadable: {problems.map(labelFor).join(', ')}</span> : null}
    </span>
  )
}

function CaseLine({ c }: { c: TestCaseResult }) {
  return (
    <tr data-testid="check-row" data-passed={String(c.passed)} className={c.passed ? '' : styles.failed}>
      <th scope="row" className={styles.id}>
        {c.id}
      </th>
      <td>{c.title}</td>
      <td>
        <Outcome o={c.expected} />
      </td>
      <td>
        <Outcome o={c.actual} />
      </td>
      <td>
        <PassFail passed={c.passed} />
      </td>
    </tr>
  )
}

export function Checks() {
  const run = useMutation({ mutationFn: api.runChecks })
  const rule = useQuery({ queryKey: ['rule'], queryFn: api.rule, staleTime: Infinity })
  // procedure.author is a role label (D69), so it reads as “the Business SME”
  const author = rule.data ? `the ${rule.data.procedure.author}` : 'the procedure’s author'
  const report = run.data

  return (
    <div className={styles.page}>
      <div className={styles.intro}>
        <h1>Checks</h1>
        <p>
          Each check sends one request to the rules engine and compares its answer with the answer the procedure
          expects.
        </p>
      </div>

      <div className={styles.runBar}>
        <button type="button" className={styles.run} onClick={() => run.mutate()} disabled={run.isPending}>
          {run.isPending ? 'Running checks…' : report ? 'Run checks again' : 'Run checks'}
        </button>
        {report ? (
          <span className={styles.ranOn}>
            Rules model <span className="mono">{report.model_version}</span> · procedure {report.procedure.id} version{' '}
            {report.procedure.version}
          </span>
        ) : null}
      </div>

      {run.error ? <ErrorBox error={run.error} /> : null}

      {report && !report.summary.golden_present ? (
        <Notice kind="warn">
          <strong>The golden tests from {author} haven’t arrived yet.</strong> Only our own boundary tests run for now.
          When the golden tests arrive they will run here too, and every one of them must pass.
        </Notice>
      ) : null}

      {report ? (
        <>
          <div className={styles.totals} data-testid="check-totals">
            <div className={styles.total}>
              <span className={styles.number}>{report.summary.total}</span>
              <span>checks run</span>
            </div>
            <div className={`${styles.total} ${styles.passed}`}>
              <PassIcon className={styles.totalIcon} />
              <span className={styles.number} data-testid="passed-count">
                {report.summary.passed} passed
              </span>
            </div>
            <div className={`${styles.total} ${report.summary.failed ? styles.failedTotal : ''}`}>
              <FailIcon className={styles.totalIcon} />
              <span className={styles.number} data-testid="failed-count">
                {report.summary.failed} failed
              </span>
            </div>
          </div>

          {/* the golden tests are the referee, so they come first */}
          {[...report.suites].sort((a, b) => Number(b.golden) - Number(a.golden)).map((suite) =>
            suite.present ? (
              <Panel
                key={suite.file}
                id={suite.file}
                title={suite.golden ? `Golden tests from ${author}` : 'Our boundary tests'}
                aside={
                  <span className={styles.suiteCount}>
                    {suite.cases.filter((c) => c.passed).length} of {suite.cases.length} passed
                  </span>
                }
              >
                <p className={styles.suiteNote}>
                  {suite.golden
                    ? `Written by ${author}. They are the referee: all must pass.`
                    : 'Written by the Fossils team to test every threshold, boundary and missing fact. They never replace the golden tests.'}
                </p>
                <div className={styles.scroll}>
                  <table className={styles.table}>
                    <thead>
                      <tr>
                        <th scope="col">Check</th>
                        <th scope="col">What it tests</th>
                        <th scope="col">Expected</th>
                        <th scope="col">Actual</th>
                        <th scope="col">Result</th>
                      </tr>
                    </thead>
                    <tbody>
                      {suite.cases.map((c) => (
                        <CaseLine key={c.id} c={c} />
                      ))}
                    </tbody>
                  </table>
                </div>
              </Panel>
            ) : null,
          )}
        </>
      ) : !run.isPending ? (
        <p className={styles.waiting}>Press “Run checks” to run every check now.</p>
      ) : null}
    </div>
  )
}
