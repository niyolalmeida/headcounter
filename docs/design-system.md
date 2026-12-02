# Headcounter design system (v2: "Event folio")

Headcounter is used by a wedding caterer or venue manager, on the venue PC
in the office and sometimes on a phone in the hall. It is a commercial
event-management product first: each event is a photograph, a name and a
date. The guest-counting machinery lives one level down, inside the event.

**Design intent, in one sentence:** a calm, photographic event folio on warm
paper, where each event is recognisable at a glance from its cover photo and
the numbers inside are large, exact and plainly labelled.

## 0. Sources and how they were used

The four skills named in the brief were not installed in this environment
or on the venue PC, so their public versions were read and applied:

| Skill | What was read | What it decided here |
|---|---|---|
| taste-skill (Leonxlnx, `design-taste-frontend` 2.5) | `skills/taste-skill/SKILL.md`, README | Real photographs lead (the event cover), flat colour grounds with no gradients or effects for a non-tech subject, equal left and right edges, quiet hover micro-interactions (card lifts 2 px, photo zooms 1.03 inside its frame, buttons step and press), no captions under images, one entrance moment, not scattered animations. The skill targets marketing sites, so its section-per-screen rules were not applied to an app. |
| awesome-design-skills (bergside, `refined` and `premium`) | `skills/refined/SKILL.md`, `skills/premium/SKILL.md` | Structure of this document (context, tokens, components with states, accessibility criteria, content rules, anti-patterns, QA checklist); elegant serif display + neutral sans; "must/should" rule language anchored to tokens. |
| Vercel Web Interface Guidelines | `vercel-labs/web-interface-guidelines` `command.md` | Implementation and audit rules: focus-visible rings, labelled inputs with `autocomplete`/`name`, `…` in loading copy, tabular numbers, `text-wrap: balance`, explicit image sizes, reduced motion, transform/opacity-only animation, no `transition: all`, URL reflects filters, destructive actions confirmed, `Intl.DateTimeFormat`, `overscroll-behavior: contain` in dialogs, `touch-action: manipulation`. |
| playwright CU | not found anywhere | Real-browser checks use this environment's Playwright + Chromium (`tests/frontend/*.js`), with screenshots at 1440 and 390 px. |

## 1. Principles

1. **Photographs identify events.** The Events page is a grid of large
   photographic cards with a fixed 3:2 cover. A missing photo is never an
   empty box: it is a composed, type-specific placeholder (wedding rings,
   balloons, a camera for pre-wedding shoots...).
2. **One accent: light blue.** Sky blue fills the primary action and marks
   the current place (selected nav item, active tab, focus ring, links).
   Everything else is charcoal ink on white cards on warm cream paper.
3. **Status by word first, colour second.** Every status is a chip with a
   word (Scheduled, Starting, Live, Ending, Completed, Missed, Error); green
   is reserved for Live/online, red for errors and destructive actions.
4. **The numbers are honest.** Counts come from the backend only, are set in
   tabular figures and labelled in plain words (unique guests, confirmed
   entries). Raw detections stay small and labelled technical.
5. **Two levels, one sidebar.** The permanent sidebar (Events, Create Event,
   Camera Setup, Settings) never changes. Inside an event, the event's own
   sections are tabs under its header: Overview, Live Cameras, People,
   Activity, Event Settings. There is no global People page and no per-event
   Cameras page.
6. **Nothing invented.** Empty states explain how data arrives; no sample
   events, feeds, numbers or people.

## 2. Colour tokens

Defined once on `:root` in `app.css`; dark values under `[data-theme="dark"]`
and the system-dark media query. Contrast is WCAG 2.x against the surface
the token is used on (computed with the WCAG formula, not estimated).

| Token | Light | Dark | Use | Contrast |
|---|---|---|---|---|
| `--bg` | `#F7F3EC` | `#16181B` | page: warm cream paper | |
| `--surface` | `#FFFFFF` | `#1E2125` | cards, sidebar, dialogs, inputs | |
| `--sunken` | `#F0EBE2` | `#262A2F` | wells, skeletons, segmented controls | |
| `--line` | `#E8E1D5` | `#30353B` | card borders, hairlines | |
| `--line-strong` | `#D6CDBE` | `#414850` | input borders, dividers that matter | |
| `--ink` | `#22252A` | `#ECEEF0` | deep charcoal: headings, numbers, body | 15.4 : 1 on white |
| `--ink-2` | `#51565E` | `#B9BEC5` | secondary text | 7.4 : 1 on white, 6.7 on cream |
| `--ink-3` | `#676C73` | `#959BA3` | captions, meta | 5.3 : 1 on white, 4.8 on cream |
| `--sky` | `#A9CDEC` | `#7FB2DD` | light blue: primary button fill, selected marks | charcoal on sky 9.3 : 1 |
| `--sky-hover` | `#95C0E6` | `#93C0E6` | primary hover | |
| `--sky-soft` | `#EAF3FB` | `#1F2C38` | selected nav row, hover wash, info banners | |
| `--sky-ink` | `#245A85` | `#9CC7EC` | links, active nav text, focus ring, overlines | 7.3 : 1 on white, 6.5 on sky-soft |
| `--ok` / `--ok-soft` | `#2D6A4B` / `#E2F0E7` | `#7CC49B` / `#1A2B22` | Live, online, confirmed | 5.5 : 1 on soft |
| `--warn` / `--warn-soft` | `#7A5300` / `#F7EBCD` | `#E3B65E` / `#2E2716` | Ending, needs review, connecting | 5.8 : 1 on soft |
| `--bad` / `--bad-soft` | `#A23A2D` / `#F8E3DF` | `#EE8F80` / `#36201D` | Error, offline, delete | 5.4 : 1 on soft, 6.6 on white |

