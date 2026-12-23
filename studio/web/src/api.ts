// The Fossils Studio API, as the UI uses it. Shapes follow docs/disbursement/api-contract-v0.md.
import { clearSession, getSession } from './session'

export type Route = 'STRAIGHT_THROUGH' | 'CALLBACK' | 'SUPERVISOR_APPROVAL' | 'HOLD'
export type MatchedRow = number | 'data_check'

export interface User {
  username: string
  display: string
  role: string
  role_label: string
}

export interface SessionResponse {
  access_token: string
  token_type: 'bearer'
  expires_at: string
  user: User
}

export interface Procedure {
  id: string
  version: string
}

export interface DataProblem {
  field: string
  problem: string
}

export interface Decision {
  route: Route
  reason_code: string
  matched_row: MatchedRow
  explanation: string
  data_problems: DataProblem[]
  procedure: Procedure
  model_version: string
  inputs_used: Record<string, unknown>
}

export interface Condition {
  field: string
  label: string
  cell: string
  text: string
}

export interface RuleRow {
  row: number
  conditions: Condition[]
  when: string
  route: Route
  route_label: string
  reason_code: string
  description: string
}

export interface DataCheckRule {
  field: string
  rule: string
  assumptions: string[]
}

export interface Step {
  step: number
  id: string
  label: string
  description: string
  route: Route
  route_label: string
  reason_code: string
  checks: DataCheckRule[]
}

export interface Parameter {
  name: string
  value: string
  unit: 'USD' | 'days'
  display: string
  used_in_rows: number[]
}

export interface Assumption {
  id: string
  statement: string
  open_question: string
  where: string
}

export interface RuleView {
  id: string
  name: string
  procedure: Procedure & {
    title: string
    status: string
    date: string
    author: string
    business_owner: string
    document: string
    synthetic: boolean
  }
  model_version: string
  model_file: string
  hit_policy: string
  steps: Step[]
  columns: { id: string; field: string; label: string }[]
  rows: RuleRow[]
  parameters: Parameter[]
  assumptions: Assumption[]
  procedure_table: { source: string; columns: string[]; rows: string[][] }
}

export interface ComparisonCase {
  id: string
  title: string
  inputs: Record<string, unknown>
  legacy: { route: string | null; reason_code: string | null }
  engine: { route: string | null; reason_code: string | null; matched_row: MatchedRow | null; explanation: string }
  differences: { field: string; legacy: string | null; engine: string | null }[]
  match: boolean
}

export interface ComparisonReport {
  mock: boolean
  label: string
  legacy_source: string
  procedure: Procedure
  model_version: string
  compared_fields: string[]
  summary: { cases: number; matching: number; differing: number }
  cases: ComparisonCase[]
}

export interface TestCaseResult {
  id: string
  title: string
  inputs: Record<string, unknown>
  expected: Record<string, unknown>
  actual: Record<string, unknown>
  passed: boolean
  explanation: string
}

export interface TestReport {
  summary: { total: number; passed: number; failed: number; golden_present: boolean }
  procedure: Procedure
  model_version: string
  suites: {
    file: string
    present: boolean
    golden: boolean
    source: string | null
    note: string | null
    cases: TestCaseResult[]
  }[]
}

export interface RequestErrorItem {
  loc: string[]
  msg: string
  type: string
}

export class ApiError extends Error {
  status: number
  body: unknown

  constructor(status: number, message: string, body: unknown) {
    super(message)
    this.status = status
    this.body = body
  }

  /** The 422 items of a request error, if this is one. */
  get requestErrors(): RequestErrorItem[] {
    const detail = (this.body as { detail?: unknown } | null)?.detail
    return this.status === 422 && Array.isArray(detail) ? (detail as RequestErrorItem[]) : []
  }
}

function messageFor(status: number, body: unknown): string {
  const detail = (body as { detail?: unknown } | null)?.detail
  if (typeof detail === 'string') return detail
  if (status === 422) return 'The request was not accepted. See the highlighted fields.'
  if (status >= 500) return 'The server had a problem. Is the API running?'
  return `The server answered ${status}.`
}

async function request<T>(method: 'GET' | 'POST', path: string, body?: unknown, auth = true): Promise<T> {
  const headers: Record<string, string> = {}
  if (body !== undefined) headers['Content-Type'] = 'application/json'
  const session = getSession()
  if (auth && session) headers.Authorization = `Bearer ${session.token}`
  let response: Response
  try {
    response = await fetch(path, { method, headers, body: body === undefined ? undefined : JSON.stringify(body) })
  } catch {
    throw new ApiError(0, 'Cannot reach the server. Is the API running?', null)
  }
  const text = await response.text()
  let data: unknown = null
  try {
    data = text ? JSON.parse(text) : null
  } catch {
    data = text
  }
  if (!response.ok) {
    if (response.status === 401 && auth) {
      clearSession(typeof (data as { detail?: unknown })?.detail === 'string'
        ? String((data as { detail: string }).detail)
        : 'Your session has ended. Sign in again.')
    }
    throw new ApiError(response.status, messageFor(response.status, data), data)
  }
  return data as T
}

export const api = {
  signInOptions: () => request<{ users: User[] }>('GET', '/api/v1/auth/login', undefined, false),
  login: (username: string) => request<SessionResponse>('POST', '/api/v1/auth/login', { username }, false),
  refresh: () => request<SessionResponse>('POST', '/api/v1/auth/refresh'),
  me: () => request<{ user: User; expires_at: string }>('GET', '/api/v1/auth/me'),
  rule: () => request<RuleView>('GET', '/api/v1/rules/disbursement-routing'),
  comparison: () => request<ComparisonReport>('GET', '/api/v1/comparisons/disbursement-routing'),
  runChecks: () => request<TestReport>('POST', '/api/v1/rules/disbursement-routing/tests'),
  decide: (body: Record<string, unknown>) =>
    request<Decision>('POST', '/api/v1/decisions/disbursement-routing/evaluate', body),
}
