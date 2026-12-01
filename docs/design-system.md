# Headcounter design system

The dashboard is a working tool for a caterer standing in a venue office, often
on a laptop next to the CCTV recorder and sometimes on a phone in the hall. It
should feel calm, exact and quietly premium, like a well-made event folio, not
a security console and not a generic SaaS template.

How this was put together: the rules below follow the public *taste-skill*
(minimalist and v1 variants: one accent, no Inter, no pure black, tabular
numbers, composed empty states, skeleton loading, reduced motion), the
*awesome-design-skills* authoring structure (premium / refined: principles,
tokens, components, accessibility, QA checklist) and the *Vercel Web Interface
Guidelines* (focus, forms, motion, content, performance). See the PR notes for
which sources were read.

## 1. Principles

1. **The numbers are the interface.** Counts are large, tabular and labelled
   in plain words (unique guests, confirmed entries, confirmed exits). Raw
   detections and zone observations are always shown smaller and labelled as
   technical, never confused with guests.
2. **One accent, used sparingly.** Brass marks the one thing you can act on or
   the one thing that is current (active tab, running event, peak bar).
   Everything else is ink on warm paper.
3. **Status by word first, colour second.** Every status chip carries a word
   (Online, Offline, Running, Needs review). Colour only reinforces it.
4. **Nothing invented.** Empty states explain how data arrives; no sample
   numbers, demo feeds or placeholder people are ever shown.
5. **Two levels, always clear.** The app level (Events, Camera Setup,
   Settings) and the event level (Overview, Live cameras, People, Activity,
   Event settings). Inside an event the event name and a route back to all
   events are always visible.

## 2. Colour tokens

Defined once on `:root` in `app.css`; dark values in `[data-theme="dark"]` and
the system-dark media query. Contrast ratios are WCAG 2 against the page
background (checked with a script, not estimated).

| Token | Light | Dark | Use | Contrast (light) |
|---|---|---|---|---|
| `--bg` | `#F7F5F0` | `#151412` | page (warm paper) | |
| `--surface` | `#FFFFFF` | `#1D1B18` | cards, dialogs, tables | |
| `--sunken` | `#EFECE5` | `#24221E` | inputs, video wells, segmented controls | |
| `--line` | `#E4E0D7` | `#2F2C27` | hairlines, card borders | |
| `--line-strong` | `#D3CDC1` | `#3D3933` | input borders, dividers that matter | |
| `--ink` | `#1F1C17` | `#EDE9E1` | text, primary buttons | 15.6 : 1 |
| `--ink-2` | `#5E584D` | `#B3AC9F` | secondary text | 6.5 : 1 |
| `--ink-3` | `#6F685B` | `#968F82` | captions, meta, axis labels | 5.1 : 1 |
| `--accent` | `#8A5A1C` | `#D6A35E` | brass: active nav, links, focus ring, peak bar | 5.4 : 1 |
| `--accent-soft` | `#F3E9DA` | `#2E261B` | selected rows, active chips | |
| `--ok` / `--ok-soft` | `#245638` / `#E2EFE5` | `#7FBF95` / `#1C2A21` | Online, Running, confirmed | 7.2 : 1 on soft |
| `--warn` / `--warn-soft` | `#6B4700` / `#F5E6C3` | `#E0B25C` / `#2E2614` | Connecting, Needs review, Not tested | 6.7 : 1 on soft |
| `--bad` / `--bad-soft` | `#8E2F22` / `#F7E1DC` | `#E58A7B` / `#33201C` | Offline, Test failed, delete | 6.5 : 1 on soft |

Rules: no gradients, no glass, no pure black or pure white text on colour; the
warn chip is always a filled chip so it never reads as the accent; video
overlays use their own fixed high-contrast colours because they sit on
unknown footage.

## 3. Typography

All three faces are self-hosted from `static/fonts/` (SIL OFL 1.1), so the
venue PC needs no internet.

| Role | Face | Size / line-height | Weight |
|---|---|---|---|
| Hero number (Overview) | Instrument Serif | 64 / 1.0 (44 on phones) | 400 |
| Event name (event header) | Instrument Serif | 34 / 1.1 (28 on phones) | 400 |
| Page title | Geist | 22 / 1.25 | 600, letter-spacing -0.01em |
| Section title | Geist | 15 / 1.35 | 600 |
| Body | Geist | 14 / 1.5 | 400 |
| Small, meta | Geist | 12.5 / 1.45 | 450 |
| Overline label | Geist | 11.5 / 1.3, uppercase, +0.06em | 550 |
| IDs, times, file names | Geist Mono | 12.5 / 1.4 | 450 |

- Serif only for the event's name and the single most important figure. Never
  for UI controls, tables or body text.
- Every number uses `font-variant-numeric: tabular-nums`.
- Headings use `text-wrap: balance`; the ellipsis is the real `…` character.

## 4. Spacing, radius, elevation

- 4 px base scale: `--s1` 4, `--s2` 8, `--s3` 12, `--s4` 16, `--s5` 24,
  `--s6` 32, `--s7` 48.
- Page gutter 32 px desktop, 16 px phone. Max content width 1280 px (live
  cameras may use the full width).
- Radii: `--r-sm` 6 (chips, inputs), `--r` 10 (cards, buttons), `--r-lg` 14
  (dialogs). Photos use `--r` too; nothing is fully rounded except status dots.
