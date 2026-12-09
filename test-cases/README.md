# Pre-deployment check

Checked on 9 December 2026 against `main`, without live cameras and without a GPU.

**Verdict: Ready with minor notes.**

No blocking failure showed up in the checks that can run on this machine. Two things were not executed here because they need Windows or a graphics stack: the Windows setup program itself, and a real video replay through YOLO. The behaviour those cover is either written into the setup script (reviewed below) or covered by the unit tests that use fake detections.

| Area | Result |
|---|---|
| 1. Unit tests | Pass |
| 2. Setup / graphics options | Pass, from the script (not run on Windows) |
| 3. Login | Pass |
| 4. Core counting, identity, analytics | Pass. A real video replay was not run |
| 5. UI | Pass |
| 6. Configuration and safety | Pass |

## What was run

```bash
HEADCOUNTER_TEST_DATABASE_URL=postgresql://headcounter:headcounter@127.0.0.1:5432/headcounter pytest
```

272 tests collected. **270 passed. 2 skipped. 0 failed.**

The two skips are `test_osnet_loads_torchreid_checkpoints_and_gives_512_values` and `test_wrong_weights_fall_back_to_colour_with_the_reason`. Both need `torch`, which is installed by the venue setup script, not by the dashboard test requirements.

Identity (`tests/test_identity.py`), counting and debounce (`tests/test_counting.py`), re-ID views (`tests/test_reid_views.py`), and peak arrival (`tests/test_analytics.py`) are inside that passing run.

The dashboard was also started with `DEVICE=cpu`. `GET /healthz` returned `{"ok": true}`.

## Blocking issues

None.

## Notes that are not blockers

- The Windows menu is three choices, not four. Intel Arc is choice **2** with AMD (DirectML). There is no separate Intel installer, so it cannot install a second ONNX Runtime beside NVIDIA or CPU.
- The website no longer has pages named Current Event, Cameras, or Analytics. Those jobs are Events, Banquet Setup, an event's Live Cameras tab, and the Peak arrival chart on the event Overview. All of those rendered, and the browser reported no console errors.
- A recorded-video replay (`videos/entrance.mp4` through YOLO) was not run. This machine has no `torch`, no weights file, and no sample video. Tracking, stable guest IDs, entry counting, and debounce are covered by the unit tests listed in [automated.md](automated.md).

The full list of automated tests is [automated.md](automated.md). The checks for setup, login, the UI, and safety, including cases that still need a venue PC, are in [manual.md](manual.md).