Rules: **must not** use gradients as decoration, glass, or pure black/white
text on colour. Placeholder tints (§6, cover placeholders) are pale mixes of
the palette and only appear inside cover frames. Video wells use their own
fixed near-black because they sit on unknown footage.

## 3. Typography

Self-hosted from `static/fonts/` (SIL OFL), so the venue PC needs no internet.

| Role | Face | Size / line-height | Weight |
|---|---|---|---|
| Page title (Events, Camera Setup) | Instrument Serif | 48 / 1.05 (34 on phones) | 400 |
| Event name in the event header | Instrument Serif | 44 / 1.05 (32 on phones) | 400 |
| Event name on a card | Instrument Serif | 30 / 1.1 (26 on phones) | 400 |
| Date group heading | Instrument Serif | 30 / 1.15 | 400 |
| Wizard step title | Instrument Serif | 40 / 1.1 (30 on phones) | 400 |
| Hero number (Overview) | Instrument Serif | 72 / 1.0 (52 on phones) | 400 |
| Section title | Geist | 17 / 1.35 | 600 |
| Body | Geist | 15 / 1.55 | 400 |
| Small, meta | Geist | 13.5 / 1.45 | 450 |
| Overline (date group "TODAY", wizard step label) | Geist | 12 / 1.3, uppercase, +0.08em | 600 |

- Serif only for names, titles and the single most important figure; never
  for controls, tables or body text.
- **No monospace in the interface.** Guest codes, times and file names use
  Geist with `font-variant-numeric: tabular-nums`. (Geist Mono stays only for
  shell commands shown in Settings > Help.)
- Smallest text anywhere: 12 px (overlines, zone badges). Body never below 15 px.
- Headings use `text-wrap: balance`; loading copy ends with the real `…`.

## 4. Spacing, radius, elevation, layout

- 4 px base: `--s1` 4, `--s2` 8, `--s3` 12, `--s4` 16, `--s5` 24, `--s6` 32,
  `--s7` 48, `--s8` 64.
- Page gutter 48 px desktop, 32 px tablet, 16 px phone; content max width
  1320 px; equal left and right edges.
- Radii by hierarchy, not one value for everything: `--r-sm` 8 (chips,
  inputs), `--r` 12 (buttons, small cards, tables), `--r-lg` 20 (event cards,
  panels), `--r-xl` 28 (the Create Event dialog, the drop zone).
- Elevation: cards rest on a 1 px `--line` border plus `--shadow-1`
  (`0 1px 2px rgb(34 37 42 / 4%), 0 6px 18px -10px rgb(34 37 42 / 10%)`).
  Hovered event cards lift 2 px to `--shadow-2`
  (`0 22px 44px -22px rgb(34 37 42 / 30%)`). Dialogs and menus use
  `--shadow-3`.
- **Sidebar:** 272 px, white, fixed. Product identity at the top (mark +
  serif wordmark + "Guest counting"), four items with 20 px line icons and
  15 px labels, the selected item on `--sky-soft` with `--sky-ink` text and a
  3 px sky bar. Camera-processor status and the venue clock sit at the foot.
  Below 960 px it collapses into a top bar with the wordmark and a Menu
  button that opens the same list as a drawer (no hidden routes).

## 5. Pages

**Events.** Serif page title, one-line lede, primary "Create Event". A
toolbar: search by name, event type, status, a date picker and
Newest/Oldest. Then date groups in this order: *Today*, *Upcoming*
(soonest first), *Yesterday*, then one group per calendar date, newest
first. Group heading: an overline (TODAY / UPCOMING / YESTERDAY / weekday)
and the full date in serif ("Wednesday, 2 December 2026"), count at the
right. All dates are in the venue time zone (default Asia/Kolkata), never
the viewer's browser zone. Filters are kept in the URL.

**Event card.** 3:2 cover photo (the uploaded cover, framed by its saved
focal point, or the type placeholder), the status chip on the photo
top-left, a "More" menu top-right (Open, Event settings, Start/End now,
Delete event…). Body: event type in `--sky-ink`, the name in serif 30 px
(two lines max), start and end in plain words, then a hairline and three
figures: unique guests, entries, cameras (online/total while live). The
whole card is one link to the event; the menu is a separate button.

