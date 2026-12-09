# Automated test cases

272 tests collected from `tests/`. On 9 December 2026, with PostgreSQL, 270 passed and 2 were skipped (`torch` is not installed: the two OSNet weight tests in `tests/test_reid_crosscam.py`). None failed.

## tests/test_acceptance.py

- `test_a01_create_event_gives_permanent_id_db_row_and_folder`
- `test_a02_name_and_host_are_validated`
- `test_a03_double_click_or_retry_never_makes_two_events`
- `test_a04_simultaneous_create_requests_make_one_event`
- `test_a05_events_survive_a_restart_and_can_be_reopened`
- `test_a06_events_with_their_own_cameras_run_at_the_same_time`
- `test_a06b_two_live_events_can_never_share_a_camera`
- `test_b07_add_camera_from_the_website_password_never_returned`
- `test_b08_bad_camera_links_are_rejected_with_clear_errors`
- `test_b09_role_must_be_entry_exit_or_monitoring_and_lines_are_checked`
- `test_b10_edit_keeps_the_saved_password_when_the_mask_is_sent_back`
- `test_b11_delete_camera`
- `test_b12_enable_and_disable`
- `test_b13_cameras_are_kept_in_the_database_after_restart`
- `test_b14_camera_names_are_unique_per_event_and_events_are_separate`
- `test_b15_every_camera_change_tells_the_processor`
- `test_b16_never_connected_until_the_stream_is_verified`
- `test_c17_entry_camera_counts_in_and_ignores_out`
- `test_c18_exit_camera_counts_out_and_ignores_in`
- `test_c19_monitoring_camera_never_counts_entries_or_exits`
- `test_c19b_someone_only_seen_on_a_monitoring_camera_is_not_a_guest`
- `test_c20_appearing_already_inside_is_not_an_entry`
- `test_c21_standing_on_the_line_gives_no_repeats`
- `test_c22_inside_side_is_configurable`
- `test_c23_the_ledger_never_records_the_same_crossing_twice`
- `test_c24_same_person_crossing_again_right_away_is_one_entry`
- `test_d25_guest_ids_look_like_guest_001_and_parse_from_what_people_type`
- `test_d26_entry_hall_buffet_is_one_guest`
- `test_d27_walking_to_the_next_camera_soon_after_helps_a_borderline_match`
- `test_d28_same_borderline_look_after_a_long_gap_is_not_merged`
- `test_d29_similar_clothing_is_not_merged`
- `test_d30_returning_hours_later_keeps_the_id`
- `test_d31_uncertain_look_alike_is_unresolved_and_never_counted`
- `test_d32_guest_numbers_are_unique_under_concurrency`
- `test_d33_ledger_dedupe_is_enforced_by_the_database`
- `test_d34_restart_never_regenerates_ids`
- `test_d35_two_people_side_by_side_are_two_guests`
- `test_d36_brief_false_detection_creates_no_guest`
- `test_e37_to_e43_people_folder_layout_and_metadata`
- `test_e44_folder_names_are_safe`
- `test_e45_people_api_search_detail_and_files`
- `test_f46_three_cameras_at_once_keep_their_own_people`
- `test_f47_slow_processing_keeps_only_the_newest_frame`
- `test_f48_camera_that_keeps_failing_backs_off_and_recovers`
- `test_f49_repeated_live_updates_do_not_repeat_activity_or_change_counts`
- `test_f50_failed_camera_write_leaves_nothing_behind`
- `test_f51_start_event_is_all_or_nothing`
- `test_f52_camera_reconnect_with_new_track_numbers_counts_nobody_again`
- `test_f53_live_hub_memory_is_bounded`

## tests/test_analytics.py

- `test_the_busiest_window_is_the_peak_and_a_tie_keeps_the_earlier_one`
- `test_entries_inside_one_window_add_up_and_a_quiet_event_has_no_peak`

## tests/test_api.py

- `test_health_is_public`
- `test_dashboard_and_photos_need_a_session`
- `test_login_page_escapes_the_username`
- `test_page_is_utf8_with_style_and_script_inlined`
- `test_person_photo_served_with_login`
- `test_photo_path_traversal_blocked`
- `test_env_file_loader`

## tests/test_auth.py

- `test_password_hash_round_trip`
- `test_password_longer_than_bcrypt_allows_is_rejected`
- `test_safe_next_stays_on_this_site`
- `test_first_admin_is_created_once_and_later_env_password_is_ignored`
- `test_session_cookie_login_logout_and_same_access_for_both_roles`

## tests/test_camera_manager.py

