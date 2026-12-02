# Vendored copy of taste-skill

- Source: https://github.com/Leonxlnx/taste-skill (folder `skills/taste-skill/`)
- Commit: 952435f63acece7d2fcb4b4d3c1786c1c43603e0 (tasteskill 2.5.1)
- Licence: MIT (`LICENSE`). Photo and icon credits stay in the asset folders. Files are unmodified.
- Installed as `design-taste-frontend`, the name in its SKILL.md, which its Stop hook looks for.

## What it runs

- Node 22+ scripts in `scripts/`. They drive a local headless Chrome/Edge/Chromium. Nothing is downloaded or installed.
- A Stop hook (declared in SKILL.md, active only while the skill is in use) runs `scripts/gate.mjs`.
  It exits at once unless a taste-skill build (`.taste-skill/build.json`) is in progress.
- `scripts/photos.mjs` searches Wikimedia Commons for licensed stand-in photos, and
  the pages it builds load Google Fonts and jsDelivr. Don't use the photo search for headcounter screens.

## Updating

Copy upstream `skills/taste-skill/` over this folder, keep `LICENSE` and this file, and update the commit above.
