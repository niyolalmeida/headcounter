# Setup, login, UI, and safety cases

Status is from the 9 December 2026 check unless the row says it still needs a venue PC.

## 2. Setup and graphics

Source: `scripts/windows/setup_windows.ps1`. The menu is:

1. NVIDIA (GeForce / RTX)
2. AMD Radeon or Intel Arc (DirectML)
3. No graphics card / CPU only

An empty or invalid answer uses the detected card (NVIDIA if the name matches NVIDIA, choice 2 if the name matches AMD, Radeon, or Intel Arc, otherwise CPU).

| Choice | DEVICE written to `.env` | YOLO_MODEL | PyTorch | ONNX Runtime kept | Other ONNX builds |
|---|---|---|---|---|---|
| 1 NVIDIA | `cuda:0` | `yolo11s.pt` | CUDA 12.4 wheel | `onnxruntime-gpu` | uninstalled |
| 2 AMD or Intel Arc | `directml` | `yolo11n.pt` | CPU wheel | `onnxruntime-directml` | uninstalled |
| 3 CPU | `cpu` | `yolo11n.pt` | CPU wheel | `onnxruntime` | uninstalled |

| Case | Expected | This check |
|---|---|---|
| Choice 1 writes `DEVICE=cuda:0` and `YOLO_MODEL=yolo11s.pt` | Only those two lines change on a second run | Pass. The same replacements the script uses were applied to `.env.example` |
| Choice 2 writes `DEVICE=directml` and `YOLO_MODEL=yolo11n.pt` | Intel Arc uses this same pair, not a fourth option | Pass, from the script |
| Choice 3 writes `DEVICE=cpu` and `YOLO_MODEL=yolo11n.pt` | CPU PyTorch and plain `onnxruntime` | Pass, from the script |
| Choosing NVIDIA when `nvidia-smi` is missing | Setup stops and does not pretend the GPU is ready | Pass, from the script (`exit 1`) |
| Re-running setup | Updates `DEVICE` and `YOLO_MODEL` and leaves the database password line alone | Pass, from the script |
| Only one ONNX Runtime package remains | `Use-OnlyOnnx` uninstalls the other two, then installs the one for this choice | Pass, from the script. Not executed on Windows |
| Face recognition package | `insightface` is uninstalled if an older install left it | Pass, from the script |
| Dashboard starts with `DEVICE=cpu` | Process comes up and `/healthz` is ok | Pass |

## 3. Login and sessions

| Case | Expected | This check |
|---|---|---|
| Wrong password | 401 and the text "Wrong username or password." No session cookie | Pass |
| Right password | 303 to `/`, cookie `hc_session`, HttpOnly, SameSite=Lax, 7 days | Pass (`tests/test_auth.py` and a live request) |
| Open redirect (`https://…` or `//evil`) | Sent to `/` | Pass |
| No session, page | 303 to `/login` | Pass |
| No session, `/api/…` | 401 JSON, not the old browser password popup | Pass. Basic auth is rejected |
| Logout | 204, cookie cleared, the next API call is 401 | Pass. The Settings **Log out** button returned the browser to `/login` |
| Admin and user | Both can open settings, analytics, and banquets | Pass. A `user` account was signed in and those three APIs returned 200 |
| First admin | Created from `.env` only while `users` is empty. A later `.env` password does not replace the hash | Pass (`test_first_admin_is_created_once_and_later_env_password_is_ignored`) |
| Password longer than 72 bytes | Rejected, never stored | Pass |
| Username in the login form is escaped | A quote or tag in the username cannot break the page | Pass |
| Fonts load without a session | `/static/fonts/…` is public. App script and CSS are not | Pass (`tests/test_api.py`) |

## 4. Counting, identity, and analytics

These do not need a camera or a GPU. They passed inside the 270.