- `test_mask_and_redact`
- `test_merge_keeps_stored_password`
- `test_crud_round_trip`
- `test_validation`

## tests/test_counting.py

- `test_crossing_in_and_out_needs_several_frames_each_side`
- `test_jitter_and_box_jumps_near_the_line_are_not_crossings`
- `test_one_walk_through_is_one_crossing_even_when_lingering_at_the_door`
- `test_track_first_seen_inside_is_not_counted`
- `test_in_side_left_flips_direction`
- `test_prune_forgets_old_tracks`
- `test_person_book_counts_entries_per_person_with_debounce`
- `test_in_out_in_quickly_is_three_real_crossings`
- `test_seen_inside_marks_inside_but_not_right_after_leaving`
- `test_person_book_restore_and_merge`
- `test_two_people_through_the_door_a_second_apart_are_both_entries`
- `test_a_quick_reversal_counts_but_the_same_direction_twice_does_not`
- `test_walking_along_the_line_then_crossing_is_one_entry`
- `test_first_seen_inside_is_not_an_entry_until_a_hall_camera_sees_them`
- `test_two_entry_cameras_seeing_one_walk_confirm_one_entry`
- `test_zones`

## tests/test_db.py

- `test_person_ids_survive_restart`
- `test_numbering_is_safe_with_many_writers`
- `test_embeddings_of_another_matcher_are_not_loaded`
- `test_merge_moves_everything_to_the_kept_person`
- `test_identity_changes_report_people_page_edits`
- `test_retention_purges_old_guests`
- `test_old_ids_and_photo_folders_are_upgraded`
- `test_several_photos_per_camera_survive_a_restart`
- `test_000001_folders_become_guest_001`
- `test_people_folders_list_open_search_sort`
- `test_delete_person_removes_row_and_folder`
- `test_merge_keeps_lower_number_and_best_photo`
- `test_merge_with_one_photo_per_camera_keeps_only_the_best`
- `test_review_same_new_and_dismiss`
- `test_detection_events_saved_and_listed`
- `test_processor_end_to_end_with_postgres`

## tests/test_event_lifecycle.py

- `test_jpg_png_and_webp_are_accepted_and_reencoded[.jpg]`
- `test_jpg_png_and_webp_are_accepted_and_reencoded[.png]`
- `test_jpg_png_and_webp_are_accepted_and_reencoded[.webp]`
- `test_real_file_type_is_checked_not_the_name`
- `test_oversized_and_tiny_photos_are_refused`
- `test_metadata_and_trailing_data_are_dropped`
- `test_create_event_then_upload_replace_and_remove_cover`
- `test_cover_uploads_are_validated`
- `test_create_scheduled_event_with_cover_in_one_flow`
- `test_scheduled_events_get_enabled_cameras_and_keep_their_snapshot`
- `test_delete_completed_event_removes_everything_it_owns`
- `test_delete_scheduled_event`
- `test_delete_live_event_stops_it_first_and_waits_for_the_processor`
- `test_deleting_event_cannot_be_started_or_scheduled`
- `test_failed_database_delete_puts_everything_back`
- `test_locked_files_are_finished_later`

## tests/test_event_workspace.py

- `test_display_codes_and_safe_photo_names`
- `test_photo_files_are_never_overwritten`
- `test_two_or_three_photos_per_zone_from_different_moments`
- `test_best_crop_of_each_moment_is_kept`
- `test_restart_continues_numbering_and_respects_the_limit`
- `test_full_queue_drops_offers_instead_of_blocking`
- `test_photo_errors_never_reach_the_camera_loop`
- `test_cross_camera_photos_belong_to_one_guest`
- `test_two_different_people_keep_separate_photos`
- `test_brief_unmatched_person_on_a_monitoring_camera_gets_no_profile`
- `test_photo_work_is_off_the_tracking_thread`
- `test_camera_setup_is_reused_by_every_new_event`
- `test_editing_or_removing_a_permanent_camera_leaves_events_alone`
- `test_event_can_override_a_camera_and_reset_it`
- `test_camera_setup_rejects_bad_input_and_hides_passwords`
- `test_events_never_share_people_or_photos`
- `test_profile_groups_photos_by_zone_with_labels`
- `test_deleting_a_profile_keeps_totals_and_other_events`
- `test_photos_survive_a_restart`
- `test_event_details_and_export`

## tests/test_fotoowl.py

- `test_manifest_and_zip`
- `test_signature_is_stable`

## tests/test_guest_identity_flow.py

