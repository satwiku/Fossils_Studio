// The signed-in session: the token, when it ends, and who it belongs to.
// Kept in localStorage so a page reload keeps you signed in for the token's 24 hours (demo only).
import { useSyncExternalStore } from 'react'
import type { SessionResponse, User } from './api'

export interface Session {
  token: string
  expiresAt: string
  user: User
}

const KEY = 'fossils-studio.session'
const listeners = new Set<() => void>()
let endedMessage: string | null = null

function load(): Session | null {
  try {
    const raw = localStorage.getItem(KEY)
    if (!raw) return null
    const s = JSON.parse(raw) as Session
    if (!s.token || !s.expiresAt || !s.user || Date.parse(s.expiresAt) <= Date.now()) {
      localStorage.removeItem(KEY)
      return null
    }
    return s
  } catch {
    return null
  }
}

let current: Session | null = load()

function emit() {
  listeners.forEach((fn) => fn())
}

export function getSession(): Session | null {
  if (current && Date.parse(current.expiresAt) <= Date.now()) {
    clearSession('Your session has ended. Sign in again.')
  }
  return current
}

export function setSession(r: SessionResponse) {
  current = { token: r.access_token, expiresAt: r.expires_at, user: r.user }
  endedMessage = null
  localStorage.setItem(KEY, JSON.stringify(current))
  emit()
}

/** Sign out. `message` (if any) is shown once on the sign-in screen. */
export function clearSession(message: string | null = null) {
  current = null
  endedMessage = message
  localStorage.removeItem(KEY)
  emit()
}

export function takeEndedMessage(): string | null {
  const m = endedMessage
  endedMessage = null
  return m
}

function subscribe(fn: () => void) {
  listeners.add(fn)
  return () => listeners.delete(fn)
}

export function useSession(): Session | null {
  return useSyncExternalStore(subscribe, () => current)
}
