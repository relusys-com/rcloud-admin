// Copyright (c) 2026 ReLU Technologies Private Limited. All rights reserved.
import type { ReactNode } from 'react'

interface GlassCardProps {
  children: ReactNode
  as?: 'div' | 'a'
  href?: string
  className?: string
}

/** Base card primitive using the .rc-glass / .rc-glass-hover tokens from tokens/utilities.css */
export function GlassCard({ children, as = 'div', href, className = '' }: GlassCardProps) {
  const classes = `rc-glass rc-glass-hover ${className}`.trim()
  if (as === 'a') {
    return (
      <a href={href} className={classes}>
        {children}
      </a>
    )
  }
  return <div className={classes}>{children}</div>
}
