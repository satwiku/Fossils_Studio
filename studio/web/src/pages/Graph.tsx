// The rule as a flow: the request's facts, the data check, rows 1 to 7 in order, and the four routes.
// Click a step to see its condition and reason code.
import { useMemo, useState, type CSSProperties } from 'react'
import { useQuery } from '@tanstack/react-query'
import {
  Background,
  Controls,
  Handle,
  MarkerType,
  Position,
  ReactFlow,
  type Edge,
  type Node,
  type NodeProps,
} from '@xyflow/react'
import '@xyflow/react/dist/style.css'
import { api, type Route, type RuleView } from '../api'
import { ErrorBox, Loading, ReasonCode, RouteBadge } from '../components/ui'
import { FIELD_HELP, labelFor } from '../labels'
import { ROUTES, ROUTE_ORDER } from '../routes'
import styles from './Graph.module.css'

type StepData = { kind: 'inputs' | 'check' | 'row'; title: string; subtitle: string; route?: Route; active: boolean }
type RouteData = { route: Route; active: boolean }
type StepNode = Node<StepData, 'step'>
type RouteNode = Node<RouteData, 'route'>

// Laid out by hand, so the picture is the same every time: the steps in one column, top to bottom,
// and each route level with the rows that lead to it (fitted to the canvas at close to full size).
const CHECK_Y = 120
const ROW_TOP = 235
const ROW_GAP = 98
const ROUTE_X = 560
const rowY = (row: number) => ROW_TOP + (row - 1) * ROW_GAP
const ROUTE_Y: Record<Route, number> = {
  HOLD: (rowY(1) + rowY(2)) / 2 + 3,
  SUPERVISOR_APPROVAL: (rowY(3) + rowY(4)) / 2 + 3,
  CALLBACK: (rowY(5) + rowY(6)) / 2 + 3,
  STRAIGHT_THROUGH: rowY(7) + 3,
}

function StepBox({ data }: NodeProps<StepNode>) {
  const r = data.route ? ROUTES[data.route] : null
  const style = r ? ({ '--route-color': r.color } as CSSProperties) : undefined
  return (
    <div
      className={`${styles.step} ${styles[data.kind]} ${data.active ? styles.active : ''}`}
      style={style}
      data-testid={`graph-node-${data.title.toLowerCase().replace(/\s+/g, '-')}`}
    >
      <Handle type="target" position={Position.Top} className={styles.handle} />
      <div className={styles.stepTitle}>{data.title}</div>
      <div className={styles.stepSubtitle}>{data.subtitle}</div>
      <Handle type="source" position={Position.Bottom} id="down" className={styles.handle} />
      <Handle type="source" position={Position.Right} id="right" className={styles.handle} />
    </div>
  )
}

function RouteBox({ data }: NodeProps<RouteNode>) {
  const r = ROUTES[data.route]
  return (
    <div
      className={`${styles.routeNode} ${data.active ? styles.active : ''}`}
      style={{ background: r.background, borderColor: r.color, color: r.color }}
    >
      <Handle type="target" position={Position.Left} className={styles.handle} />
      <r.Icon className={styles.routeIcon} />
      <span>{r.label}</span>
    </div>
  )
}

const nodeTypes = { step: StepBox, route: RouteBox }

function shortName(description: string): string {
  return description.split(':')[0]
}

