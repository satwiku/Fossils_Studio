// Plain-English names and help for the request's facts. The help text is drawn from the procedure
// (DISB-ROUTE-001 v0.1, "Inputs" and "General rules"); the field names are the API's.
import type { MatchedRow } from './api'

export const FIELD_LABELS: Record<string, string> = {
  request_id: 'Request ID',
  business_date: 'Business date',
  amount: 'Amount (USD)',
  same_day_prior_amount_to_payee: 'Already sent to this payee today (USD)',
  combined_amount: 'Combined amount for the day (USD)',
  payee_type: 'Payee type',
  payee_age_days: 'Payee age (days)',
  contact_change_on_record: 'Contact change on record',
  days_since_contact_change: 'Days since contact change',
  account_restricted: 'Account restriction',
  exploitation_concern: 'Exploitation concern',
  method: 'Method',
}

export const FIELD_HELP: Record<string, string> = {
  request_id: 'Any reference for this request. It goes into the record of the decision.',
  business_date: 'The date the request is entered. Days are counted on calendar days up to this date.',
  amount: 'Gross amount of the disbursement in US dollars, up to 2 decimals. Digits only, for example 300000 or 50000.00.',
  same_day_prior_amount_to_payee:
    'Split requests: two or more requests to the same payee on the same business date are routed on their combined amount. Enter 0.00 if there were none.',
  payee_type: 'First party = an account in the client’s own name at another firm. Anything else is third party.',
  payee_age_days:
    'Days since this payee was added to the client’s standing instructions. 0 = added today or a one-time payee.',
  contact_change_on_record: 'Has the client’s address, phone or email changed? If none is on record, row 5 does not apply.',
  days_since_contact_change: 'Days since the client’s address, phone or email last changed. A change made today is 0 days.',
  account_restricted: 'A legal hold, deceased flag, or freeze is on the account.',
  exploitation_concern: 'Staff have recorded a concern of financial exploitation of a senior or vulnerable client.',
  method: 'How the money leaves.',
}

/** The order the facts are shown in. */
export const INPUT_ORDER = [
  'amount',
  'same_day_prior_amount_to_payee',
  'payee_type',
  'payee_age_days',
  'contact_change_on_record',
  'days_since_contact_change',
  'account_restricted',
  'exploitation_concern',
  'method',
  'request_id',
  'business_date',
]

const VALUE_WORDS: Record<string, string> = {
  first_party: 'First party',
  third_party: 'Third party',
  wire: 'Wire',
  ach: 'ACH',
  check: 'Check',
}

const PARAMETER_NAMES: Record<string, string> = {
  large_amount: 'Large amount',
  new_payee_amount: 'New-payee amount',
  new_payee_age_days: 'New-payee age',
  contact_change_days: 'Recent contact change',
  third_party_wire_amount: 'Third-party wire amount',
}

export function labelFor(field: string): string {
  return FIELD_LABELS[field] ?? field.replace(/_/g, ' ').replace(/^./, (c) => c.toUpperCase())
}

export function parameterName(name: string): string {
  return PARAMETER_NAMES[name] ?? name.replace(/_/g, ' ').replace(/^./, (c) => c.toUpperCase())
}

/** "50000.5" -> "$50,000.50", working on the text so money never goes through a float. */
export function money(value: string): string | null {
  const m = /^(-?)(\d+)(?:\.(\d{1,2}))?$/.exec(value.trim())
  if (!m) return null
  const whole = m[2].replace(/^0+(?=\d)/, '').replace(/\B(?=(\d{3})+(?!\d))/g, ',')
  return `${m[1]}$${whole}.${(m[3] ?? '').padEnd(2, '0')}`
}

const DAY_FIELDS = new Set(['payee_age_days', 'days_since_contact_change'])
const MONEY_FIELDS = new Set(['amount', 'same_day_prior_amount_to_payee', 'combined_amount'])

function days(n: number): string {
  if (n === 0) return '0 days (today)'
  return n === 1 ? '1 day' : `${n.toLocaleString('en-US')} days`
}

/** A fact's value in plain words. */
export function formatValue(field: string, value: unknown): string {
  if (value === undefined) return 'Missing'
  if (value === null) return field === 'days_since_contact_change' ? 'None on record' : 'Not worked out'
  if (typeof value === 'boolean') return value ? 'Yes' : 'No'
  if (DAY_FIELDS.has(field) && typeof value === 'number') return days(value)
  if (MONEY_FIELDS.has(field) && typeof value === 'string') {
    return money(value) ?? `“${value}” (unreadable)`
  }
  if (typeof value === 'string') {
    if (field === 'business_date') return formatDate(value)
    return VALUE_WORDS[value] ?? value
  }
  return String(value)
}

export function formatDate(iso: string): string {
  const d = new Date(`${iso}T00:00:00`)
  if (Number.isNaN(d.getTime())) return iso
  return d.toLocaleDateString('en-GB', { day: 'numeric', month: 'short', year: 'numeric' })
}

export function formatDateTime(iso: string): string {
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso
  return d.toLocaleString('en-GB', { weekday: 'short', day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' })
}

export function rowName(row: MatchedRow | null | undefined): string {
  if (row === null || row === undefined) return '—'
  return row === 'data_check' ? 'Data check' : `Row ${row}`
}

/** "Riya (Runner)" -> "Riya". */
export function personName(display: string): string {
  return display.replace(/\s*\([^)]*\)\s*$/, '') || display
}

/** Mock case titles carry a note after "(differs on purpose: ...)"; split it off for display. */
export function splitTitle(title: string): { title: string; note: string | null } {
  const m = /^(.*?)\s*\((differs on purpose:[^)]*)\)\s*$/.exec(title)
  return m ? { title: m[1], note: m[2].replace(/^differs on purpose:\s*/, '') } : { title, note: null }
}

const FIELD_PATTERN = new RegExp(
  // Only names with an underscore: "amount" and "method" are also plain English words.
  `\\b(${Object.keys(FIELD_LABELS).filter((k) => k.includes('_')).sort((a, b) => b.length - a.length).join('|')})\\b(?::\\s*(true|false|null)\\b)?`,
  'g',
)
const WORD_FOR: Record<string, string> = { true: 'Yes', false: 'No', null: 'empty' }

/**
 * Engine and assumption text, for a business reader: field names become their labels, and
 * true / false / null become Yes / No / empty. The API keeps the exact wording for engineers.
 */
export function plain(text: string): string {
  return text
    .replace(FIELD_PATTERN, (_, field: string, value?: string) =>
      value ? `“${labelFor(field)}” = ${WORD_FOR[value]}` : `“${labelFor(field)}”`)
    .replace(/\b(first_party|third_party)\b/g, (v) => VALUE_WORDS[v])
    .replace(/\bwire, ach or check\b/g, 'Wire, ACH or Check')
    .replace(/\bHOLD \/ HLD-DATA\b/g, 'Hold (HLD-DATA)')
    .replace(/<= ?0\b/g, '0 or less')
    .replace(/\b(true|false|null)\b/g, (v) => WORD_FOR[v])
}