| Case | Expected | Where |
|---|---|---|
| One person standing in view | One guest id | `test_one_person_for_30_seconds_is_one_person`, `test_person_standing_in_view_for_30_seconds_is_one_guest` |
| Same person on a second camera, or leaving and coming back | Same id | `test_same_person_on_another_camera_keeps_the_id`, `test_leaving_and_returning_keeps_the_original_id` |
| Two people | Two ids, even if the outfits are similar | `test_two_different_people_together_get_two_ids`, `test_similar_wedding_outfits_keep_separate_ids_or_go_to_review` |
| Unsure match | Review queue, not counted | `test_uncertain_match_is_not_counted_and_goes_to_review` |
| A walk through the line | One entry. Jitter on the line is not an entry | `test_one_walk_through_is_one_crossing_even_when_lingering_at_the_door`, `test_jitter_and_box_jumps_near_the_line_are_not_crossings` |
| Debounce | A second crossing the same way inside the debounce window is not another entry. In, out, in quickly is three crossings | `test_person_book_counts_entries_per_person_with_debounce`, `test_a_quick_reversal_counts_but_the_same_direction_twice_does_not` |
| Two entry cameras, one walk | One entry | `test_two_entry_cameras_seeing_one_walk_confirm_one_entry` |
| Restart | Ids and counts continue | `test_ids_survive_a_restart`, `test_restart_keeps_ids_counts_and_folders` |
| Peak arrival | 15-minute buckets. The busiest window wins. A tie keeps the earlier window. An empty event has no peak | `tests/test_analytics.py`. A live empty event returned `bucket_minutes: 15`, `entries: 0`, `peak: null` |
| Entry-only venue | `has_exit_camera` false and exits 0, not an error | Pass on the empty event created for the UI check |
| Replay `videos/entrance.mp4` | People detected, tracked, and given stable ids | Not run. No video file, no `torch`, no weights on this machine |

Cases that still belong on a venue PC before the first real wedding: one person walks in on a recording and stays one `GUEST_001`; two people in similar clothes stay two guests or land in review; a person who steps back out and in again is counted the way the debounce rule says; the Overview peak text names the busiest 15 minutes after real entries exist.

## 5. UI

Signed in as `admin` in headless Chrome. No console errors were reported.

| Page | Expected | This check |
|---|---|---|
| Login | Username, password, Log in | Pass |
| Events | The event list renders | Pass |
| Banquet Setup | The banquet list renders | Pass |
| Event Overview | Unique guests, entries, exits, and **Peak arrival** | Pass. With no entries the chart says "Not enough data yet." |
| Live Cameras | The live tab renders | Pass |
| People | The people tab renders | Pass |
| Activity | The activity tab renders | Pass |
| Settings | Appearance control. Dark turns the page dark | Pass |
| Settings Log out | Back to `/login`. Opening `#/settings` after that stays on the login page | Pass |

There is no separate Analytics page and no page titled Current Event. Peak arrival is on the event Overview. Cameras are Banquet Setup plus Live Cameras.

Still for a venue PC, with a processor and real cameras: `tests/frontend/journey_check.js`, `tests/frontend/cameras_check.js`, and `tests/frontend/events_check.js`.

## 6. Configuration and safety

| Case | Expected | This check |
|---|---|---|
| Settings API | Device, model, thresholds, and the dashboard user name. No password | Pass. Keys included `device` (`cpu`) and `dashboard_user`. The body did not contain the password |
| Camera link | The API returns `rtsp://admin:****@…` | Pass. A camera was added with a password in the link. The password was not in the response or the page HTML |
| `.env` file | Not served to the browser | Pass. The page did not contain `DASHBOARD_PASSWORD` |
| Photo path traversal | 404 | Pass (`test_photo_path_traversal_blocked`) |
| Editing a camera while the form still shows the mask | The saved password is kept | Pass (`test_b10_edit_keeps_the_saved_password_when_the_mask_is_sent_back`) |
| Login password in the database | bcrypt hash, not the password | Pass (`test_password_hash_round_trip`) |
