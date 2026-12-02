---
name: Headcounter
description: Exact, de-duplicated guest counts from venue CCTV, one event at a time.
colors:
  sky: "#A3CBEC"
  sky-hover: "#8FBFE7"
  sky-soft: "#E9F2FB"
  sky-line: "#C9DFF2"
  sky-ink: "#1F5785"
  cream: "#F3EEE4"
  cream-2: "#EAE3D6"
  canvas: "#FBFAF7"
  surface: "#FFFFFF"
  sunken: "#F4F0E8"
  line: "#E8E2D7"
  line-strong: "#D5CCBD"
  ink: "#1F2328"
  ink-2: "#4D535B"
  ink-3: "#686D75"
  ok: "#2B6B4A"
  ok-dot: "#3A9D68"
  ok-soft: "#E3F1E8"
  warn: "#7A5300"
  warn-soft: "#F6ECD3"
  bad: "#A3392C"
  bad-soft: "#F9E5E1"
  video: "#111315"
typography:
  display:
    fontFamily: "Mona Sans, Geist, ui-sans-serif, system-ui, sans-serif"
    fontSize: "120px"
    fontWeight: 620
    lineHeight: 0.92
    letterSpacing: "-0.04em"
  headline:
    fontFamily: "Mona Sans, Geist, ui-sans-serif, system-ui, sans-serif"
    fontSize: "48px"
    fontWeight: 640
    lineHeight: 1.02
    letterSpacing: "-0.025em"
  title:
    fontFamily: "Mona Sans, Geist, ui-sans-serif, system-ui, sans-serif"
    fontSize: "22px"
    fontWeight: 630
    lineHeight: 1.18
    letterSpacing: "-0.02em"
  body:
    fontFamily: "Geist, ui-sans-serif, system-ui, -apple-system, Segoe UI, sans-serif"
    fontSize: "15px"
    fontWeight: 400
    lineHeight: 1.55
  label:
    fontFamily: "Geist, ui-sans-serif, system-ui, -apple-system, Segoe UI, sans-serif"
    fontSize: "13px"
    fontWeight: 600
    lineHeight: 1.3
rounded:
  xs: "6px"
  sm: "8px"
  md: "10px"
  lg: "16px"
  xl: "22px"
spacing:
  s1: "4px"
  s2: "8px"
  s3: "12px"
  s4: "16px"
  s5: "24px"
  s6: "32px"
  s7: "48px"
  s8: "64px"
  s9: "96px"
components:
  button-primary:
    backgroundColor: "{colors.sky}"
    textColor: "{colors.ink}"
    rounded: "{rounded.md}"
    padding: "0 16px"
    height: "40px"
  button-primary-hover:
    backgroundColor: "{colors.sky-hover}"
  button-secondary:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.ink}"
    rounded: "{rounded.md}"
    padding: "0 16px"
    height: "40px"
  button-secondary-hover:
    backgroundColor: "{colors.sunken}"
  button-danger:
    backgroundColor: "{colors.bad}"
    textColor: "{colors.surface}"
    rounded: "{rounded.md}"
    height: "40px"
  input:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.ink}"
    rounded: "{rounded.sm}"
    padding: "0 14px"
    height: "44px"
  card:
    backgroundColor: "{colors.surface}"
    rounded: "{rounded.lg}"
  chip:
    backgroundColor: "{colors.sunken}"
    textColor: "{colors.ink-2}"
    rounded: "{rounded.xs}"
    height: "26px"
  chip-live:
    backgroundColor: "{colors.ok-soft}"
    textColor: "{colors.ok}"
  guest-code:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.ink}"
    rounded: "{rounded.xs}"
    height: "26px"
  nav-item-current:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.ink}"
    rounded: "{rounded.md}"
    height: "44px"
---

# Design System: Headcounter

## Overview

**Creative North Star: "The Polished Standard"**

