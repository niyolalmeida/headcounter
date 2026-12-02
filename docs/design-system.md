# Headcounter design system (v3: "Polished standard")

Headcounter is used by a venue manager or caterer at the venue PC (1440 px or
wider, office light) and on a phone in the hall. It must also convince the
event companies, wedding planners and caterers who buy it, and they judge it
by how professional it looks.

**Direction (owner's choice, 2 Dec 2026):** the category standard played
straight, at the craft level of Linear and Stripe. It has no signature motif.
Quality shows in the type, spacing, states and motion, not in decoration.

Tokens live at the top of `headcounter/static/app.css`. This document is the
rulebook. The product context is in `PRODUCT.md` and the Impeccable record is
in `DESIGN.md` plus `.impeccable/design.json`.

## 0. Skills used and how

All three skills from the brief were installed in this repository or session
and were read before any design work.

| Skill | Files read | What it decided |
|---|---|---|
| **Impeccable** (`.claude/skills/impeccable`) | `SKILL.md`, `reference/init.md`, `new-work.md`, `new-work-world.md`, `craft-floor.md`, `operate.md`, `degraded/*` | Wrote `PRODUCT.md` (init) and the surface brief (`.impeccable/surfaces/`). Set the mode to **Operate**: scanability over expression, colour kept restrained, motion of 150 to 250 ms, no page-load choreography. Applied the craft-floor bans: no eyebrow or kicker text above headings, no coloured side bar on rounded boxes, no unicode glyph icons, no hero-metric template, no gradient text, no hard offset shadows. Telemetry is off (`.impeccable/config.json`), so the concept-seed roll ran in its degraded form and the direction came from a decision card. The finish review and documenter ran in their degraded in-thread forms, because no sub-agent of those types exists here. |
| **Taste Skill** (`design-taste-frontend` 2.5.1) | `SKILL.md`, `type.json`, copy and interaction rules | Supplied the token discipline (one system, one accent), the type pairing from its library (Mona Sans display with Geist UI), plain copy, the quiet hover set (card lifts 2 px, cover photo zooms to 1.03 inside its frame, buttons press to .97), no captions under images and no violet. Its marketing-page plan (one section per screen, hero, stand-in photos) does not fit an app and was not used. Its browser gate only runs when `.taste-skill/build.json` exists, and it was not armed. |
| **Emil Kowalski** (`emil-design-eng`, `animate`) | `SKILL.md` for both | Supplied the motion curves (`--ease`, `--ease-in-out`, `--ease-drawer`) and the motion rules: press feedback with `scale(.97)`, popovers scale from their trigger (top right) starting at .96 (never from 0), modals stay centred, exits faster than entries, hover effects only on `(hover:hover) and (pointer:fine)`, transitions list exact properties (never `all`), reduced motion keeps fades and drops movement. |

## 1. Principles

1. **The count is the product.** On an event screen the unique-guest figure
   is the largest thing on the page (120 px). Every number states what it
   counts in plain words.
2. **Unsure is not counted, and the screen says so** wherever a figure could
   be misread ("Unsure matches, not counted"). Before an event has run, its
   card shows "Not started" or a dash, never a 0 that reads as a result.
3. **Each event is recognisable at a glance** by its photograph, name and date.
4. **One accent.** Light blue marks the primary action and the current place
   (selected nav item, active tab, focus ring, guest-code links). Green means
   live or success only. Red means error or destructive only.
5. **Status in words first, colour second.** Every status chip carries a word.
6. **Privacy is visible.** Body appearance only, no faces or names. Data stays
   on this computer. File-system paths and RTSP passwords are never shown.

## 2. Colour tokens

| Token | Light | Use |
|---|---|---|
| `--cream` | `#F3EEE4` | App shell: sidebar, phone top bar |
| `--cream-2` | `#EAE3D6` | Hover on cream |
| `--bg` | `#FBFAF7` | Page canvas |
| `--surface` | `#FFFFFF` | Cards, dialogs, inputs, selected nav item |
| `--sunken` | `#F4F0E8` | Table headers, toolbars, segmented-control track, chips |
| `--line` / `--line-strong` | `#E8E2D7` / `#D5CCBD` | Card borders, dividers / control borders |
| `--ink` | `#1F2328` | Headings, body, figures |
| `--ink-2` | `#4D535B` | Secondary text |
| `--ink-3` | `#686D75` | Labels, hints, metadata (4.7:1 on cream, 5.1:1 on canvas) |
| `--sky` | `#A3CBEC` | Primary button fill, brand mark, selection (text on it is `#1F2328`, about 10:1) |
| `--sky-hover` | `#8FBFE7` | Primary button hover |
| `--sky-soft` / `--sky-line` | `#E9F2FB` / `#C9DFF2` | Info notices, feature-card count wash |
| `--sky-ink` | `#1F5785` | Blue text: links, active tab underline, focus ring, current-nav icon |
| `--ok` / `--ok-dot` / `--ok-soft` | `#2B6B4A` / `#3A9D68` / `#E3F1E8` | Live, online, success |
| `--warn` / `--warn-soft` | `#7A5300` / `#F6ECD3` | Not tested, needs attention |
| `--bad` / `--bad-soft` | `#A3392C` / `#F9E5E1` | Errors, destructive actions |
| `--video` | `#111315` | Behind camera video |

Dark theme (Settings, then Appearance: Light, Dark or Match computer)
redefines every token under `[data-theme=dark]` and under the system media
query. Components never hard-code colours, with one exception: the text on
the light-blue fill stays charcoal in both themes.

**Rules:** colour is never decoration. There are no coloured card
backgrounds per category, no gradients, no glass and no glow.

## 3. Typography

| Role | Face | Size / weight / tracking |
|---|---|---|
| Overview guest count | Mona Sans | 120 px / 620 / -0.04em |
| Page title (`.page-head h1`) | Mona Sans | 48 px / 640 / -0.025em (38 px at ≤1180, 34 px at ≤560) |
| Event title | Mona Sans | 44 px / 640 / -0.03em |
| Agenda day number | Mona Sans | 56 px / 640 |
| Dialog and empty-state title | Mona Sans | 26 to 28 px / 640 |
| Card name (`.ev-name`) | Mona Sans | 22 px / 630, clamped to 2 lines |
| Section heading | Mona Sans | 17 to 22 px / 620 |
| Body | Geist | 15 px / 400 / 1.55 |
| Lede | Geist | 16.5 px / 1.5, max 60ch |
| Labels, hints | Geist | 13 to 14 px, `--ink-3` |
| Code (help text only) | Geist Mono | 13 px |

- Mona Sans (OFL, GitHub) is self-hosted as one variable file
  (`static/fonts/mona-sans.woff2`, weight 200 to 900, width 75 to 125). It is
  used at normal width (`--wide: 100%`). Geist (OFL, Vercel) is used for all UI
  text. Both work without internet.
- Mona Sans figures use proportional lining figures, because its tabular zero is slashed and reads as monospace. Figures in Geist (tables, times, metadata) use `tabular-nums` so columns line up. Headings use `text-wrap: balance`.
- Monospace is not used for data. Guest codes (G-0001) and camera links are
  set in the sans faces.
- The minimum text size is 12.5 px, used only for chips and tile labels.

## 4. Spacing, layout and widths

- **Spacing scale (4 px base):** `--s1` 4, `--s2` 8, `--s3` 12, `--s4` 16,
  `--s5` 24, `--s6` 32, `--s7` 48, `--s8` 64, `--s9` 96.
- **Sidebar:** 248 px (`--side`), cream, sticky, full height. Above 960 px it
  is always visible. At 960 px or narrower it becomes a drawer behind a top
  bar with a Menu button (`#menu-open`).
- **Main column:** padding 48 px top, 56 px sides (`--gutter`), 96 px bottom.
  The content maximum is 1280 px (`--max`), centred. Side padding steps down
  to 40, 24 and 16 px at the breakpoints.
- **Events page:** an agenda. Each day group has a sticky 148 px date rail
  next to a card grid. The rail shows the day number first, then the group's
  name ("Today" in `--sky-ink`, "Yesterday", or a weekday), the long date and
  the event count. The Upcoming group has no number. The first event today
  becomes the feature card, spanning two columns.
- **Settings pages:** a 260 px label column with a title and a one-line
  explanation, next to the control column. Rows are separated by full-width
  top borders.
- **Breakpoints:** 1320, 1180, 960 (drawer), 860, 560 px.

## 5. Radii and depth

| Token | Value | Use |
|---|---|---|
| `--r-xs` | 6 px | Chips, zone badges, guest-code badges |
| `--r-sm` | 8 px | Inputs, selects |
| `--r` | 10 px | Buttons, nav items, segmented control |
| `--r-lg` | 16 px | Cards, tables, guest photos, video tiles |
| `--r-xl` | 22 px | Dialogs, wizard |

Shadows are a soft offset plus a blur, never a halo:
- `--shadow-1`: selected nav item, active segment, resting cards.
- `--shadow-2`: card hover.
- `--shadow-3`: dialogs, menus and toasts.

## 6. Components

### Sidebar
- The brand mark (36 px light-blue rounded square with a charcoal two-person
  glyph) sits beside the name and "Guest counting".
- Navigation: Events, Create Event (with a small light-blue plus tile),
  Banquet Setup and Settings. Items are 44 px tall.
- **Selected item:** white surface, border and `--shadow-1`, with the icon in
  `--sky-ink`. There is no coloured side bar.
- The footer shows the processor status (dot plus words) and the venue clock.

### Buttons
| Variant | Look | Use |
|---|---|---|
| `.btn.primary` | Light-blue fill, charcoal text | One per view: Create Event, Save, Start Event Now |
| `.btn` | White, `--line-strong` border | Secondary actions |
| `.btn.quiet` | No border; sunken on hover | Tertiary actions, inline Reset |
| `.btn.danger` | Red fill, white text | The confirm button of a destructive dialog only |
| `.btn.danger-quiet` | White with red text | A destructive entry point (Delete, Remove Photo) |

- Heights: 40 px by default, 34 px (`.small`), 46 px (`.large`). Phones get
  44 px touch targets.
- Press: `scale(.97)` over 160 ms. Disabled buttons sit at 50 % opacity with
  no press.
- Buttons are rounded rectangles (10 px), never pills.

### Form fields
- Inputs and selects: 44 px tall, 8 px radius, `--line-strong` border, white.
- Hover darkens the border. Focus gives a `--sky-ink` border plus a 3 px
  light-blue ring.
- Invalid fields get a red border, with the message below in
  `.field .err` (13.5 px red).
- The label sits above the field (14 px / 560), with a hint below
  (`.hint`, 13.5 px `--ink-3`).
- Checkboxes and radios use `accent-color: --sky-ink`.
- The role picker uses radio cards: a bordered card with the selected one on
  `--sky-soft`.
- Search fields carry an icon, and their placeholder shows an example
  ("e.g. G-0012…").

### Cards
- `.card`: white, 1 px `--line` border, 16 px radius.
- **Event card:** a 3:2 cover photo (or a composed type placeholder, never an
  empty box) with the status chip and the "more" menu, then the body:
  - the name;
  - type · date and time;
  - a note when one applies (Starts automatically…, Didn't run…).
- Below the body is a three-up stats row: Unique guests (in `--sky-ink`),
  Entries, Cameras.
- **Feature card:** the cover on the left (minimum 340 px tall) with the body
  and stats on the right. The guest figure sits at 56 px on a light-blue wash.
- Hover (fine pointers only): the card lifts 2 px with `--shadow-2` and the
  cover zooms to 1.03 inside its frame.

### Guest card and guest-code badge
- **Guest card:** a 3:4.9 CCTV crop (16 px radius) with the guest code as a
  white badge at bottom-left. Below it: "Entered **time**", then "Last seen ·
  N photos", then the zone badges.
- `.gcode` is the guest-code badge (G-0001): white, `--line-strong` border,
  6 px radius, Mona Sans.
- `a.gcode` links to the profile and is set in `--sky-ink`. `.gcode.sm` is
  used in tables and feeds.

### Chips and badges
- `.chip`: 26 px tall, 6 px radius, a dot plus a word. Variants: `ok`, `warn`,
  `bad`, `sky`, and `pulse` for Live.
- `.zone`: a small neutral badge for a camera zone (Entry, Hall, Buffet).
- `.optional`: a neutral badge after optional headings.

### Tables (`table.data`)
- They sit inside `.card.table-wrap`, which scrolls sideways on narrow screens.
- The header is a sunken row of 13 px `--ink-3` labels. Rows are 12 px × 16 px
  with top dividers and a faint hover.
- Number columns use `.n`: right-aligned, tabular figures.
- Long camera links wrap (`overflow-wrap: anywhere`) instead of widening the
  table.

### Overview
- **Hero panel:** "Guest count" (or "Guest count, live") with the Unique
  guests / Total entries switch, the 120 px figure and its definition, and an
  arrivals trend (a light-blue area with a `--sky-ink` line).
- A side column (`.flow`) shows Inside now, Entries and Exits.
- Below come the ledger strip (4-up), two chart panels and the activity feed.
  New feed items rise in over 220 ms.

### Tabs
- Event tabs: Overview, Live Cameras, People, Activity, Event Settings.
- The active tab is in ink at weight 600, with a 2 px `--sky-ink` underline
  that scales in on X.
- The tab row scrolls sideways on phones.

### Modals (`dialog`)
- White, 22 px radius, `--shadow-3`. Default width 540 px, `.wide` 1100 px,
  the wizard 960 px.
- Content padding is 32 px. The title is Mona Sans 26 px.
- Actions sit right-aligned in `.dialog-actions` above a top border: Cancel
  first, then the primary or danger button.
- The backdrop is charcoal at 40 %.
- Entry: scale .97 to 1 with a fade over 220 ms `--ease`, from the centre.
  Escape closes.
- Destructive dialogs list exactly what will be deleted. Event deletion needs
  the typed event name.
- **Create Event wizard:** two steps ("Create a new event", then "Add an event
  photo" marked *Optional*). It has a sunken header with numbered steps.
  Nothing is saved before Create Event.

### Menus
- The menu is a white popover with `--shadow-3`. It scales from .96 at its
  top-right origin over 160 ms.
- Items have icons. The destructive item is red and separated by a divider.

### Empty, loading and error states
- **Empty:** a centred card with a Mona Sans title, one plain sentence on what
  will appear and when, and an action where one exists. Examples: "No
  confirmed guests yet", "Nothing to review".
- **Loading:** skeleton blocks in `--sunken` pulse gently (1.4 s). Loading
  copy ends with "…".
- **Error:** `.error-box` with a sentence saying what failed. Toasts report
  the result of an action.
- **Video not available:** the tile shows a sentence on the dark video ground
  ("Start the event to connect this camera.") and hides the empty image.

### Toast
- A charcoal box at the bottom centre with `--shadow-3`. It rises in
  over 220 ms.

## 7. Motion

| What | Duration | Curve |
|---|---|---|
| Button and nav press (`scale .97` / `.98`) | 160 ms | `--ease` `(.23,1,.32,1)` |
| Hover colour and border changes | 160 ms | `ease` |
| Card lift and cover zoom | 220 ms / 400 ms | `--ease` |
| Menu open (scale .96 to 1, origin top right) | 160 ms | `--ease` |
| Dialog open (scale .97 to 1 plus backdrop fade) | 220 ms | `--ease` |
| Phone drawer | 320 ms | `--ease-drawer` `(.32,.72,0,1)` |
| Active tab underline | 220 ms | `--ease` |
| New feed item, toast | 220 ms | `--ease` |

- Only `transform`, `opacity` and colours are animated.
- There is no page-load choreography, and keyboard actions have no animation.
- Hover effects run only on `(hover: hover) and (pointer: fine)`.
- `prefers-reduced-motion`: movement is removed (near-zero durations), while
  fades are kept for dialogs and toasts.

## 8. Responsive rules

- **≤1320 px:** the Events grid drops to two columns and the hero side column
  narrows.
- **≤1180 px:** titles step down, and the settings label column narrows to
  200 px.
- **≤960 px:** the sidebar becomes a drawer, the top bar appears (brand plus
  Menu), and the event header stacks with the cover photo first.
- **≤860 px:** the agenda date rail goes above its cards, the hero stacks, and
  the charts become one column.
- **≤560 px:** page actions go full width, the Events toolbar becomes a 2-up
  grid, key/value lists stack (label above value), and settings rows stack.
  Touch targets are 44 px.
- There is no horizontal page scroll at 390 px. Only tables and the tab row
  scroll sideways, inside their own containers.

## 9. Content rules

- Use plain, specific words: "Unique guests", "Inside now", "Unsure matches,
  not counted", "Starts automatically today at 19:00".
- Use venue time everywhere (Asia/Kolkata by default) and show the zone where
  it matters.
- Never invent sample events, people, counts, testimonials or prices. Empty
  means empty.
- Never show RTSP passwords (`mask_source`) or file-system paths.

## 10. Anti-patterns (do not ship)

- No eyebrow or kicker text above headings. No coloured side bar on a rounded
  card. No gradient text.
- No glassmorphism, no glow, no hard offset shadows, no decorative gradients.
- No pill-shaped buttons, emoji icons or unicode-glyph icons. Icons are inline
  SVG strokes at 1.6 px.
- No monospace for data. No text under 12.5 px.
- No random colour per card or category. Colour means state.
- No `transition: all`, no `scale(0)` entrances, no ease-in on UI.
- No metric-tile "hero" template on the Events page. The photograph leads.

## 11. QA checklist

- [ ] `pytest` passes.
- [ ] `HC_PASSWORD=.. node tests/frontend/events_check.js` passes, and
      `cameras_check.js` passes when a camera is available.
- [ ] Every screen is checked at 1440 and 390 px: Events, wizard, Overview,
      Live Cameras, People, profile, review, Activity, Event Settings, Camera
      Setup, Settings.
- [ ] Light and dark themes are both checked.
- [ ] Keyboard check: every action is reachable, focus rings are visible, and
      Escape closes dialogs and menus.
- [ ] Reduced motion is honoured.
- [ ] No RTSP password, file path or sample data is visible.
- [ ] `.claude/skills/impeccable/scripts/impeccable detect --json` is run on
      the changed files.
- [ ] Screenshots that show real CCTV crops are never uploaded or published.