- `test_the_reported_sequence_gives_three_guests_and_no_buffet_duplicate[memory]`
- `test_the_reported_sequence_gives_three_guests_and_no_buffet_duplicate[postgres]`
- `test_full_four_camera_scenario_with_restarts_and_simultaneous_entries[memory]`
- `test_full_four_camera_scenario_with_restarts_and_simultaneous_entries[postgres]`
- `test_guest_leaves_and_comes_back_keeps_their_id[memory]`
- `test_guest_leaves_and_comes_back_keeps_their_id[postgres]`
- `test_people_standing_at_the_entry_door_are_not_guests_until_they_walk_in[memory]`
- `test_people_standing_at_the_entry_door_are_not_guests_until_they_walk_in[postgres]`
- `test_guest_numbers_are_never_reused_or_shared_under_concurrency[memory]`
- `test_guest_numbers_are_never_reused_or_shared_under_concurrency[postgres]`
- `test_new_track_number_just_after_the_entry_line_still_makes_one_guest_with_one_entry[memory]`
- `test_new_track_number_just_after_the_entry_line_still_makes_one_guest_with_one_entry[postgres]`

## tests/test_identity.py

- `test_one_person_for_30_seconds_is_one_person`
- `test_needs_several_frames_and_samples_before_confirming`
- `test_flicker_never_creates_a_person`
- `test_walking_past_the_same_camera_again_keeps_the_id`
- `test_same_person_on_another_camera_keeps_the_id`
- `test_leaving_and_returning_keeps_the_original_id`
- `test_two_different_people_together_get_two_ids`
- `test_people_in_the_same_frame_are_never_one_person_even_if_they_look_alike`
- `test_two_cameras_seeing_a_new_person_at_once_create_one_person`
- `test_uncertain_match_is_not_counted_and_goes_to_review`
- `test_two_equally_close_guests_is_uncertain`
- `test_new_track_number_at_the_same_spot_continues_the_person`
- `test_clearly_different_person_at_the_same_spot_is_new`
- `test_ids_survive_a_restart`
- `test_camera_reconnect_with_new_track_numbers_counts_nobody_again`
- `test_merge_and_delete_from_the_people_page`
- `test_decisions_are_reported_once`
- `test_vectors_from_another_matcher_are_ignored_not_a_crash`
- `test_two_look_alikes_in_one_frame_after_a_restart_are_sorted_out`
- `test_similar_wedding_outfits_keep_separate_ids_or_go_to_review`
- `test_one_of_a_group_seen_alone_later_matches_their_own_id`
- `test_monitoring_cameras_only_still_give_a_stable_id`
- `test_short_occlusion_on_the_same_or_another_camera_keeps_the_id`

## tests/test_ingest.py

- `test_file_replay_delivers_every_frame_offline`
- `test_live_stream_reconnects_after_failures`
- `test_missing_video_file_is_skipped`

## tests/test_live.py

- `test_hub_long_poll_returns_only_new_changes`
- `test_events_are_saved_and_failures_do_not_stop_processing`
- `test_processor_reports_tracks_guests_and_lost_tracks`
- `test_camera_workers_restart_only_when_connection_changes`
- `test_health_reports_connect_disconnect_reconnect`
- `test_live_server_needs_token`
- `test_dashboard_gets_a_full_snapshot_after_a_processor_restart`
- `test_camera_link_format_is_checked`
- `test_reset_password_rewrites_only_that_line`

## tests/test_models.py

- `test_colour_body_vector_separates_outfits`
- `test_onnx_detector_decodes_person_boxes`

## tests/test_multi_banquet.py

- `test_multi_banquet_scenario`
- `test_banquet_create_rename_and_camera_ownership`
- `test_deleting_a_banquet_is_safe`
- `test_old_camera_setup_and_old_events_are_kept_as_they_were`
- `test_same_banquet_events_cannot_overlap_but_other_banquets_can`
- `test_one_physical_camera_is_never_opened_twice`
- `test_load_monitor_warns_only_when_the_pc_cannot_keep_up`
- `test_live_server_keeps_events_apart`
- `test_physical_camera_key_ignores_credentials_but_not_channels`

## tests/test_people_export.py

- `test_filename_uses_banquet_then_event_name`
- `test_zip_layout_metadata_and_skipped_files`
- `test_old_exports_are_cleaned_up`
- `test_each_event_downloads_only_its_own_people`
- `test_export_rules`

## tests/test_photos.py

- `test_overlap_fraction`
- `test_keeps_only_best_photo_per_camera_in_the_person_folder`
- `test_skips_crop_with_another_person_in_it`
- `test_skips_tiny_people`
- `test_no_temp_files_left`
- `test_quality_prefers_whole_person_in_view`