Headcounter is the category standard played straight, at the craft level of
Linear and Stripe (owner's choice, 2 Dec 2026). It has no signature motif. The
product earns trust through exact numbers, calm surfaces and precise details:
type that is set properly, states that answer, and motion that confirms
without performing. It is an Operate surface, used at a venue PC in office
light and on a phone in the hall, so scanability beats expression everywhere.

The shell is warm cream, the work sits on white cards over a near-white
canvas, and the text is deep charcoal. Light blue is the one accent: the
primary action and the current place. Event cover photographs are the only
imagery and the main way to recognise an event. On an event screen the
unique-guest figure is always the loudest thing.

**Key Characteristics:**
- Cream sidebar, white cards, charcoal text, one light-blue accent.
- Mona Sans for headings and figures, Geist for interface text.
- Photographic event cards on an agenda grouped by venue day.
- Status in words first, colour second. Green is live, red is error.
- Soft offset shadows, 16 px card radius, rounded-rectangle buttons (no pills).
- Motion of 150 to 250 ms on strong ease-out curves. No page-load choreography.

## Colors

A warm, quiet neutral field with a single soft blue that marks where you are
and what to press.

### Primary
- **Venue Sky** (#A3CBEC): fill of the primary button, the brand mark, the
  Create Event plus tile and text selection. Text on it is always charcoal
  #1F2328 (about 10:1).
- **Deep Sky Ink** (#1F5785): blue text, meaning links, the active tab
  underline, the current nav icon, the focus ring, guest-code links and the
  first figure on event cards.
- **Sky Wash** (#E9F2FB) with **Sky Line** (#C9DFF2): info notices and the
  feature card's count panel.

### Neutral
- **Venue Cream** (#F3EEE4): app shell (sidebar, phone top bar). Hover on
  cream is #EAE3D6.
- **Canvas** (#FBFAF7): page background.
- **Card White** (#FFFFFF): cards, dialogs, inputs, the selected nav item.
- **Sunken Linen** (#F4F0E8): table headers, toolbars, segmented-control
  track, neutral chips.
- **Hairline** (#E8E2D7) and **Control Line** (#D5CCBD): card borders and
  dividers, and control borders.
- **Charcoal** (#1F2328), **Slate** (#4D535B), **Muted Grey** (#686D75):
  primary, secondary and supporting text. Muted grey holds 4.7:1 on cream.

### States
- **Live Green** (#2B6B4A text, #3A9D68 dot, #E3F1E8 wash): live, online,
  success only.
- **Amber** (#7A5300 on #F6ECD3): not tested, needs attention.
- **Restrained Red** (#A3392C on #F9E5E1): errors and destructive actions only.

### Named Rules
**The One Accent Rule.** Light blue marks only the primary action and the
current place. Nothing is coloured for decoration, and categories never get
their own card colours.

**The Word-First Rule.** Every status is a chip with a word. Colour reinforces
the word and never replaces it.

## Typography

**Display Font:** Mona Sans (variable, self-hosted, with Geist as the fallback)
**Body Font:** Geist (with system-ui)
**Code Font:** Geist Mono, for help-text commands only

**Character:** a confident grotesque for headings and figures, paired with a
neutral, highly legible UI sans. Both work offline on the venue PC.

### Hierarchy
- **Display** (620, 120 px, 0.92): the Overview guest count only.
- **Headline** (640, 48 px page titles / 44 px event title, about 1.02): one
  per page.
- **Title** (620 to 640, 17 to 28 px): card names (22 px, two-line clamp),
  dialog and empty-state titles (26 to 28 px), section heads, the date-rail
  label (19 px).
- **Body** (400, 15 px, 1.55): all interface text. Ledes are 16.5 px with a
  60ch maximum.
- **Label** (560 to 600, 13 to 14 px): field labels, table headers, stat
  labels. Labels are never uppercase-tracked.

### Named Rules
**The Plain Zero Rule.** Mona Sans figures use proportional lining figures,
because its tabular zero is slashed and reads as monospace. Tabular figures
belong to Geist (tables, times, metadata).

**The No Kicker Rule.** No label sits above a heading. Status, type and dates
sit beneath the title.

## Layout

The sidebar is fixed at 248 px. The main column has 48 px top padding and
56 px side gutters, with content capped at 1280 px and centred. Spacing runs
on a 4 px base (4, 8, 12, 16, 24, 32, 48, 64, 96).

- **Events:** an agenda. Each day group has a 148 px sticky date rail (day
  number, then Today / Yesterday / weekday, the long date and the count) beside
  a two-column card grid. The first event today is the feature card spanning
  both columns.
- **Event workspace:** a 210 px cover thumbnail beside a 44 px title, the
  status chip, type and meta, with the primary action on the right. Tabs sit
  below.
- **Overview:** a hero panel with the count and trend beside a 340 px flow
  column, then a four-up ledger, two chart panels and the feed.
- **Settings:** a 260 px label column beside the controls, with full-width
  dividers between rows.

Breakpoints are 1320, 1180, 960 (the sidebar becomes a drawer), 860 and 560 px.
At 390 px nothing scrolls sideways except tables and tabs inside their own
containers. Touch targets are 44 px.

## Elevation & Depth

A hybrid: tonal layering does most of the work (cream shell, canvas, white
card, sunken linen), and soft offset shadows add lift only where something
sits above the page or responds to the pointer.

### Shadow Vocabulary
- **Rest** (`0 1px 2px rgb(31 35 40 / 5%), 0 4px 14px -8px rgb(31 35 40 / 12%)`): selected nav item, active segment.
- **Lift** (`0 2px 4px rgb(31 35 40 / 4%), 0 18px 36px -18px rgb(31 35 40 / 28%)`): event card hover.
- **Overlay** (`0 24px 56px -20px rgb(31 35 40 / 34%), 0 4px 12px rgb(31 35 40 / 8%)`): dialogs, menus, toasts, drawer.

### Named Rules
**The Soft Offset Rule.** Shadows are an offset plus a blur and never a halo,
glow or hard zero-blur block.

## Shapes

Radius is assigned by role:
- 6 px: chips, zone badges, guest codes.
- 8 px: inputs.
- 10 px: buttons and nav items.
- 16 px: cards, tables, guest photos, video tiles.
- 22 px: dialogs.

Borders are 1 px hairlines. Cover photos are 3:2 and guest crops are 3:4.9,
both clipped to the card radius. Icons are inline SVG strokes at 1.6 px.

## Components

### Buttons
- **Shape:** rounded rectangle (10 px). 40 px tall, 34 px small, 46 px large.
- **Primary:** Venue Sky fill, charcoal text at 620, a faint inner highlight.
  One per view.
- **Secondary:** white with Control Line border. Hover is Sunken Linen.
- **Quiet:** borderless. Hover is Sunken Linen.
- **Danger:** red fill, used only on the confirm button of a destructive
  dialog. The entry point is a white button with red text.
- **Press:** `scale(.97)` over 160 ms. Hover only applies on fine pointers.

### Chips
- **Style:** 26 px, 6 px radius, a 7 px dot and a word. Neutral, live
  (green, pulsing dot), warn, bad and sky variants.

### Cards / Containers
- **Corner Style:** 16 px.
- **Background:** white with a Hairline border.
- **Event card:** cover photo or a type placeholder, then the name, "type ·
  date", notes, and a three-up stats row (Unique guests in Deep Sky Ink).
  Before an event has run, the stats show "Not started" or a dash, never 0.
  Hover lifts 2 px and zooms the cover to 1.03.

### Inputs / Fields
- **Style:** 44 px, 8 px radius, Control Line border, white. The label sits
  above and the hint below.
- **Focus:** Deep Sky Ink border plus a 3 px light-blue ring.
- **Error / Disabled:** red border with the message below / sunken fill with
  muted text.

### Navigation
- **Sidebar:** 44 px items in Geist 15 px. The current item is a white
  surface with border and Rest shadow and a Deep Sky Ink icon. Hover on fine
  pointers is Cream-2. At 960 px or narrower it becomes a drawer
  (`cubic-bezier(.32,.72,0,1)`, 260 ms) behind a top bar with a Menu button.
- **Event tabs:** ink at 600 when active, with a 2 px Deep Sky Ink underline
  that scales in on X.

### Guest code
A white badge (G-0001) in Mona Sans with a Control Line border and 6 px
radius. It overlays the bottom-left of a guest's CCTV crop and appears inline
in feeds and tables. As a link it is set in Deep Sky Ink and fills Sky Wash on
hover.

### Dialogs
White, 22 px radius, Overlay shadow, 32 px padding. Actions sit right-aligned
under a top border. Entry is scale .97 to 1 with a fade over 220 ms, from the
centre. Destructive dialogs list exactly what is removed. Deleting an event
needs the typed name.

## Do's and Don'ts

### Do:
- **Do** make the unique-guest figure the largest element on an event screen,
  and label every number in plain words.
- **Do** use Venue Sky only for the primary action and Deep Sky Ink only for
  the current place, links and focus.
- **Do** animate only transform, opacity and colour, at 150 to 250 ms, on
  `cubic-bezier(.23,1,.32,1)`, and keep fades for dialogs and toasts under
  reduced motion.
- **Do** show an empty state that says what will appear and when.

### Don't:
- **Don't** place kicker or eyebrow labels above headings, or coloured side
  bars on rounded boxes.
- **Don't** use gradients, glass, glow, hard offset shadows or pill buttons.
- **Don't** use emoji or unicode glyphs as icons, or monospace for data.
- **Don't** show sample events, people or counts, RTSP passwords or
  file-system paths.
