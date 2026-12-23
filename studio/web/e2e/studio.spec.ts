// Fossils Studio end to end: sign-in, Compare, Decide, Checks, Rule, Graph.
// Each test saves a screenshot of its view in workspace/screenshots/ (gitignored).
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { expect, test, type Page } from '@playwright/test'

const repoRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../../..')
const shot = (name: string) => path.join(repoRoot, 'workspace', 'screenshots', name)

async function signIn(page: Page) {
  await page.goto('/login')
  await page.getByRole('button', { name: /Riya/ }).click()
  await expect(page.getByTestId('user-box')).toBeVisible()
}

async function open(page: Page, view: string) {
  await page.getByRole('navigation', { name: 'Views' }).getByRole('link', { name: view, exact: true }).click()
}

test('signing in shows the user and role; refresh and sign-out work', async ({ page }) => {
  await page.goto('/')
  await expect(page).toHaveURL(/\/login$/) // every view needs a session
  await expect(page.getByRole('button', { name: /Riya/ })).toBeVisible()
  await expect(page.getByRole('button', { name: /Sam/ })).toBeVisible()
  await expect(page.getByRole('button', { name: /Gita/ })).toBeVisible()
  await page.screenshot({ path: shot('01-sign-in.png'), fullPage: true })

  await page.getByRole('button', { name: /Riya/ }).click()
  await expect(page).toHaveURL(/\/$/)
  const user = page.getByTestId('user-box')
  await expect(user).toContainText('Riya')
  await expect(user).toContainText('Runner')
  await expect(page.getByTestId('session-until')).toContainText('Signed in until')

  await page.getByRole('button', { name: 'Refresh session' }).click()
  await expect(page.getByRole('status')).toHaveText(/Session refreshed/)

  await page.reload() // the session survives a reload
  await expect(user).toContainText('Riya')

  await page.getByRole('button', { name: 'Sign out' }).click()
  await expect(page).toHaveURL(/\/login$/)
  await page.goto('/decide')
  await expect(page).toHaveURL(/\/login$/)
})

test('Compare loads, shows 3 differences, and the filter works', async ({ page }) => {
  await signIn(page)
  await expect(page.getByRole('heading', { name: 'Legacy system vs rules engine' })).toBeVisible()
  await expect(page.getByTestId('compare-summary')).toHaveText('10 cases · 7 match · 3 differ')
  await expect(page.getByTestId('mock-notice')).toContainText('MOCK DATA')

  const rows = page.getByTestId('case-row')
  await expect(rows).toHaveCount(10)
  const differing = page.locator('[data-testid="case-row"][data-match="false"]')
  await expect(differing).toHaveCount(3)
  for (const row of await differing.all()) await expect(row).toContainText('Different') // a word, not just colour
  await page.screenshot({ path: shot('02-compare.png'), fullPage: true })

  await page.getByRole('button', { name: /Only differences/ }).click()
  await expect(rows).toHaveCount(3)
  await expect(rows.nth(0)).toHaveAttribute('data-case', 'C-03')
  await expect(rows.nth(1)).toHaveAttribute('data-case', 'C-06')
  await expect(rows.nth(2)).toHaveAttribute('data-case', 'C-09')
  await page.screenshot({ path: shot('03-compare-only-differences.png'), fullPage: true })

  await page.getByRole('button', { name: /All cases/ }).click()
  await expect(rows).toHaveCount(10)

  // Details: C-06, the procedure's own example ($300,000 after a phone change last week).
  await page.locator('[data-case="C-06"]').click()
  const detail = page.getByTestId('case-detail')
  await expect(page.getByTestId('verdict')).toContainText('disagree on the route and the reason code')
  await expect(detail.getByTestId('explanation')).toContainText('row 3')
  await expect(detail.getByTestId('inputs')).toContainText('$300,000.00')
  const table = detail.getByTestId('decision-table')
  await expect(table.locator('tr[data-row="3"]')).toHaveAttribute('data-state', 'matched')
  await expect(table.locator('tr[data-row="5"]')).toContainText('Legacy answer')
  await page.screenshot({ path: shot('04-compare-case-C-06.png'), fullPage: true })
})

