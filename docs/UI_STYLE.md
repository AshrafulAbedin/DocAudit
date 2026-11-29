# DocAudit UI style

An **editorial, glass, card-based** system: content first, generous whitespace, oversized
type, large rounded frosted-glass cards over a softly lit page, and **one accent**. Minimal:
nothing on a page repeats the navigation. Light **and** dark mode.

Replaces the earlier rizqsa.com-derived emerald + gold look (2026-11-29, owner's request).
Tokens live once, as CSS variables, in [`frontend/src/app/globals.css`](../frontend/src/app/globals.css)
and are exposed to Tailwind through `@theme`.

## Principles

- **Content first.** Headings carry the hierarchy; icons only where they explain something.
- **Glass.** Cards (`.surface`) and bars (`.glass`) are translucent with a backdrop blur
  (22-24px, saturate 160%), a light 1px edge, an inner top highlight and one soft shadow.
  Behind them, `.ambient` (in the root layout) draws three large blurred glows (lime,
  lavender, peach; dimmer in dark) that drift over ~38s. Without `backdrop-filter` the glass
  falls back to a near-opaque fill.
- **No repetition.** The header nav is the only navigation: no duplicate Upload/Log in
  buttons, no page eyebrows restating the section, a one-line footer. The overview is the
  upload page: a headline, the drop zone with its file list, and the live workspace card
  (`/upload` redirects there).
- **One accent.** A highlighter green (`marker`) marks evidence and the key word of a
  heading, like a reviewer's pen. Nothing else is green-yellow.
- **Slight asymmetry.** Overview and dashboard use bento grids with one lead card
  (`md:col-span-4 md:row-span-2`), balanced by smaller cards beside it.
- **Mobile first.** Tables become stacked rows below `md`; the nav pills collapse into a menu
  below `lg`.

## Color

| Role | Light | Dark | Use |
|---|---|---|---|
| background | `#f2f1ec` | `#0b0b0d` | page, under the glows |
| card (glass) | white 62% | `rgb(30 30 34)` 66% | cards, bars, outline buttons |
| field-bg | white 72% | black 28% | inputs |
| surface-soft / muted | white 50% / ink 6% | white 5% / 7% | inner panels, tracks, skeletons |
| border | ink 9% | white 11% | dividers |
| line-strong | ink 22% | white 28% | hovered borders, link underlines |
| foreground | `#141413` | `#f6f5f1` | text, primary buttons |
| muted-foreground | `#55534d` | `#c6c4bd` | body copy, labels |
| ink-faint | `#7d7a72` | `#a09e96` | placeholders, big index numbers |
| primary | ink | paper | primary buttons, active pills |
| **marker** | `#d7f264` | `#d4ef5c` | evidence highlight, heading accent, selection |
| marker-ink / marker-soft | `#1d2405` / `#eff8c8` | `#161a05` / `#23290f` | text on marker / changed fields, tints |
| success / soft | `#2e6b47` / `#e7f0e9` | `#86d4a0` / `#13241a` | `completed`, reviewed |
| warning / soft | `#8b5c10` / `#f6eedc` | `#e9c070` / `#2a2212` | `needs_review` |
| danger / soft | `#b13b2e` / `#f9e9e6` | `#f29488` / `#2d1714` | `failed`, errors |
| info / soft | `#2c56a6` / `#e8eef8` | `#9db9f3` / `#151d2e` | processing, notes |

The heading highlighter (`.marker`) is a band under the lower third of the word in light
mode. **In dark mode the word itself is coloured** with the marker instead (light text over
a lime band read badly). Dark mode keeps body text at ~11:1 and secondary text at ~8:1
against the page, and the background glows dim, so nothing behind a card competes with it.

## Typography

- **Geist** for everything, **Geist Mono** for labels, numbers in metadata, page text
  (both SIL OFL, `next/font`).
- `.display`: weight 600, tracking -0.045em, leading 0.98. Page titles 2.6rem (phone) to
  4.25rem; the overview hero up to 5.5rem.
- `.eyebrow`: mono, 11.5px, uppercase, tracking 0.14em, muted. Labels values and small
  sections ("WAITING FOR REVIEW", "YOUR WORKSPACE"); never a page title's twin.
- Body 16-17px, `leading-relaxed`, max ~42rem wide. Card titles 20-24px / 600, tracking -0.03em.
- `tabular-nums` for every amount and count.

## Shape and spacing

| Token | Value | Use |
|---|---|---|
| radius-3xl | 26px | prominent cards (`.surface`) |
| radius-2xl | 20px | inner panels, notes |
| radius-lg / xl | 14 / 16px | inputs (`.field`) |
| full | pill | buttons, chips, segmented controls, badges |

Page column: `shell` utility, max 76rem, 20px side padding (32px from `sm`). Sections
breathe: 80-112px between landing sections, 16px gaps between cards, 24-36px card padding.

## Components

- **Buttons** (`ui/button.tsx`): pills in one height family (32 / 36 / 44 / 48px). Primary is
  ink on paper (paper on ink in dark), outline is a card with a border, ghost is text,
  `marker` exists for a rare highlight CTA. A trailing arrow with `.nudge` slides 3px on hover.
- **Fields** (`ui/field.tsx`): `Input`, `SearchInput`, `NativeSelect` (native picker, our
  chevron), all on `.field`: 44px, 1px border, focus = ink border + soft 4px ring.
- **Segmented** (`ui/segmented.tsx`): pill group with a sliding active pill. Semantics by
  `kind`: `radio` (a mode), `tabs` (switches content), `toggle` (aria-pressed filter bar).
- **Cards**: `.surface` (border + card + 26px). Clickable cards add `.card-hover` (border
  firms up, rises 2px on a spring).
- **Lists instead of wide tables** where rows are the content (documents, review queue,
  compare results): one card, rows split by hairlines, column headings as eyebrows from `md`.
- **Empty states**: an eyebrow, a display-size sentence, one line of help, one action.
- **Loading**: `Skeleton` blocks with a slow sheen, shaped like what is coming.
- **Logo** (`site/logo.tsx`): a page built from 3×4 rounded tiles, top-left corner folded,
  one tile in highlighter green (the evidence); wordmark "Doc**Audit**" at 1.6rem bold with the
  highlighter under "Audit" (in dark mode "Audit" is lit green). Hover: the tiles pop in a
  diagonal wave (`--d` delay per tile), the green tile scans down the page, the highlighter
  fills behind "Audit"; press squashes it (`data-press`).
- **Two shells** (Next.js route groups): `(public)` for the landing page `/` and `/login`:
  the logo, theme toggle and one action (*Sign in*, or *Open workspace* when signed in), no
  workspace navigation (`site/public-chrome.tsx`). `(workspace)` for everything else
  (`/overview`, documents, review, search, compare, dashboard): the full header below.
- **Header** (72px): sticky glass bar with the logo, section pills, theme toggle and account
  initial. **Footer**: workspace links, the API status and the author credit.
- **Landing** (`app/(public)/page.tsx`): hero with the workflow reel, four numbered steps, an
  asymmetric bento of what makes it different, a closing call to action.
- **Sign-in** (`auth/sign-in-panel.tsx`): Firebase (*Continue with Google*, email + password,
  sign-up, reset, "resend confirmation") when configured, else the DocAudit password form.

## Motion

Motion explains state; it never decorates idle screens. Springs are tuned from
[sakuga-vfx](https://github.com/finktheartist/sakuga-vfx) (MIT): the same semi-implicit
Euler integrator (8 ms substeps, mass 1, stiffness `k`, damping `d`), used far more quietly
and without its drawn effects (smoke, bursts, sound-effect lettering), which don't fit an
audit tool.

| Piece | Where | Spec |
|---|---|---|
| Press spring | anything with `data-press` (every `Button`, segmented options, nav pills, the drop zone as `soft`) | squash 7% (soft 2.2%) flatter and 45% of that wider, k520 d24; release kicks an overshoot spring k380 d15. One delegated listener: `components/motion/press-springs.tsx`. Writes the `scale` property only while moving. |
| Sliding pill | header nav, `Segmented` | x and width on k340 d27; stretches up to 28px with speed, lands with a small overshoot (`use-sliding-indicator.ts`) |
| Counters | dashboard, workspace panel, compare results | critically damped k120 d22, never passes the value; screen readers get only the final value (`animated-number.tsx`) |
| CSS springs | hovers, reveals, progress | `--ease-spring` (k170 d18, ~5% overshoot, 0.7s), `--ease-snap` (k300 d26, 0.5s), `--ease-settle` (critically damped, 0.8s): the same springs sampled into `linear()` |
| Reveal | page headers, sections | `animate-rise`: from 14px down, transparent, on `--ease-spring`; siblings staggered 60ms via `.stagger` + `--i` |
| Highlighter | `.marker` words | band draws left to right, 0.9s, 0.35s delay |
| Theme switch | theme toggle | the new theme opens as a circle from the button (View Transitions API, 620ms); instant where unsupported |
| **Drawn effects** (sakuga-vfx) | only three moments: a batch finished uploading (`fxUploaded`: burst, smoke rings off the corners, a glint), an invoice saved (`fxSaved`: accent wedges, a puff), an invoice marked reviewed (`fxReviewed`: burst, crystal chips, a glint) | the library's own core, vendored unmodified in `src/vendor/sakuga-vfx/` (MIT), loaded on first use by `src/lib/fx.ts`, recoloured to ink outlines + white + highlighter green. One fixed canvas, no pointer events. No sound-effect lettering. |
| Workflow reel | login page | a 9s CSS loop: a document lands, a scan bar reads it, fields are marked one by one, "Totals add up" pops; a four-step rail (Upload, Read, Extract, Check) follows on the same clock. `reel-` rules in `globals.css`; a still frame with reduced motion |

**`prefers-reduced-motion: reduce` turns all of it off**: CSS animations and transitions
are cut to 0.01ms, and every JS spring checks `reducedMotion()` (`lib/motion.ts`) and jumps
straight to its end state. Fill mode is `backwards` so finished animations leave no
transform behind (no accidental containing blocks for fixed elements).

## Dark mode

Class strategy (`.dark` on `<html>`) via `next-themes`; follows the system until toggled,
remembered in `localStorage`, no flash on load. Smoked glass over a near-black page with
dim violet/teal/lime glows, paper-white primary controls, the accent word lit in
highlighter green. Text and status colours are lifted for contrast (see Color).
