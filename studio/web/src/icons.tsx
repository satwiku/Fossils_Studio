// Small inline icons (no icon font, so they look the same on every machine).
import type { SVGProps } from 'react'

type IconProps = SVGProps<SVGSVGElement> & { title?: string }

function Svg({ title, children, ...rest }: IconProps) {
  return (
    <svg
      viewBox="0 0 24 24"
      width="1.15em"
      height="1.15em"
      fill="none"
      stroke="currentColor"
      strokeWidth={2.2}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden={title ? undefined : true}
      role={title ? 'img' : undefined}
      focusable="false"
      {...rest}
    >
      {title ? <title>{title}</title> : null}
      {children}
    </svg>
  )
}

/** Straight through: an arrow going straight on. */
export function ArrowIcon(p: IconProps) {
  return (
    <Svg {...p}>
      <circle cx="12" cy="12" r="9.5" />
      <path d="M7.5 12h8.5M12.5 8l4 4-4 4" />
    </Svg>
  )
}

/** Callback: a phone. */
export function PhoneIcon(p: IconProps) {
  return (
    <Svg {...p}>
      <path d="M5 3.5h3.2l1.6 4.2-2.1 1.4a11 11 0 0 0 7.2 7.2l1.4-2.1 4.2 1.6V19a2 2 0 0 1-2 2A16.5 16.5 0 0 1 3 5.5a2 2 0 0 1 2-2z" />
    </Svg>
  )
}

/** Supervisor approval: a person with a tick. */
export function SupervisorIcon(p: IconProps) {
  return (
    <Svg {...p}>
      <circle cx="9.5" cy="7.5" r="3.5" />
      <path d="M3 20c0-3.6 2.9-6.2 6.5-6.2 1.5 0 2.9.4 4 1.2" />
      <path d="M15 18.2l2.2 2.2 4.3-4.6" />
    </Svg>
  )
}

/** Hold: a stop sign. */
export function HoldIcon(p: IconProps) {
  return (
    <Svg {...p}>
      <path d="M8.2 2.8h7.6l5.4 5.4v7.6l-5.4 5.4H8.2l-5.4-5.4V8.2z" />
      <path d="M8 12h8" />
    </Svg>
  )
}

export function SameIcon(p: IconProps) {
  return (
    <Svg {...p}>
      <path d="M5 12.5l4.5 4.5L19 7.5" />
    </Svg>
  )
}

export function DiffIcon(p: IconProps) {
  return (
    <Svg {...p}>
      <path d="M5 9h14M5 15h14M15.5 4.5l-7 15" />
    </Svg>
  )
}

export function PassIcon(p: IconProps) {
  return (
    <Svg {...p}>
      <circle cx="12" cy="12" r="9.5" />
      <path d="M7.5 12.5l3 3 6-6.5" />
    </Svg>
  )
}

export function FailIcon(p: IconProps) {
  return (
    <Svg {...p}>
      <circle cx="12" cy="12" r="9.5" />
      <path d="M8.5 8.5l7 7M15.5 8.5l-7 7" />
    </Svg>
  )
}

export function WarnIcon(p: IconProps) {
  return (
    <Svg {...p}>
      <path d="M12 3.5l9.5 16.5h-19z" />
      <path d="M12 10v4.5M12 17.5v.2" />
    </Svg>
  )
}

export function InfoIcon(p: IconProps) {
  return (
    <Svg {...p}>
      <circle cx="12" cy="12" r="9.5" />
      <path d="M12 11v6M12 7.5v.2" />
    </Svg>
  )
}

export function PointerIcon(p: IconProps) {
  return (
    <Svg {...p}>
      <path d="M19 12H6M10 7l-5 5 5 5" />
    </Svg>
  )
}