test('Decide returns SUP-LARGE for the procedure’s own $300,000 example', async ({ page }) => {
  await signIn(page)
  await open(page, 'Decide')
  await page.getByLabel('Amount (USD)', { exact: true }).fill('300000')
  await page.getByRole('group', { name: 'Contact change on record' }).getByLabel('Yes').check()
  await page.getByLabel('Days since contact change', { exact: true }).fill('7') // "last week"
  await page.getByRole('button', { name: 'Decide the route' }).click()

  const result = page.getByTestId('decision-result')
  await expect(result).toHaveAttribute('data-route', 'SUPERVISOR_APPROVAL')
  await expect(result).toContainText('Supervisor approval')
  await expect(result.getByTestId('reason-code')).toHaveText('SUP-LARGE')
  await expect(result.getByTestId('matched-row')).toHaveText('Row 3')
  await expect(page.getByTestId('decision-table').locator('tr[data-row="3"]')).toHaveAttribute('data-state', 'matched')
  await page.screenshot({ path: shot('05-decide.png'), fullPage: true })

  // A request error is shown next to its field, and nothing is routed.
  await page.getByLabel('Request ID', { exact: true }).fill('')
  await page.getByRole('button', { name: 'Decide the route' }).click()
  await expect(page.locator('[data-field="request_id"]').getByRole('alert')).toBeVisible()
  await expect(result).toHaveCount(0)
  await page.screenshot({ path: shot('06-decide-request-error.png'), fullPage: true })
})

test('Checks runs and shows 83 passed: 72 boundary tests and 11 golden tests', async ({ page }) => {
  await signIn(page)
  await open(page, 'Checks')
  const notArrived = page.getByText(/arrived yet/i)
  await expect(notArrived).toHaveCount(0)
  await page.getByRole('button', { name: 'Run checks' }).click()
  await expect(page.getByTestId('passed-count')).toHaveText('83 passed')
  await expect(page.getByTestId('failed-count')).toHaveText('0 failed')
  await expect(page.getByTestId('check-row')).toHaveCount(83)
  await expect(page.locator('[data-testid="check-row"][data-passed="false"]')).toHaveCount(0)

  const golden = page.getByRole('region', { name: 'Golden tests from the Business SME' })
  await expect(golden).toContainText('11 of 11 passed')
  await expect(golden.getByTestId('check-row')).toHaveCount(11)
  await expect(golden.getByTestId('check-row').first()).toContainText('GT-01')
  await expect(golden.getByTestId('check-row').last()).toContainText('GT-11')
  await expect(page.getByRole('region', { name: 'Our boundary tests' })).toContainText('72 of 72 passed')
  // the golden tests are the referee: their panel comes above ours
  await expect(page.getByRole('region').getByRole('heading', { level: 2 })).toHaveText([
    'Golden tests from the Business SME',
    'Our boundary tests',
  ])
  await expect(notArrived).toHaveCount(0)
  await page.screenshot({ path: shot('07-checks.png'), fullPage: true })
})

test('Rule shows the data check, the 7 rows as written, thresholds, assumptions and versions', async ({ page }) => {
  await signIn(page)
  await open(page, 'Rule')
  await expect(page.getByTestId('data-check').locator('tbody tr')).toHaveCount(9)
  const table = page.getByTestId('procedure-table')
  await expect(table.locator('tbody tr')).toHaveCount(7)
  await expect(table.locator('tr[data-row="3"]')).toContainText('250,000.00 or more')
  await expect(table.locator('tr[data-row="4"]')).toContainText('Under 30')
  await expect(page.getByTestId('parameters').locator('tbody tr')).toHaveCount(5)
  await expect(page.getByTestId('assumptions').locator('li')).toHaveCount(7)
  await expect(page.getByTestId('versions')).toContainText('DISB-ROUTE-001, version 0.1')
  await expect(page.getByTestId('versions')).toContainText(/mv-[0-9a-f]{12}/)
  await page.screenshot({ path: shot('08-rule.png'), fullPage: true })
})

test('Graph flows from the request to the routes; clicking a row shows its condition', async ({ page }) => {
  await signIn(page)
  await open(page, 'Graph')
  await expect(page.getByTestId('graph-node-row-7')).toBeVisible()
  await page.screenshot({ path: shot('09-graph.png'), fullPage: true })
  await page.getByTestId('graph-node-row-3').click()
  const details = page.getByTestId('row-details')
  await expect(details).toContainText('$250,000.00 or more')
  await expect(details).toContainText('SUP-LARGE')
  await expect(details).toContainText('Supervisor approval')
  await page.screenshot({ path: shot('10-graph-row-3.png'), fullPage: true })
})