- Elevation: cards are flat with a 1 px `--line` border. `--shadow-1`
  (0 1px 2px rgb(31 28 23 / 6%)) for raised controls, `--shadow-2`
  (0 12px 32px -12px rgb(31 28 23 / 22%)) for dialogs and menus only.

## 5. Layout and navigation

- **App level:** a slim left rail on desktop (240 px) with the wordmark and
  three items: Events, Camera Setup, Settings. Processor status sits at the
  bottom of the rail. On phones the rail becomes a top bar with the same three
  items.
- **Event level:** the rail swaps to the event's own sections, with "All
  events" as the first link and the event name, date and status at the top.
  On phones the event sections become a horizontally scrolling tab strip under
  the event header (no hidden hamburger).
- URLs: `#/events`, `#/cameras`, `#/settings`, `#/e/<event-id>/overview`,
  `…/live`, `…/people`, `…/people/GUEST_001`, `…/activity`, `…/settings`.
  Every view is a link that survives reload and the back button.

## 6. Components

**Buttons.** Primary: ink fill, white text (one per view). Secondary: surface
fill, `--line-strong` border. Quiet: text only, ink-2. Danger: `--bad` text on
surface; becomes filled only inside the confirm dialog. Height 36 (32 small),
radius 10, label is a specific verb ("Create event", "Test connection",
"Delete G-0004's profile"). Busy state keeps the label and adds "…".

**Cards.** Used only where items repeat (events, cameras, guests). Surface, 1 px
line, radius 10, 16–20 px padding, no shadow. Sections that are not repeating
items are plain blocks separated by space and a hairline, not cards.

**Status chip.** 22 px high, radius 6, dot + word, filled soft background.
Words: Online, Connecting, Offline, Disabled, Tested, Test failed, Not tested,
Running, Setting up, Stopped, Needs review.

**Zone badge.** Outline chip in `--line-strong`, uppercase overline type:
ENTRY, HALL, BUFFET, EXIT.

**Stat block.** Overline label, tabular number, one-line definition beneath
("Counted once each, however often seen"). Groups of stats sit in one row
divided by hairlines rather than as separate cards.

**Tables.** Surface, header row in overline type on `--sunken`, 44 px rows,
hairline separators, numbers right-aligned and tabular, rows that open
something are links (whole row is the target, with a visible focus ring).

**Tabs / segmented control.** Text tabs with a 2 px brass underline for the
active one in the event header; segmented control on `--sunken` for view
switches (grid / single).

**Dialogs.** Native `<dialog>`, radius 14, `--shadow-2`, 24 px padding, title
+ one-sentence consequence + actions right-aligned (Cancel, then the verb).
Destructive confirmation asks the user to type the guest code.
`overscroll-behavior: contain`.

**Forms.** Labels above fields, 36 px inputs on `--sunken` with
`--line-strong` border, brass focus ring, helper text in ink-3 under the
field, errors inline under the field in `--bad` and the first error focused.
RTSP fields: `autocomplete="off"`, `spellcheck="false"`, the saved password is
shown only as `****`.

**Photos.** Fixed 3:4 frames with `object-fit: cover` on `--sunken`, explicit
width and height, lazy loaded below the fold. Captions: label in overline type
(GUEST ENTERED HALL), time in mono.

**Live video tile.** 16:9 well on near-black (`#12110F`), the video fitted with
`object-fit: contain`, canvas overlay for boxes and the counting line, header
row with camera name, zone badge and status chip; footer with fps, people in
view and last frame time.

**Loading.** Skeleton blocks in `--sunken` with a 1.2 s opacity pulse sized like
the content they replace. Never a spinner in the middle of a page.

**Empty states.** A short title, one sentence on how data arrives, and the one
action that moves things forward (for example "Add your first camera"). No
illustrations, no fake rows.

**Charts.** Inline SVG, ink-3 axes with few ticks, one series in ink, the
highlighted value (peak) in brass, labels directly on the chart instead of a
legend, `role="img"` with an `aria-label` sentence.

## 7. Motion

Only `opacity` and `transform`, 150–200 ms, `cubic-bezier(.2,.7,.2,1)`. Used
for dialog entry, chip changes and new activity rows. Everything respects
`prefers-reduced-motion: reduce` (animations off). Never `transition: all`.

## 8. Accessibility and content

- Visible `:focus-visible` ring (2 px brass, 2 px offset) on every control.
- Semantic elements: `<nav>`, `<main>`, `<button>` for actions, `<a>` for
  navigation; a skip link to the main content.
- Icon-only buttons have `aria-label`; live counts use `aria-live="polite"`.
- Hit targets at least 32 px (44 px on touch).
- Words, not jargon: "Confirmed entries", not "crossings"; "Camera link",
  not "source"; technical terms appear only in Settings and Activity.
- Dates and times use `Intl.DateTimeFormat` in the browser's locale.

## 9. QA checklist (run before every release)

- [ ] No colour outside the tokens; one accent per view.
- [ ] No fake numbers, feeds or people anywhere, including empty states.
- [ ] Page works at 1440 px and 390 px with no horizontal scroll.
- [ ] Keyboard: every action reachable, focus visible, dialogs trap focus and
      close on Escape.
- [ ] Reduced motion honoured.
- [ ] RTSP passwords never appear in the page, network responses or logs;
      no file-system paths shown.
- [ ] Destructive actions need confirmation and say exactly what is kept.
- [ ] Event pages show only that event's people, photos and activity.
