// One colour and one icon per route, used on every screen. Never colour alone: the icon and the
// label always come with it.
import type { ComponentType, SVGProps } from 'react'
import type { Route } from './api'
import { ArrowIcon, HoldIcon, PhoneIcon, SupervisorIcon } from './icons'

export interface RouteStyle {
  label: string
  /** What happens next, from the procedure's "What each route means". */
  meaning: string
  color: string
  background: string
  border: string
  Icon: ComponentType<SVGProps<SVGSVGElement> & { title?: string }>
}

export const ROUTE_ORDER: Route[] = ['STRAIGHT_THROUGH', 'CALLBACK', 'SUPERVISOR_APPROVAL', 'HOLD']

export const ROUTES: Record<Route, RouteStyle> = {
  STRAIGHT_THROUGH: {
    label: 'Straight through',
    meaning: 'The system releases the payment straight away, with no manual review.',
    color: '#13603a',
    background: '#e2f3e8',
    border: '#86c9a0',
    Icon: ArrowIcon,
  },
  CALLBACK: {
    label: 'Callback',
    meaning:
      'An operations associate calls the client on the phone number on file before the latest contact change, and confirms the payee and amount.',
    color: '#1a4a9c',
    background: '#e5edfb',
    border: '#96b4ea',
    Icon: PhoneIcon,
  },
  SUPERVISOR_APPROVAL: {
    label: 'Supervisor approval',
    meaning:
      'An operations supervisor (not the person who entered the request) reviews the request and its documents.',
    color: '#58318f',
    background: '#efe7fa',
    border: '#bea5e6',
    Icon: SupervisorIcon,
  },
  HOLD: {
    label: 'Hold',
    meaning: 'Compliance or legal investigate. Operations do not release the payment.',
    color: '#9f1f17',
    background: '#fce6e4',
    border: '#eb9f97',
    Icon: HoldIcon,
  },
}

export function isRoute(value: unknown): value is Route {
  return typeof value === 'string' && value in ROUTES
}