**Create Event (two steps).** A 920 px dialog with radius 28 and a
numbered progress indicator (a real sequence: 01 Event details, 02 Event
photo). Step 1: large serif-weight name input, host, start date + time, end
date + time, event type (+ "Describe the event" when Other). Errors appear
inline under each field and the first one is focused. Step 2: a drop zone
that takes most of the dialog (dashed `--line-strong`, radius 28, sky wash
on drag-over) with the image icon, ADD A PHOTO, the drag-and-drop line, "or",
Choose Photo, and the accepted types. After choosing: a large 3:2 preview
exactly as the card will crop it, draggable to reposition (arrow keys too),
with Replace photo and Remove photo. Footer: Back to Event Details (quiet,
left), Skip for Now (secondary), Create Event (primary). Closing keeps the
draft in memory until the event is created or the host chooses Start over.

**Event workspace.** Header: back link to Events, cover thumbnail (or
placeholder), event type, serif name, schedule line, status chip, Start now /
End now. Tabs: Overview, Live Cameras, People, Activity, Event Settings.

**Camera Setup.** Each permanent camera is one row card: name, zone badge,
status chip, masked link, role, last test, used by N events; actions Test,
Edit, Enabled toggle, Delete, reorder.

## 6. Components and states

Every interactive component defines default, hover, focus-visible, active,
disabled and (where it loads) busy states.

- **Buttons.** Height 40 (34 small), radius 12, 15 px/500 labels that name the
  action ("Create Event", "Delete Event"). Primary: `--sky` fill, `--ink` text,
  hover `--sky-hover`, active translateY(1px). Secondary: white, `--line-strong`
  border, hover `--sunken`. Quiet: text only. Danger: `--bad` text; filled
  `--bad` only inside the confirmation dialog. Busy keeps the label + "…".
  One primary per view.
- **Inputs.** 44 px (52 px for the event name), radius 8, white with
  `--line-strong` border, focus: 2 px `--sky-ink` ring. Labels above, helper
  text in `--ink-3`, errors in `--bad` with `aria-invalid`.
- **Status chips.** 26 px pill with dot + word. Scheduled: sky-soft/sky-ink.
  Starting: sky with a pulsing dot. Live: ok-soft/ok with a pulsing dot.
  Ending: warn. Completed and Not scheduled: sunken/ink-2. Missed and Error:
  bad-soft/bad. On a cover photo the chip sits on a white pill for contrast.
- **Cover placeholders.** One per event type: a pale palette tint, a single
  line illustration (rings, engagement ring, camera, moon and stars, balloons,
  candle, champagne glasses, presentation board, sparkle) in charcoal and
  sky-ink, and the type name in serif italic.
- **Menus.** Native buttons in a white popover with `--shadow-3`, close on
  Escape, outside click and selection; destructive item last, in `--bad`.
- **Dialogs.** Native `<dialog>`, `overscroll-behavior: contain`, Escape
  closes. Event deletion lists exactly what is deleted and requires typing
  the event name.
- **Photos.** Explicit width/height, `object-fit: cover`, lazy below the fold.
- **Loading / empty / error.** Skeleton cards shaped like the content; empty
  states with one sentence and one action; errors say what failed and offer
  Try again.

## 7. Motion

Transform and opacity only, 160–240 ms, `cubic-bezier(.2,.7,.2,1)`: card
lift and cover zoom on hover, dialog entry, wizard step change (a 12 px
slide + fade), live/starting dot pulse. `prefers-reduced-motion: reduce`
turns all of it off. Never `transition: all`.

## 8. Accessibility and content

- Visible `:focus-visible` ring everywhere; skip link; `<nav>`, `<main>`,
  `<button>` for actions, `<a>` for navigation; icon-only buttons have
  `aria-label`; live figures use `aria-live="polite"`.
- Hit targets ≥ 40 px (44 px on touch).
- Copy: plain verbs, sentence case in body, Title Case on buttons and the
  four navigation labels, numerals for counts, errors say how to fix them.
- Dates and times: `Intl.DateTimeFormat` with the venue `timeZone`.

## 9. Anti-patterns (must not)

- Tiny 11 px text lists as the main event display; a monospace face for UI
  data; gradient washes; identical grey-shadowed cards for non-repeating
  content; an ALL-CAPS label above every heading (overlines are only for date
  groups and the wizard progress); `→` appended to buttons; broken-image
  icons or empty grey rectangles for missing covers; fake numbers.

## 10. QA checklist

- [ ] Only token colours; one sky accent per view; green only for live/ok.
- [ ] 1440 px and 390 px: no horizontal scroll, sidebar collapses, cards
      keep their 3:2 covers, dialog fits.
- [ ] Keyboard: every action reachable, focus visible, menus and dialogs
      close on Escape, wizard focus moves to the step title.
- [ ] Reduced motion honoured.
- [ ] RTSP passwords and file-system paths never appear in the page or responses.
- [ ] Destructive actions confirm and say exactly what is deleted and kept.
- [ ] Event pages show only that event's people, photos and activity.
- [ ] Times shown in the venue time zone.
