# Product

<!-- impeccable:product-schema 1 -->

> Written by Impeccable `init` from the repository (README, TESTING, CLAUDE.md,
> docs/design-system.md) and the owner's redesign brief of 2 December 2026.
> Facts marked *(inferred)* were not confirmed in an interview; correct them here.

## Platform

web

## Users

- **Venue manager or caterer's operator** at the venue PC (Windows, 1440 px or
  larger monitor, office light) who creates events, sets up the cameras once and
  watches the count during a function.
- **The same person on a phone** in the hall, checking the number and the
  cameras between tasks *(inferred from the 390 px checks and drawer navigation)*.
- **Buyers the owner wants to sell to:** event companies, wedding planners and
  caterers, who judge the product by how professional it looks (owner's brief).

## Product Purpose

Headcounter turns venue CCTV into an exact, de-duplicated guest count for one
event at a time: unique guests (the number that sets catering quantities),
people inside now, entries and exits. Success is a number the caterer trusts
enough to plate food against, reached without config files.

## Positioning

One real person is one guest code for the whole event, recognised by body and
clothing appearance only (no faces, no names); anything uncertain goes to a
review queue and is never counted. Everything runs on the venue's own computer.

## Operating Context

- An event is a wedding or function with a name, host, schedule, type and an
  optional cover photograph. Events start and stop by themselves on schedule.
- A venue has several banquet halls (Banquet Setup). Each banquet's cameras
  are set up once with a role (entry, exit, monitoring) and a counting line,
  then copied into each event held there. Events in different banquets can
  run at the same time, each fully separate.
- During an event: live video with person boxes, a live activity feed, and a
  People page of anonymous guest profiles (G-0001…) with CCTV photo crops by zone.
- After an event: totals, peak arrival, export, privacy deletion.
- Times are venue time (Asia/Kolkata by default).

## Capabilities and Constraints

- Frontend is plain JavaScript with no build step (`headcounter/static`), inlined
  by `api.py`; fonts self-hosted, no internet needed on the venue PC.
- No fake or sample feeds, events, counts or people in the UI.
- Never show RTSP passwords or file-system paths.
- Detection, tracking, re-ID, counting, camera workers and RTSP are out of scope
  for design work.

## Brand Commitments

- Name: Headcounter.
- Owner-pinned palette (brief, 2 Dec 2026): light blue as the brand accent,
  white surfaces, warm cream secondary background, deep charcoal text, muted
  grey supporting text, soft green for live/success, restrained red for errors
  and destructive actions.
- Owner-chosen direction (decision card, 2 Dec 2026): the category standard,
  played straight, at the craft level of Linear and Stripe. No signature motif.
- Owner-pinned qualities: spacious, refined, confident, modern, professional,
  photographic event cards, large headings, readable body text. No emoji icons,
  no monospace throughout, no excessive gradients, glass or pill buttons.

## Evidence on Hand

- Real event cover photographs uploaded by the venue; real CCTV crops of guests
  (private: never upload or publish screenshots that show them).
- No testimonials, customers, pricing or benchmarks exist; none may be invented.

## Product Principles

1. The count is the product: the unique-guest figure is always the loudest
   thing on an event screen, and every number says plainly what it counts.
2. Unsure is not counted, and the interface says so wherever a figure could be
   misread.
3. Each event is recognisable at a glance by its photograph, name and date.
4. Set up once, then hands-off: schedules and cameras run by themselves; the
   screens report rather than demand.
5. Privacy is visible: body appearance only, data stays on this computer.

## Accessibility & Inclusion

WCAG 2.2 AA contrast, keyboard access to every action, visible focus, reduced
motion honoured, 44 px touch targets on phones *(inferred from existing checks)*.
