# relucloud-theme

> **Copyright (c) 2026 ReLU Technologies Private Limited — Confidential**

Portable ReLU Cloud design system. One source of truth for colors, type, and
shared visual utilities, consumable in two different ways depending on what
you're theming:

1. **CSS tokens** (`tokens/`) — plain CSS custom properties and utility
   classes. No build tooling required. This is the layer that applies to
   *everything*, including third-party forks (Grafana, Keycloak, Redpanda
   console, agent framework consoles) via override stylesheets.
2. **React primitives + Tailwind preset** (`react/`, `tailwind-preset.js`) —
   for first-party React apps (`tenant-portal`, AppCraft-generated tenant
   apps, any future first-party `.p.relucloud.in` service). Optional layer
   on top of the CSS tokens.

Default theme values were extracted from `agents-serving/relucloud-web`
(navy/brand-indigo/violet/cyan/amber palette, Inter + JetBrains Mono).

---

## Repository layout

```
relucloud-theme/
├── tokens/
│   ├── index.css        ← single entry point, import this one file
│   ├── colors.css        ← --rc-* CSS custom properties (the palette)
│   ├── typography.css    ← font-face + font family tokens
│   └── utilities.css     ← .rc-glass, .rc-glow-*, .rc-text-gradient, etc.
├── fonts/                ← self-hosted JetBrains Mono woff2 files
├── tailwind-preset.js    ← Tailwind config preset (React/Tailwind apps only)
└── react/
    └── src/
        ├── index.ts      ← package entry point
        └── GlassCard.tsx ← example base primitive built on the CSS tokens
```

---

## Consuming this repo

No npm registry publish — two ways to pull it in, depending on the consumer.
Both resolve over SSH to `git@github.com`, so they require SSH access to
`relusys-com` repos — if your default GitHub SSH identity doesn't have that
access, configure a host alias for a key that does (local git/SSH config,
not something this repo prescribes).

### React + Tailwind consumers (first-party npm apps)

Install straight from this git repo, tracking `main`'s HEAD:

```json
// package.json
"dependencies": {
  "@relucloud/theme": "github:relusys-com/relucloud-theme#main"
}
```

`npm install` re-resolves to whatever's on `main` right now — no submodule,
no separate pin-bump step. See this repo's `CLAUDE.md` for what tracking
`main` implies for what's allowed to land there.

```js
// tailwind.config.js
import relucloudPreset from '@relucloud/theme/tailwind-preset'

export default {
  presets: [relucloudPreset],
  content: ['./index.html', './src/**/*.{ts,tsx}', './node_modules/@relucloud/theme/react/src/**/*.{ts,tsx}'],
}
```

```tsx
// main.tsx — import once at the app root
import '@relucloud/theme/tokens/index.css'
```

```tsx
import { GlassCard } from '@relucloud/theme'
```

Inter itself is loaded via the Google Fonts `<link>` tag in each consuming
app's `index.html` (matching the original `relucloud-web` setup) — it is not
self-hosted here. JetBrains Mono is self-hosted (`fonts/`) since it is only
used for a handful of code/monospace accents.

### Plain CSS consumers (third-party forks, no package manager)

Forks like Grafana/Keycloak/Redpanda console have no `npm install` step at
all. For these, add this repo as a git submodule instead:

```bash
git submodule add git@github.com:relusys-com/relucloud-theme.git relucloud-theme
git submodule update --init --remote   # --remote tracks main, same as the npm path
```

```css
/* your app's entry stylesheet */
@import '../relucloud-theme/tokens/index.css';
```

Then use `var(--rc-accent)`, `.rc-glass`, `.rc-text-gradient`, etc. directly
— no React, no build step beyond a normal CSS import/bundle.

---

## Versioning

No independent npm registry publish. npm consumers track `main`'s HEAD
directly (`github:relusys-com/relucloud-theme#main`); submodule consumers
use `git submodule update --remote` to do the same. Notable releases are
still tagged (`git tag vX.Y.Z`) for changelog/rollback reference, but tags
aren't the day-to-day install mechanism for either consumption path.

---

## Scope note

This repo replaces the `relucloud-theme` repo previously referenced only by
name in `platform/repo-structure.md` §"Theming Strategy" — that section
described per-service override folders (`keycloak/`, `grafana/`, `langflow/`)
for third-party forks. Those override folders are still the right home for
fork-specific CSS overrides; add them here as siblings to `tokens/` as each
fork gets themed (e.g. `keycloak/theme.css`, `grafana/theme.css`), each one
built on top of the same `tokens/colors.css` custom properties rather than
hardcoding a second copy of the palette.