## tests/test_pipeline.py

- `test_one_person_walking_through_is_one_guest_one_entry_one_folder`
- `test_person_standing_in_view_for_30_seconds_is_one_guest`
- `test_same_person_on_another_camera_and_returning_keeps_the_id`
- `test_two_people_walking_in_together_are_two_guests`
- `test_brief_false_detection_crossing_the_line_is_not_counted`
- `test_unconfirmed_track_crossing_is_recorded_as_unresolved`
- `test_uncertain_match_goes_to_review_and_is_not_counted`
- `test_restart_keeps_ids_counts_and_folders`
- `test_two_cameras_see_the_same_new_person_at_once`
- `test_duplicate_box_on_one_person_is_one_detection`
- `test_same_uncertain_look_again_is_one_review_item`

## tests/test_reid_crosscam.py

- `test_guest_in_transit_is_accepted_a_little_below_the_old_bar`
- `test_two_guests_in_transit_close_together_go_to_review`
- `test_every_decision_is_explained_in_one_log_line`
- `test_startup_log_names_the_matcher_and_warns_about_the_fallback`
- `test_osnet_weights_are_found_whatever_their_name`
- `test_osnet_loads_torchreid_checkpoints_and_gives_512_values`
- `test_wrong_weights_fall_back_to_colour_with_the_reason`

## tests/test_reid_test.py

- `test_same_person_on_four_cameras_passes_and_writes_a_report`
- `test_a_different_person_on_the_hall_camera_fails_at_that_step`
- `test_walking_order_is_entry_monitoring_exit_or_as_given`

## tests/test_reid_views.py

- `test_colour_correction_makes_the_same_outfit_match_across_cameras`
- `test_colour_correction_lifts_a_dark_camera_without_blowing_out_white`
- `test_colour_correction_ignores_a_passing_red_dress_and_can_be_switched_off`
- `test_gallery_keeps_views_from_every_camera`
- `test_a_full_gallery_still_matches_a_third_camera_and_keeps_earlier_views`
- `test_many_stored_views_do_not_stop_a_later_camera_matching`
- `test_views_are_saved_with_their_camera_and_restored`
- `test_guest_walking_from_the_entrance_to_the_hall_is_found_among_recent_entries`
- `test_nobody_walks_from_the_exit_camera_into_the_hall`
- `test_two_guests_in_transit_who_look_alike_is_uncertain`
- `test_transit_floor_follows_the_thresholds`
- `test_cut_off_people_are_not_clean_views`
- `test_only_clean_views_are_used_for_matching`
- `test_several_snapshots_per_camera_spaced_out_and_best_kept`
- `test_a_guest_staying_in_view_gets_several_snapshots`
- `test_same_outfit_under_two_camera_colour_casts_is_one_guest`

## tests/test_retention.py

- `test_sweep_removes_only_old_person_folders`
- `test_sweep_old_layout`

## tests/test_scheduling.py

- `test_nothing_happens_before_the_start_time`
- `test_event_starts_at_its_start_time`
- `test_running_event_ends_at_its_end_time`
- `test_starting_becomes_live_once_the_processor_checks_in`
- `test_starting_without_a_processor_becomes_error_then_recovers`
- `test_ending_completes_after_the_final_checkpoint_or_grace`
- `test_whole_window_passed_while_off_is_missed_not_started_late`
- `test_start_time_passed_while_off_but_still_in_window_starts_now`
- `test_due_events_start_independently_of_each_other_and_of_running_ones`
- `test_end_of_one_event_frees_the_cameras_for_the_next_in_the_same_pass`
- `test_manual_start_after_end_time_is_left_to_the_host`
- `test_schedule_validation`
- `test_event_types_are_the_fixed_list_plus_other`
- `test_default_time_zone_works_without_tzdata`
- `test_create_scheduled_event_with_type`
- `test_create_rejects_bad_details_and_keeps_existing_events`
- `test_overlapping_schedules_are_refused`
- `test_event_starts_and_ends_automatically`
- `test_restart_recovers_without_starting_twice`
- `test_concurrent_schedulers_start_the_event_once`
- `test_missed_schedule_is_marked_not_started`
- `test_manual_start_and_end_do_not_conflict_with_the_schedule`
- `test_scheduler_never_stops_a_running_event_that_uses_the_same_camera`
- `test_scheduler_starts_an_event_while_another_banquet_is_live`
- `test_reschedule_a_scheduled_event_and_only_the_end_of_a_live_one`
- `test_scheduler_works_without_internet`
- `test_scheduler_thread_starts_and_stops_cleanly`