function build(rule: RuleView, selected: string | null): { nodes: Node[]; edges: Edge[] } {
  const check = rule.steps[0]
  const nodes: Node[] = [
    {
      id: 'inputs',
      type: 'step',
      position: { x: 0, y: 0 },
      data: { kind: 'inputs', title: 'The request', subtitle: 'Amount, payee, contact change, restrictions, method', active: selected === 'inputs' },
    },
    {
      id: 'data_check',
      type: 'step',
      position: { x: 0, y: CHECK_Y },
      data: { kind: 'check', title: 'Data check', subtitle: 'Every fact present and readable', route: check.route, active: selected === 'data_check' },
    },
    ...rule.rows.map((r) => ({
      id: `row-${r.row}`,
      type: 'step',
      position: { x: 0, y: rowY(r.row) },
      data: { kind: 'row', title: `Row ${r.row}`, subtitle: shortName(r.description), route: r.route, active: selected === `row-${r.row}` },
    })),
    ...ROUTE_ORDER.map((route) => ({
      id: `route-${route}`,
      type: 'route',
      position: { x: ROUTE_X, y: ROUTE_Y[route] },
      data: { route, active: selected === `route-${route}` },
    })),
  ]

  const down = { stroke: '#7b8796', strokeWidth: 2 }
  const toRoute = (route: Route) => ({
    style: { stroke: ROUTES[route].color, strokeWidth: 2.5 },
    markerEnd: { type: MarkerType.ArrowClosed, color: ROUTES[route].color },
    labelStyle: { fill: ROUTES[route].color, fontWeight: 700, fontSize: 13 },
    labelBgStyle: { fill: '#fff' },
    labelBgPadding: [6, 3] as [number, number],
  })
  const edges: Edge[] = [
    { id: 'e-inputs', source: 'inputs', sourceHandle: 'down', target: 'data_check', style: down, markerEnd: { type: MarkerType.ArrowClosed, color: '#7b8796' } },
    {
      id: 'e-check-pass',
      source: 'data_check',
      sourceHandle: 'down',
      target: 'row-1',
      label: 'all facts readable',
      style: down,
      markerEnd: { type: MarkerType.ArrowClosed, color: '#7b8796' },
      labelStyle: { fontSize: 13, fill: '#4a5668' },
    },
    {
      id: 'e-check-fail',
      source: 'data_check',
      sourceHandle: 'right',
      target: `route-${check.route}`,
      label: `a fact is missing · ${check.reason_code}`,
      type: 'smoothstep',
      ...toRoute(check.route),
      style: { ...toRoute(check.route).style, strokeDasharray: '6 4' },
    },
  ]
  for (const r of rule.rows) {
    edges.push({ id: `e-row-${r.row}`, source: `row-${r.row}`, sourceHandle: 'right', target: `route-${r.route}`, label: r.reason_code, type: 'smoothstep', ...toRoute(r.route) })
    if (r.row < rule.rows.length) {
      edges.push({
        id: `e-next-${r.row}`,
        source: `row-${r.row}`,
        sourceHandle: 'down',
        target: `row-${r.row + 1}`,
        label: 'doesn’t apply',
        style: down,
        markerEnd: { type: MarkerType.ArrowClosed, color: '#7b8796' },
        labelStyle: { fontSize: 12, fill: '#6b7686' },
      })
    }
  }
  return { nodes, edges }
}

export function Graph() {
  const query = useQuery({ queryKey: ['rule'], queryFn: api.rule, staleTime: Infinity })
  const [selected, setSelected] = useState<string | null>(null)
  const graph = useMemo(() => (query.data ? build(query.data, selected) : null), [query.data, selected])

  if (query.isPending) return <Loading what="the graph" />
  if (query.error) return <ErrorBox error={query.error} />
  const rule = query.data

  return (
    <div className={styles.page}>
      <div className={styles.intro}>
        <h1>How a request flows through the rule</h1>
        <p>
          Every request goes through the data check, then rows 1 to 7 in order. The first row that applies sends it to
          its route. Click a step to see its condition and reason code.
        </p>
      </div>
      <div className={styles.layout}>
        <div className={styles.canvas} data-testid="graph">
          <ReactFlow
            nodes={graph!.nodes}
            edges={graph!.edges}
            nodeTypes={nodeTypes}
            nodesDraggable={false}
            nodesConnectable={false}
            elementsSelectable
            onNodeClick={(_, node) => setSelected(node.id)}
            onPaneClick={() => setSelected(null)}
            fitView
            fitViewOptions={{ padding: 0.04 }}
            minZoom={0.3}
            maxZoom={1.15}
          >
            <Background gap={24} color="#e3e7ed" />
            <Controls showInteractive={false} />
          </ReactFlow>
        </div>
        <aside className={styles.panel} aria-live="polite" data-testid="graph-panel">
          <Details rule={rule} selected={selected} />
          <div className={styles.picker}>
            <span>Or pick a step:</span>
            <div>
              {['inputs', 'data_check', ...rule.rows.map((r) => `row-${r.row}`)].map((id) => (
                <button key={id} type="button" aria-pressed={selected === id} onClick={() => setSelected(id)}>
                  {id === 'inputs' ? 'Request' : id === 'data_check' ? 'Data check' : `Row ${id.slice(4)}`}
                </button>
              ))}
            </div>
          </div>
        </aside>
      </div>
    </div>
  )
}

