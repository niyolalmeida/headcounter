---
version: 1
slug: "headcounter-static-app-js"
primary_target: "headcounter/static/app.js"
related_targets: ["headcounter/static/app.css","headcounter/static/index.html"]
---

# Surface: Headcounter dashboard (all app screens)

Scope: the whole operator app (Events, Create Event, Camera Setup, Settings, and the event workspace: Overview, Live Cameras, People, guest profile, review, Activity, Event Settings). Mode: Operate.
Audience: venue manager or caterer's operator at the venue PC in office light, sometimes a phone in the hall. Job: create and schedule events, watch the de-duplicated count, check cameras, review guests.
Constraints: plain JS, no build, self-hosted fonts, no fake data, no RTSP passwords or file paths, backend untouched. Owner-pinned palette (light blue accent, white surfaces, warm cream secondary ground, charcoal text, muted grey, soft green live, restrained red).
Unresolved: owner may pick a different direction on the decision card.

## Direction contract

THESIS: The category standard, played straight (owner chose it on the direction card, 2 Dec 2026): a calm, exact event-operations product at the craft level of Linear and Stripe. It refuses the old editorial cream-and-serif folio and any decorative world.

OWN-WORLD: Warm cream shell (sidebar, toolbars, table heads), near-white canvas, white cards with fine hairlines and soft offset shadows, charcoal text, muted grey support. Light blue fills the primary action and marks the current place; text-safe deep blue for links and focus. Soft green only for live and success, restrained red only for errors and delete. Mona Sans (normal width) for headings and figures, Geist for UI text; tabular numbers everywhere.

STORY: The operator sees today's event first with its live guest count, opens an event to read the count and how it moved, checks cameras, inspects guests, and trusts that unsure matches were held back.

FIRST VIEWPORT: Cream sidebar (248 px) with wordmark, four nav items, processor status. Events page: large "Events" title with Create Event at right; a filter bar; an agenda of date groups (date column at left, photographic event cards at right); a live or today's event takes a wide feature card with its unique-guest figure. Primary action: Create Event, top right.

FORM: canon (standing exit, owner-chosen); seed: none (pinned) "Polished standard SaaS: A conventional clean layout at the craft level of Linear or Stripe, in your colours, with no signature idea of its own."

FINISH: unreviewed and undocumented is unfinished; this build ends with the finish review, the verdict, DESIGN.md, and every shipping raster carrying its provenance
