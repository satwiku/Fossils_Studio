// Route one payment: fill in the facts, get the route, the reason code, why, and the row that decided.
// The form sends what was typed: checking the facts is the rules engine's job (its data check), so a
// missing or unreadable fact comes back as a Hold with the problems listed, exactly as the procedure says.
import { useId, useState, type ReactNode } from 'react'
import { useQuery } from '@tanstack/react-query'
import { ApiError, api, type Decision } from '../api'
import { DecisionTable } from '../components/DecisionTable'
import { ErrorBox, Notice, Panel, ReasonCode, RouteBadge } from '../components/ui'
import { FIELD_HELP, formatValue, labelFor, rowName } from '../labels'
import { ROUTES } from '../routes'
import styles from './Decide.module.css'

interface Form {
  request_id: string
  business_date: string
  amount: string
  same_day_prior_amount_to_payee: string
  payee_type: string
  payee_age_days: string
  contact_change_on_record: boolean
  days_since_contact_change: string
  account_restricted: boolean
  exploitation_concern: boolean
  method: string
}

function today(): string {
  const d = new Date()
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`
}

const BASE: Omit<Form, 'business_date'> = {
  request_id: 'SYN-UI-0001',
  amount: '4800.00',
  same_day_prior_amount_to_payee: '0.00',
  payee_type: 'first_party',
  payee_age_days: '400',
  contact_change_on_record: false,
  days_since_contact_change: '',
  account_restricted: false,
  exploitation_concern: false,
  method: 'ach',
}

const EXAMPLES: { label: string; values: Partial<Form> }[] = [
  {
    label: 'The procedure’s example: $300,000 after a phone change last week',
    values: { request_id: 'SYN-UI-0300', amount: '300000.00', contact_change_on_record: true, days_since_contact_change: '7' },
  },
  { label: 'Small first-party ACH', values: { request_id: 'SYN-UI-0001' } },
  {
    label: 'New third-party payee, $60,000 by wire',
    values: { request_id: 'SYN-UI-0060', amount: '60000.00', payee_type: 'third_party', payee_age_days: '5', method: 'wire' },
  },
  { label: 'Amount left blank', values: { request_id: 'SYN-UI-0000', amount: '' } },
]

function days(text: string): number | string | undefined {
  const t = text.trim()
  if (t === '') return undefined
  return /^\d+$/.test(t) ? Number(t) : t
}

/** The request body: blank fields are left out (the engine reports them as missing). */
function toRequest(f: Form): Record<string, unknown> {
  const body: Record<string, unknown> = {
    request_id: f.request_id,
    business_date: f.business_date,
    payee_type: f.payee_type,
    contact_change_on_record: f.contact_change_on_record,
    days_since_contact_change: f.contact_change_on_record ? (days(f.days_since_contact_change) ?? null) : null,
    account_restricted: f.account_restricted,
    exploitation_concern: f.exploitation_concern,
    method: f.method,
  }
  if (f.amount.trim() !== '') body.amount = f.amount.trim()
  if (f.same_day_prior_amount_to_payee.trim() !== '') {
    body.same_day_prior_amount_to_payee = f.same_day_prior_amount_to_payee.trim()
  }
  const age = days(f.payee_age_days)
  if (age !== undefined) body.payee_age_days = age
  return body
}

export function Decide() {
  const [form, setForm] = useState<Form>({ ...BASE, business_date: today() })
  const [result, setResult] = useState<Decision | null>(null)
  const [fieldErrors, setFieldErrors] = useState<Record<string, string>>({})
  const [error, setError] = useState<unknown>(null)
  const [busy, setBusy] = useState(false)
  const rule = useQuery({ queryKey: ['rule'], queryFn: api.rule, staleTime: Infinity })

  function set<K extends keyof Form>(key: K, value: Form[K]) {
    setForm((f) => ({ ...f, [key]: value }))
    setFieldErrors((e) => {
      if (!(key in e)) return e
      const rest = { ...e }
      delete rest[key]
      return rest
    })
  }

  function load(values: Partial<Form>) {
    setForm((f) => ({ ...BASE, business_date: f.business_date, ...values }))
    setFieldErrors({})
    setResult(null)
    setError(null)
  }

  async function submit(e: React.FormEvent) {
    e.preventDefault()
    setBusy(true)
    setError(null)
    setFieldErrors({})
    try {
      setResult(await api.decide(toRequest(form)))
    } catch (err) {
      setResult(null)
      const items = err instanceof ApiError ? err.requestErrors : []
      if (items.length) {
        const byField: Record<string, string> = {}
        for (const item of items) byField[item.loc[1] ?? '(request)'] = item.msg
        setFieldErrors(byField)
      } else {
        setError(err)
      }
    } finally {
      setBusy(false)
    }
  }

  const err = (field: string) => fieldErrors[field]

  return (
    <div className={styles.page}>
      <div className={styles.intro}>
        <h1>Decide a payment</h1>
        <p>Fill in the facts about a disbursement request. The rules engine gives its review route and says why.</p>
      </div>

      <div className={styles.examples}>
        <span className={styles.examplesLabel}>Try an example:</span>
        {EXAMPLES.map((ex) => (
          <button key={ex.label} type="button" onClick={() => load(ex.values)}>
            {ex.label}
          </button>
        ))}
      </div>

      <div className={styles.columns}>
        <form className={styles.form} onSubmit={submit} noValidate aria-label="Payment facts">
          {Object.keys(fieldErrors).length ? (
            <Notice kind="error">
              The request could not be routed. Please fix the field{Object.keys(fieldErrors).length > 1 ? 's' : ''}{' '}
              marked below.
            </Notice>
          ) : null}
          {err('(request)') ? <Notice kind="error">{err('(request)')}</Notice> : null}

          <div className={styles.pair}>
            <TextField name="amount" value={form.amount} onChange={(v) => set('amount', v)} error={err('amount')} inputMode="decimal" />
            <TextField
              name="same_day_prior_amount_to_payee"
              value={form.same_day_prior_amount_to_payee}
              onChange={(v) => set('same_day_prior_amount_to_payee', v)}
              error={err('same_day_prior_amount_to_payee')}
              inputMode="decimal"
            />
          </div>

          <div className={styles.pair}>
            <Choice
              name="payee_type"
              value={form.payee_type}
              onChange={(v) => set('payee_type', v)}
              options={[
                ['first_party', 'First party'],
                ['third_party', 'Third party'],
              ]}
              error={err('payee_type')}
            />
            <TextField
              name="payee_age_days"
              value={form.payee_age_days}
              onChange={(v) => set('payee_age_days', v)}
              error={err('payee_age_days')}
              inputMode="numeric"
            />
          </div>

          <div className={styles.pair}>
            <Choice
              name="contact_change_on_record"
              value={form.contact_change_on_record ? 'yes' : 'no'}
              onChange={(v) => set('contact_change_on_record', v === 'yes')}
              options={[
                ['no', 'No'],
                ['yes', 'Yes'],
              ]}
              error={err('contact_change_on_record')}
            />
            {form.contact_change_on_record ? (
              <TextField
                name="days_since_contact_change"
                value={form.days_since_contact_change}
                onChange={(v) => set('days_since_contact_change', v)}
                error={err('days_since_contact_change')}
                inputMode="numeric"
              />
            ) : (
              <div className={styles.placeholder}>
                <span className={styles.label}>{labelFor('days_since_contact_change')}</span>
                <span className={styles.none}>None on record</span>
              </div>
            )}
          </div>

          <div className={styles.pair}>
            <Choice
              name="account_restricted"
              value={form.account_restricted ? 'yes' : 'no'}
              onChange={(v) => set('account_restricted', v === 'yes')}
              options={[
                ['no', 'No'],
                ['yes', 'Yes'],
              ]}
              error={err('account_restricted')}
            />
            <Choice
              name="exploitation_concern"
              value={form.exploitation_concern ? 'yes' : 'no'}
              onChange={(v) => set('exploitation_concern', v === 'yes')}
              options={[
                ['no', 'No'],
                ['yes', 'Yes'],
              ]}
              error={err('exploitation_concern')}
            />
          </div>

          <Choice
            name="method"
            value={form.method}
            onChange={(v) => set('method', v)}
            options={[
              ['wire', 'Wire'],
              ['ach', 'ACH'],
              ['check', 'Check'],
            ]}
            error={err('method')}
          />

          <div className={styles.pair}>
            <TextField name="request_id" value={form.request_id} onChange={(v) => set('request_id', v)} error={err('request_id')} />
            <TextField
              name="business_date"
              type="date"
              value={form.business_date}
              onChange={(v) => set('business_date', v)}
              error={err('business_date')}
            />
          </div>

          <button type="submit" className={styles.submit} disabled={busy}>
            {busy ? 'Deciding…' : 'Decide the route'}
          </button>
          {error ? <ErrorBox error={error} /> : null}
        </form>

        <div className={styles.resultColumn} aria-live="polite">
          {result ? (
            <Result decision={result} />
          ) : (
            <div className={styles.empty}>
              <p>The route will appear here.</p>
              <p className={styles.emptySmall}>Each route has its own colour and symbol on every screen:</p>
              <ul className={styles.legend}>
                {Object.entries(ROUTES).map(([key, r]) => (
                  <li key={key}>
                    <RouteBadge route={key} size="sm" /> <span>{r.meaning}</span>
                  </li>
                ))}
              </ul>
            </div>
          )}
        </div>
      </div>
      {result && rule.data ? (
        <Panel title="Where it was decided" id="where" aside={<span className={styles.hint}>First matching row wins</span>}>
          <DecisionTable rule={rule.data} matched={result.matched_row} />
        </Panel>
      ) : null}
    </div>
  )
}

function Result({ decision }: { decision: Decision }) {
  const r = ROUTES[decision.route]
  const combined = decision.inputs_used.combined_amount
  const prior = decision.inputs_used.same_day_prior_amount_to_payee
  return (
    <section
      className={styles.result}
      style={{ borderColor: r.border, boxShadow: `inset 0 8px 0 ${r.color}` }}
      data-testid="decision-result"
      data-route={decision.route}
      aria-label="Decision"
    >
      <div className={styles.resultHead}>
        <span className={styles.resultLabel}>Route</span>
        <RouteBadge route={decision.route} size="lg" />
      </div>
      <p className={styles.meaning}>{r.meaning}</p>
      <dl className={styles.facts}>
        <div>
          <dt>Reason code</dt>
          <dd data-testid="reason-code">
            <ReasonCode code={decision.reason_code} />
          </dd>
        </div>
        <div>
          <dt>Decided by</dt>
          <dd data-testid="matched-row">{rowName(decision.matched_row)}</dd>
        </div>
        {typeof combined === 'string' && prior !== '0.00' ? (
          <div>
            <dt>Combined amount used</dt>
            <dd>{formatValue('combined_amount', combined)}</dd>
          </div>
        ) : null}
      </dl>
      <h3>Why</h3>
      <p className={styles.explanation} data-testid="explanation">
        {decision.explanation}
      </p>
      {decision.data_problems.length ? (
        <div className={styles.problems} data-testid="data-problems">
          <h3>Data problems</h3>
          <p>The procedure says never to guess a missing value, so the request is held until these are fixed:</p>
          <ul>
            {decision.data_problems.map((p) => (
              <li key={p.field}>
                <strong>{labelFor(p.field)}:</strong> {p.problem}
              </li>
            ))}
          </ul>
        </div>
      ) : null}
    </section>
  )
}

function Help({ id, field, error }: { id: string; field: string; error?: string }) {
  return (
    <>
      {error ? (
        <p className={styles.error} id={`${id}-error`} role="alert">
          {error}
        </p>
      ) : null}
      <p className={styles.help} id={`${id}-help`}>
        {FIELD_HELP[field]}
      </p>
    </>
  )
}

function TextField(props: {
  name: string
  value: string
  onChange: (v: string) => void
  error?: string
  type?: 'text' | 'date'
  inputMode?: 'decimal' | 'numeric'
}) {
  const id = useId()
  return (
    <div className={`${styles.field} ${props.error ? styles.hasError : ''}`} data-field={props.name}>
      <label htmlFor={id} className={styles.label}>
        {labelFor(props.name)}
      </label>
      <input
        id={id}
        name={props.name}
        type={props.type ?? 'text'}
        inputMode={props.inputMode}
        value={props.value}
        onChange={(e) => props.onChange(e.target.value)}
        aria-invalid={props.error ? true : undefined}
        aria-describedby={`${props.error ? `${id}-error ` : ''}${id}-help`}
        autoComplete="off"
      />
      <Help id={id} field={props.name} error={props.error} />
    </div>
  )
}

function Choice(props: {
  name: string
  value: string
  onChange: (v: string) => void
  options: [string, string][]
  error?: string
}): ReactNode {
  const id = useId()
  return (
    <fieldset
      className={`${styles.field} ${styles.choice} ${props.error ? styles.hasError : ''}`}
      data-field={props.name}
      aria-describedby={`${props.error ? `${id}-error ` : ''}${id}-help`}
    >
      <legend className={styles.label}>{labelFor(props.name)}</legend>
      <div className={styles.segments}>
        {props.options.map(([value, label]) => (
          <label key={value} className={props.value === value ? styles.segOn : ''}>
            <input
              type="radio"
              name={`${id}-${props.name}`}
              value={value}
              checked={props.value === value}
              onChange={() => props.onChange(value)}
            />
            {label}
          </label>
        ))}
      </div>
      <Help id={id} field={props.name} error={props.error} />
    </fieldset>
  )
}