function Details({ rule, selected }: { rule: RuleView; selected: string | null }) {
  if (!selected) {
    return <p className={styles.placeholder}>Click a step in the flow to see its condition and reason code.</p>
  }
  if (selected === 'inputs') {
    return (
      <div className={styles.details}>
        <h2>The request</h2>
        <p>The facts the route depends on, all known when the request is entered:</p>
        <ul className={styles.facts}>
          {rule.steps[0].checks.map((c) => (
            <li key={c.field}>
              <strong>{labelFor(c.field)}</strong>
              <span>{FIELD_HELP[c.field]}</span>
            </li>
          ))}
        </ul>
      </div>
    )
  }
  if (selected === 'data_check') {
    const check = rule.steps[0]
    return (
      <div className={styles.details}>
        <h2>Data check</h2>
        <p className={styles.sub}>Before row 1</p>
        <p>{check.description.split('. A request that')[0]}.</p>
        <Then route={check.route} code={check.reason_code} label="If a fact is missing or unreadable" />
        <p className={styles.otherwise}>If every fact is readable: go on to row 1.</p>
      </div>
    )
  }
  if (selected.startsWith('route-')) {
    const route = selected.slice(6) as Route
    const r = ROUTES[route]
    const from = rule.rows.filter((x) => x.route === route).map((x) => `Row ${x.row}`)
    if (rule.steps[0].route === route) from.unshift('Data check')
    return (
      <div className={styles.details}>
        <RouteBadge route={route} size="lg" />
        <p>{r.meaning}</p>
        <p className={styles.otherwise}>Reached from: {from.join(', ')}</p>
      </div>
    )
  }
  const n = Number(selected.slice(4))
  const row = rule.rows.find((x) => x.row === n)
  if (!row) return null
  const table = rule.procedure_table
  const written = table.rows[n - 1]
    ?.map((cell, i) => ({ column: table.columns[i], cell }))
    .filter(({ column, cell }) => cell && !['Row', 'Route', 'Reason code'].includes(column))
  return (
    <div className={styles.details} data-testid="row-details">
      <h2>Row {row.row}</h2>
      <p className={styles.sub}>{shortName(row.description)}</p>
      <h3>Applies when</h3>
      {row.conditions.length ? (
        <ul className={styles.conditions}>
          {row.conditions.map((c) => (
            <li key={c.field}>{c.text}</li>
          ))}
        </ul>
      ) : (
        <p>Always: any request that gets this far.</p>
      )}
      {written && written.length ? (
        <p className={styles.written}>
          As written in the procedure: {written.map(({ column, cell }) => `${column}: ${cell}`).join('; ')}
        </p>
      ) : null}
      <Then route={row.route} code={row.reason_code} label="Then" />
      <p className={styles.otherwise}>
        {row.row < rule.rows.length ? `If it doesn’t apply: go on to row ${row.row + 1}.` : 'This is the last row.'}
      </p>
    </div>
  )
}

function Then({ route, code, label }: { route: Route; code: string; label: string }) {
  return (
    <div className={styles.then}>
      <span className={styles.thenLabel}>{label}</span>
      <RouteBadge route={route} />
      <span>
        Reason code <ReasonCode code={code} />
      </span>
    </div>
  )
}
