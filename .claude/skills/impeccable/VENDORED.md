# Vendored copy of Impeccable

- Source: https://github.com/pbakaus/impeccable (path `.claude/skills/impeccable/`)
- Commit: b5394650b94dbf5e6d03baa8765070bff6aa8d86 (skill 4.13.0, engine 0.1.34)
- Licence: Apache 2.0 (`LICENSE`, third-party notices in `NOTICE.md`). Files are unmodified.

## What the launcher downloads

`scripts/impeccable` (and `impeccable.cmd` on Windows) runs a prebuilt engine binary.
If none is installed it downloads `impeccable-<os>-<arch>` once from
`https://github.com/pbakaus/impeccable/releases/download/engine-v0.1.34/` into
`~/.impeccable/bin/0.1.34/`, and refuses to run it unless its SHA-256 matches
`scripts/engine-checksums.txt`. No Node is needed.

The engine can also talk to `api.impeccable.style` (design "roll" suggestions,
choice pings, optional account sign-in and critique sync). Telemetry is switched
off for this repo by `.impeccable/config.json` (`"telemetry": false`). Never sign
in or upload headcounter screenshots: they can show CCTV crops of guests.

## Updating

Copy the upstream `.claude/skills/impeccable/` over this folder, keep `LICENSE`,
`NOTICE.md` and this file, and update the commit above.
