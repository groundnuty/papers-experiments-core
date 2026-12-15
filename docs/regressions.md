# Regression list

A regression id (`B01`, `C19`, `O49`) names one failure mode that an earlier study met and that every release must keep handled. The letter is the group: B model backends, L agent loop and tools, R records and replay, C campaign and failure accounting, P provenance, S statistics and cause coding, O platform (Onedata), K replication packages. Each id a release guarantees has a test whose docstring starts with the id, and the release notes in [`CHANGELOG.md`](../CHANGELOG.md) name those ids. The inventory that cites these ids is [`inventory.md`](inventory.md).

This page is the index: one entry per id, in the order of the narrative, giving the failure, the tests that hold it and a link to the full text. The narrative (where each study met the failure, the commit that fixed it, what its test checks) is in [`archive/regressions-narrative.md`](archive/regressions-narrative.md), the file this index replaces, moved unchanged. Each narrative entry is one line of that file that starts with its id in bold. The "Narrative" link of an entry names that line, and `grep -n '^\*\*C19\.' docs/archive/regressions-narrative.md` finds it again. The table of the studies' sources, which the narrative cites by key, is at the top of the narrative.

An entry shows up to 2 tests as `path::function`, each from a different file: the files that hold most tests of the id come first, and the function is the first one of the id in its file. "(N in M files)" counts every test whose docstring starts with the id when this index was written, and `grep -rn '"""C19' tests` lists them. "none yet" marks an id with no test, which a release does not guarantee. `tests/test_regressions_index.py` checks that the ids and titles here are the narrative's, in its order, and that every test named exists with a docstring that starts with its id.

Groups: [B model backends](#b-model-backends) · [L loop and tools](#l-agent-loop-and-tools) · [R records and replay](#r-records-and-replay) · [C campaign and failure accounting](#c-campaign-and-failure-accounting) · [P provenance](#p-provenance) · [S statistics and cause coding](#s-statistics-and-cause-coding) · [O platform (Onedata)](#o-platform-onedata) · [K replication packages](#k-replication-packages).

## B. Model backends

**B01. Retry transient API errors with capped exponential backoff.** Tests (18 in 3 files): `tests/models/test_retry.py::test_b01_three_429s_then_an_answer_gives_one_reply_with_three_recorded_retries`, `tests/models/test_adapters_anthropic.py::test_b01_a_529_overload_is_retried_and_recorded_on_the_turn`. [Narrative, line 25](archive/regressions-narrative.md#L25)

**B02. Exhausted retries are infrastructure.** Tests (5 in 4 files): `tests/models/test_retry.py::test_b02_retries_that_run_out_are_infrastructure_of_kind_endpoint`, `tests/loop/test_loop_failures.py::test_b02_an_endpoint_failure_after_the_retries_is_infrastructure_with_the_partial_record`. [Narrative, line 27](archive/regressions-narrative.md#L27)

**B03. A request that was sent and is slow is never resent.** Tests (11 in 5 files): `tests/models/test_retry.py::test_b03_a_read_timeout_is_abandoned_after_exactly_one_request`, `tests/models/test_adapters_openai.py::test_b03_a_read_timeout_is_abandoned_after_one_request_with_usage_unknown`. [Narrative, line 29](archive/regressions-narrative.md#L29)

**B04. Echo the reasoning field when the model needs it.** Tests (3 in 1 file): `tests/models/test_adapters_openai.py::test_b04_with_echo_on_the_next_request_carries_the_reasoning_field`. [Narrative, line 31](archive/regressions-narrative.md#L31)

**B05. Anthropic thinking blocks go back verbatim.** Tests: `tests/models/test_adapters_anthropic.py::test_b05_thinking_blocks_go_back_verbatim_signatures_included`. [Narrative, line 33](archive/regressions-narrative.md#L33)

**B06. Served-model check.** Tests (40 in 2 files): `tests/models/test_served.py::test_b06_the_expected_id_with_nothing_else_reported_is_a_match`, `tests/models/test_adapters_openai.py::test_b06_what_the_replies_reported_is_in_the_record`. [Narrative, line 35](archive/regressions-narrative.md#L35)

**B07. A listed model is not a servable model.** Tests (13 in 4 files): `tests/models/test_admission.py::test_b07_a_model_that_is_listed_but_answers_400_on_completion_is_rejected`, `tests/campaign/test_scheduler.py::test_b07_a_model_whose_endpoint_omits_usage_is_held_as_not_admitted_and_no_run_starts`. [Narrative, line 37](archive/regressions-narrative.md#L37)

**B08. Unfrozen settings refuse a study run.** Tests (4 in 2 files): `tests/config/test_models.py::test_b08_unfrozen_settings_raise_before_any_request`, `tests/models/test_factory.py::test_b08_a_model_that_is_not_frozen_raises_before_anything_is_built_or_sent`. [Narrative, line 39](archive/regressions-narrative.md#L39)

**B09. A rejected key is not retried and not recorded.** Tests (3 in 3 files): `tests/models/test_adapters_anthropic.py::test_b09_a_rejected_key_gives_key_rejected_after_one_request`, `tests/models/test_adapters_openai.py::test_b09_a_rejected_key_gives_key_rejected_after_one_request_and_no_sdk_text_in_the_record`. [Narrative, line 41](archive/regressions-narrative.md#L41)

**B10. Usage is counted on arrival and never invented.** Tests (29 in 5 files): `tests/models/test_usage.py::test_b10_a_tally_starts_unknown_not_zero`, `tests/models/test_adapters_openai.py::test_b10_a_200_with_usage_and_no_choices_is_infrastructure_and_the_usage_still_counts`. [Narrative, line 43](archive/regressions-narrative.md#L43)

**B11. Output-token limits fit the model and the endpoint.** Tests (7 in 4 files): `tests/models/test_admission.py::test_b11_an_output_limit_over_the_endpoints_context_fails_admission_before_any_request`, `tests/models/test_adapters_openai.py::test_b11_a_model_with_a_lower_maximum_sends_its_own_value`. [Narrative, line 45](archive/regressions-narrative.md#L45)

**B12. A reply cut at the output limit is not an answer.** Tests (4 in 4 files): `tests/loop/test_agent_loop.py::test_b12_a_reply_cut_at_the_output_limit_is_an_output_cap_even_over_budget`, `tests/models/test_adapters_anthropic.py::test_b12_a_reply_cut_at_max_tokens_is_recorded_as_cut`. [Narrative, line 47](archive/regressions-narrative.md#L47)

**B13. Context overflow is the agent's outcome.** Tests (8 in 3 files): `tests/models/test_retry.py::test_b13_every_tested_provider_wording_classifies_as_context_overflow`, `tests/models/test_adapters_anthropic.py::test_b13_a_prompt_too_long_is_a_context_overflow_and_not_retried`. [Narrative, line 49](archive/regressions-narrative.md#L49)

**B14. Vendor extras pass through.** Tests: `tests/models/test_adapters_anthropic.py::test_b14_vendor_extras_such_as_thinking_reach_the_request`, `tests/models/test_adapters_openai.py::test_b14_vendor_extras_reach_the_request_body_and_sampling_keys_beyond_temperature_ride_along`. [Narrative, line 51](archive/regressions-narrative.md#L51)

**B15. Record what was sent, not what was meant.** Tests (9 in 5 files): `tests/models/test_route.py::test_b15_credentials_query_and_fragment_are_stripped_from_a_recorded_url`, `tests/models/test_adapters_openai.py::test_b15_the_recorded_settings_come_from_the_request_that_was_sent`. [Narrative, line 53](archive/regressions-narrative.md#L53)

**B16. Incompatible per-model rules are refused before any request.** Tests (18 in 4 files): `tests/config/test_models.py::test_b16_an_incompatible_combination_is_refused_at_configuration`, `tests/config/test_model_checks.py::test_b16_a_thinking_budget_at_or_above_the_output_maximum_is_refused_at_load_naming_file_and_key`. [Narrative, line 55](archive/regressions-narrative.md#L55)

**B17. Streamed replies must be complete.** Tests: none yet. [Narrative, line 57](archive/regressions-narrative.md#L57)

**B18. A model served by several declared deployments is one model.** Tests (32 in 6 files): `tests/models/test_served_accepted.py::test_b18_replies_from_two_declared_deployments_are_the_model`, `tests/campaign/test_accepted_fingerprints.py::test_b18_a_run_served_by_two_accepted_fingerprints_is_accepted_and_its_mix_recorded`. [Narrative, line 59](archive/regressions-narrative.md#L59)

**B19. An abandoned request has a bound on its prompt that is tight where its assumptions hold and the window where they do not.** Tests (73 in 5 files): `tests/models/test_request_bound.py::test_b19_the_first_request_has_no_previous_reply_so_the_window_bounds_it`, `tests/campaign/test_abandoned_bound.py::test_b19_a_request_held_to_its_reply_maximum_costs_the_prompt_bound_and_the_reply_maximum`. [Narrative, line 61](archive/regressions-narrative.md#L61)

**B20. A model behind a fleet's front can send an opaque session id and records the deployment that served each reply.** Tests (40 in 9 files): `tests/models/test_fleet_headers.py::test_f01_every_request_of_an_attempt_carries_the_same_opaque_session_id_and_it_is_not_a_setting`, `tests/config/test_extra_headers.py::test_x01_a_model_names_its_extra_headers_and_an_entry_that_names_none_has_none`. [Narrative, line 63](archive/regressions-narrative.md#L63)

**B21. A model request that a declared bound outlasts is the endpoint's failure, charged and run again, never the agent's time cap.** Tests (27 in 6 files): `tests/loop/test_model_request_bound.py::test_b21_the_bound_is_handed_while_it_is_the_shorter_and_lifted_once_the_time_left_is`, `tests/models/test_adapters_request_bound.py::test_b21_a_request_accepted_and_never_answered_ends_at_the_bound_as_endpoint_infrastructure`. [Narrative, line 65](archive/regressions-narrative.md#L65)

## L. Agent loop and tools

**L01. Malformed tool-call arguments are never run as `{}`.** Tests (5 in 1 file): `tests/loop/test_agent_loop.py::test_l01_malformed_arguments_are_reported_and_never_run`. [Narrative, line 69](archive/regressions-narrative.md#L69)

**L02. Unknown tools and wrong argument types are tool errors, not crashes.** Tests (3 in 1 file): `tests/loop/test_agent_loop.py::test_l02_an_unknown_tool_is_an_error_result_listing_the_tools`. [Narrative, line 71](archive/regressions-narrative.md#L71)

**L03. Turn cap counts rounds.** Tests (3 in 1 file): `tests/loop/test_agent_loop.py::test_l03_calls_in_one_turn_count_as_one_round`. [Narrative, line 73](archive/regressions-narrative.md#L73)

**L04. The agent is charged only for its own time.** Tests (55 in 9 files): `tests/loop/test_loop_time.py::test_l04_a_slow_infrastructure_call_leaves_the_charged_time_under_the_cap`, `tests/loop/test_loop_waits.py::test_l04_the_kinds_are_a_closed_vocabulary_of_the_harness_machinery_only`. [Narrative, line 75](archive/regressions-narrative.md#L75)

**L05. No hidden per-call limit.** Tests (6 in 3 files): `tests/loop/test_loop_time.py::test_l05_the_timeout_passed_to_the_provider_is_the_deadline_minus_now`, `tests/tools/test_function_provider.py::test_l05_a_plain_function_is_handed_the_time_the_run_has_left_so_it_can_bound_itself`. [Narrative, line 77](archive/regressions-narrative.md#L77)

**L06. Tool output is capped by a declared rule, and the rule is pinned.** Tests (12 in 2 files): `tests/loop/test_capping.py::test_l06_text_within_the_cap_is_delivered_whole`, `tests/loop/test_agent_loop.py::test_l06_the_model_sees_the_capped_text_and_the_record_keeps_the_full_result`. [Narrative, line 79](archive/regressions-narrative.md#L79)

**L07. A truncation by the data source is flagged.** Tests (3 in 1 file): `tests/loop/test_agent_loop.py::test_l07_a_result_cut_by_its_source_is_flagged_apart_from_the_harness_cap`. [Narrative, line 81](archive/regressions-narrative.md#L81)

**L08. A crash in harness code is not the agent's failure.** Tests (29 in 9 files): `tests/campaign/test_defect_log.py::test_l08_a_harness_defect_leaves_its_redacted_traceback_in_the_local_log_and_nowhere_else`, `tests/loop/test_loop_failures.py::test_l08_any_other_exception_from_the_backend_is_a_harness_defect_never_a_scored_failure`. [Narrative, line 83](archive/regressions-narrative.md#L83)

**L09. Calls after a terminal call are answered "skipped".** Tests (4 in 1 file): `tests/loop/test_agent_loop.py::test_l09_which_tools_are_terminal_is_part_of_the_manifest_hash_and_the_configuration_hash`. [Narrative, line 85](archive/regressions-narrative.md#L85)

**L10. Leaked tool calls are detected, not nudged.** Tests (11 in 1 file): `tests/loop/test_leaks.py::test_l10_each_leak_shape_is_labelled`. [Narrative, line 87](archive/regressions-narrative.md#L87)

**L11. An empty final reply differs from no reply.** Tests: `tests/loop/test_agent_loop.py::test_l11_an_empty_final_reply_differs_from_no_reply`. [Narrative, line 89](archive/regressions-narrative.md#L89)

**L12. MCP failures are split by side.** Tests (4 in 1 file): `tests/tools/test_mcp_client.py::test_l12_invalid_parameters_come_back_as_a_tool_error_for_the_model`. [Narrative, line 91](archive/regressions-narrative.md#L91)

**L13. The tool manifest is frozen and enforced by the server.** Tests (10 in 3 files): `tests/tools/test_mcp_client.py::test_l13_an_extra_tool_on_the_server_fails_the_start`, `tests/tools/test_manifest.py::test_l13_mismatches_name_extra_and_missing_tools`. [Narrative, line 93](archive/regressions-narrative.md#L93)

**L14. A tool server that does not start in time is broken.** Tests (3 in 1 file): `tests/tools/test_mcp_client.py::test_l14_a_server_that_answers_starts_within_a_generous_bound`. [Narrative, line 95](archive/regressions-narrative.md#L95)

**L15. Blocking waits never run on the event loop.** Tests (8 in 3 files): `tests/tools/test_function_provider.py::test_l15_blocking_waits_never_run_on_the_event_loop`, `tests/loop/test_loop_cancel.py::test_l15_the_loop_result_records_the_threads_a_cut_call_left_running`. [Narrative, line 97](archive/regressions-narrative.md#L97)

**L16. A tool call to an MCP server ends at its `timeout_s`, whether the loop made it or not.** Tests (11 in 4 files): `tests/tools/test_mcp_client.py::test_l16_a_call_the_server_never_answers_ends_at_its_bound_naming_the_tool`, `tests/loop/test_loop_time.py::test_l16_a_call_that_expires_at_the_agents_cap_is_cut_as_a_time_cap_not_set_aside`. [Narrative, line 99](archive/regressions-narrative.md#L99)

**L17. A tool server's hang past a declared per-call bound is the platform's, not the agent's time, and the bound never reaches a code cell.** Tests (52 in 9 files): `tests/records/test_tool_call_bound.py::test_l17_a_started_call_records_its_elapsed_seconds_and_a_call_that_never_started_has_none`, `tests/loop/test_loop_time.py::test_l17_a_call_whose_declared_bound_expires_first_is_knowledge_infrastructure_not_the_agents_time`. [Narrative, line 101](archive/regressions-narrative.md#L101)

**L18. A declared wall limit on one code cell kills a cell that runs past it, tells the agent, and the run goes on.** Tests (38 in 8 files): `tests/loop/test_code_cell_bound.py::test_l18_a_code_cell_is_handed_the_shorter_of_the_declared_limit_and_the_time_left`, `tests/onedata/sandbox/test_codetool_cell_bound.py::test_l18_the_code_tool_is_a_code_cell_provider_and_no_tool_server`. [Narrative, line 103](archive/regressions-narrative.md#L103)

## R. Records and replay

**R01. Records are written atomically and read back byte for byte.** Tests (12 in 4 files): `tests/records/test_record.py::test_R01_a_written_record_is_read_back_to_the_same_bytes`, `tests/records/test_golden.py::test_R01_the_golden_record_of_version_one_loads_and_writes_back_byte_for_byte`. [Narrative, line 107](archive/regressions-narrative.md#L107)

**R02. Unknown schema versions and fields are refused.** Tests (44 in 7 files): `tests/records/test_schema.py::test_R02_an_unknown_schema_version_is_refused_with_the_readable_ones_named`, `tests/records/test_v3_fixtures.py::test_R02_every_field_version_three_adds_is_optional_in_every_section_whatever_the_fixtures_hold`. [Narrative, line 109](archive/regressions-narrative.md#L109)

**R03. Replay re-derives every derived field without a model call.** Tests (81 in 11 files): `tests/replay/test_divergence.py::test_R03_the_prompt_text_must_have_its_recorded_hash`, `tests/replay/test_raw_chars.py::test_R03_every_kind_of_call_records_the_length_of_its_raw_result`. [Narrative, line 111](archive/regressions-narrative.md#L111)

**R04. Analysis refuses records without a current replay check.** Tests (44 in 8 files): `tests/replay/test_check.py::test_R04_a_batch_that_loads_round_trips_and_replays_passes_and_is_accepted`, `tests/e2e/test_verified_analysis.py::test_r04_the_check_records_the_environment_it_ran_under_which_is_the_campaigns`. [Narrative, line 113](archive/regressions-narrative.md#L113)

**R05. Decisions served during replay are recomputed offline.** Tests (3 in 1 file): `tests/replay/test_check.py::test_R05_a_recorded_decision_the_offline_recompute_contradicts_holds_the_batch`. [Narrative, line 115](archive/regressions-narrative.md#L115)

**R06. The echoed request is pinned by a digest.** Tests (5 in 2 files): `tests/replay/test_divergence.py::test_R06_tampering_with_recorded_reasoning_diverges_on_replay`, `tests/records/test_build.py::test_R06_the_request_digest_covers_the_conversation_the_request_carried`. [Narrative, line 117](archive/regressions-narrative.md#L117)

**R07. Records hold no interpreter-specific text.** Tests (2 in 1 file): `tests/records/test_build.py::test_R07_exception_text_is_a_class_name_plus_a_stable_message`. [Narrative, line 119](archive/regressions-narrative.md#L119)

**R08. Every archived record set is covered by the roundtrip test, and no output is archived without its replay check.** Tests (8 in 2 files): `tests/replay/test_check.py::test_R08_an_archive_yields_its_records_alone_never_a_hashed_only_file`, `tests/e2e/test_verified_analysis.py::test_r08_a_treatment_failure_left_out_is_counted_apart_and_not_as_scored`. [Narrative, line 121](archive/regressions-narrative.md#L121)

**R09. An infrastructure failure keeps its partial transcript.** Tests (5 in 1 file): `tests/records/test_build.py::test_R09_an_endpoint_failure_at_turn_three_leaves_turns_one_and_two_with_their_usage`. [Narrative, line 123](archive/regressions-narrative.md#L123)

**R10. Unknown is `None`, never 0.** Tests (6 in 3 files): `tests/records/test_record.py::test_R10_a_backend_that_reports_no_extra_usage_fields_leaves_them_absent_never_null_or_zero`, `tests/stats/test_pairing.py::test_r10_a_missing_outcome_is_excluded_from_its_pair_and_never_read_as_zero`. [Narrative, line 125](archive/regressions-narrative.md#L125)

**R11. Run keys are unique and replicates are real.** Tests (16 in 4 files): `tests/campaign/test_factors.py::test_r11_a_condition_key_is_checked_as_a_factor_before_its_value_is_typed`, `tests/campaign/test_resume.py::test_r11_the_store_refuses_a_run_on_a_task_its_condition_does_not_run`. [Narrative, line 127](archive/regressions-narrative.md#L127)

**R12. Secrets never reach a record.** Tests (90 in 11 files): `tests/records/test_redact.py::test_R12_a_name_that_ends_as_a_secret_name_does_is_a_secret`, `tests/replay/test_redaction.py::test_R12_a_secret_in_the_prompt_is_redacted_when_the_record_is_built_and_listed_by_path`. [Narrative, line 129](archive/regressions-narrative.md#L129)

**R13. Re-scoring is offline and versioned.** Tests (19 in 3 files): `tests/records/test_rescore.py::test_R13_a_record_is_re_scored_offline_and_the_scorers_version_is_recorded`, `tests/e2e/test_rescoring.py::test_r13_the_scores_are_kept_in_one_file_that_nothing_reads_back_and_never_in_a_record`. [Narrative, line 131](archive/regressions-narrative.md#L131)

**R14. A study's declared side files are verified with its records, fail-closed.** Tests (48 in 5 files): `tests/e2e/test_side_files.py::test_r14_a_study_with_side_files_runs_checks_and_analyses_with_each_side_file_hashed_into_the_check`, `tests/replay/test_side_files.py::test_r14_a_check_without_a_declaration_records_exactly_what_it_recorded_before`. [Narrative, line 133](archive/regressions-narrative.md#L133)

**R15. A declared side file is placed so that a kill is recoverable, and `check` never refuses what the study did not cause.** Tests (53 in 3 files): `tests/replay/test_side_file_placement.py::test_r15_the_helper_collects_through_the_sandbox_into_a_scratch_directory_outside_the_batch`, `tests/study/test_merge_side_files.py::test_r15_merge_finishes_the_rename_in_its_own_copy_and_leaves_the_shard_byte_for_byte`. [Narrative, line 135](archive/regressions-narrative.md#L135)

**R16. Reading a finished or sealed store writes nothing beside it.** Tests (35 in 9 files): `tests/campaign/test_storecopy.py::test_r16_a_copy_holds_the_store_and_its_wal_and_never_its_shm`, `tests/campaign/test_lock.py::test_r16_a_reader_never_creates_the_lock_file_and_is_refused_where_there_is_none`. [Narrative, line 137](archive/regressions-narrative.md#L137)

**R17. An analysis built without the platform scores with the scorers the run had, and a run never builds that way.** Tests (45 in 3 files): `tests/study/test_build_analysis.py::test_r17_a_run_calls_build_and_never_build_analysis`, `tests/package/test_rescored_package.py::test_r17_a_re_scored_batch_builds_a_package_that_passes_its_own_check_and_package_check`. [Narrative, line 139](archive/regressions-narrative.md#L139)

## C. Campaign and failure accounting

**C01. An API failure is never scored as the agent's.** Tests (54 in 16 files): `tests/campaign/test_store.py::test_c01_only_an_agent_outcome_can_be_scored_and_an_infrastructure_one_never_is`, `tests/records/test_treatment_targets.py::test_c01_the_decision_over_the_target_and_the_injection`. [Narrative, line 143](archive/regressions-narrative.md#L143)

**C02. The infrastructure-kind vocabulary is closed and survives to the export.** Tests (42 in 7 files): `tests/study/test_kinds.py::test_c02_a_platform_module_named_in_platforms_makes_its_treatable_kind_declarable`, `tests/test_errors.py::test_c02_a_study_s_own_kinds_hold_only_for_its_scope_however_the_scope_ends`. [Narrative, line 145](archive/regressions-narrative.md#L145)

**C03. Attempts are charged by cause.** Tests (8 in 3 files): `tests/campaign/test_store.py::test_c03_a_mixed_sequence_charges_exactly_the_infrastructure_attempts`, `tests/campaign/test_prerun_spare.py::test_a_pre_run_outage_right_after_a_failed_post_run_check_is_set_aside_uncharged`. [Narrative, line 147](archive/regressions-narrative.md#L147)

**C04. A kill at any point resumes cleanly.** Tests (30 in 10 files): `tests/campaign/test_recovery.py::test_c04_a_kill_before_the_marker_leaves_an_interrupted_uncharged_attempt_and_a_run_to_redo`, `tests/campaign/test_legacy_markers.py::test_c04_a_schema_one_marker_reads_under_the_version_one_rule_and_is_marked_legacy`. [Narrative, line 149](archive/regressions-narrative.md#L149)

**C05. An interrupted attempt costs what its call log recorded and its request in flight, or its bound, never 0.** Tests (65 in 8 files): `tests/campaign/test_interrupted_spend.py::test_c05_two_replies_recorded_and_one_request_in_flight_are_charged_the_replies_and_that_requests_bound`, `tests/campaign/test_interrupted_journal.py::test_c05_the_journal_has_a_line_per_request_before_it_goes_out_and_per_reply_with_its_counts`. [Narrative, line 151](archive/regressions-narrative.md#L151)

**C06. A campaign never resumes into a different experiment.** Tests (165 in 29 files): `tests/deploy/test_hpc_fed_verify_data.py::test_c06_a_core_rerun_on_a_linked_federation_whose_link_check_passes_leaves_it_linked_and_plan_takes_it`, `tests/campaign/test_manifest.py::test_c06_a_platforms_settings_are_a_section_of_the_fingerprint_that_a_resume_cannot_change`. [Narrative, line 153](archive/regressions-narrative.md#L153)

**C07. One dispatcher per store.** Tests (10 in 3 files): `tests/campaign/test_lock.py::test_c07_a_second_dispatcher_on_the_same_store_is_refused_at_once`, `tests/campaign/test_scheduler_close.py::test_c07_a_second_dispatcher_cannot_take_the_lock_while_a_worker_is_mid_attempt_after_close_is_called`. [Narrative, line 155](archive/regressions-narrative.md#L155)

**C08. Run order is seeded and stable when the plan grows.** Tests (10 in 2 files): `tests/campaign/test_manifest.py::test_c08_adding_runs_keeps_the_relative_order_of_the_existing_ones`, `tests/campaign/test_resume.py::test_c08_resuming_with_another_order_seed_is_refused`. [Narrative, line 157](archive/regressions-narrative.md#L157)

**C09. Exhausted runs reach the analysis.** Tests (9 in 2 files): `tests/campaign/test_export.py::test_c09_an_exhausted_run_appears_in_the_export_with_its_reasons`, `tests/test_report.py::test_c09_set_aside_counts_are_described_as_covering_every_run_not_only_the_analysed_ones`. [Narrative, line 159](archive/regressions-narrative.md#L159)

**C10. Harness bugs are neither infrastructure nor outcomes.** Tests (25 in 5 files): `tests/campaign/test_harness_stop.py::test_c10_three_harness_errors_of_a_kind_stop_that_model_and_no_other`, `tests/campaign/test_scheduler_gates.py::test_c10_three_harness_errors_of_a_kind_for_one_model_stop_its_dispatch`. [Narrative, line 161](archive/regressions-narrative.md#L161)

**C11. Health that cannot be read is unhealthy.** Tests (131 in 15 files): `tests/study/test_platform_deferral.py::test_c11_a_study_points_at_its_platform_configuration_and_by_default_at_the_platform_toml_beside_it`, `tests/campaign/test_healthgate.py::test_c11_a_check_that_cannot_be_read_is_unhealthy`. [Narrative, line 163](archive/regressions-narrative.md#L163)

**C12. Unknown cost holds like over-budget.** Tests (18 in 4 files): `tests/campaign/test_gate.py::test_c12_a_model_without_a_price_is_held_at_the_budget_gate_and_a_free_one_is_not`, `tests/config/test_prices.py::test_c12_the_price_table_loads_and_a_free_model_is_priced_without_one`. [Narrative, line 165](archive/regressions-narrative.md#L165)

**C13. A release counts once and only for the stop it names.** Tests (37 in 5 files): `tests/campaign/test_release.py::test_c13_a_line_naming_the_serial_of_the_stop_in_force_ends_it_once_and_is_used_up`, `tests/campaign/test_harness_stop_release.py::test_c13_each_stop_is_given_a_serial_shown_in_its_event_its_hold_and_the_status`. [Narrative, line 167](archive/regressions-narrative.md#L167)

**C14. Overrides reach execution.** Tests (4 in 3 files): `tests/campaign/test_scheduler.py::test_c14_the_endpoint_the_campaign_admitted_is_the_one_every_run_uses`, `tests/models/test_factory.py::test_c14_a_base_url_override_is_the_one_the_backend_and_its_record_use`. [Narrative, line 169](archive/regressions-narrative.md#L169)

**C15. Endpoint health is tracked per unit.** Tests (17 in 3 files): `tests/campaign/test_units.py::test_c15_n_failures_pause_the_unit_and_one_success_clears_it`, `tests/campaign/test_scheduler_gates.py::test_c15_n_failures_pause_the_unit_and_one_success_clears_it`. [Narrative, line 171](archive/regressions-narrative.md#L171)

**C16. An endpoint whose identity changed during a run makes the run infrastructure.** Tests (10 in 3 files): `tests/campaign/test_identity.py::test_c16_the_first_reply_sets_the_baseline_and_a_later_run_with_the_same_identity_changes_nothing`, `tests/campaign/test_accepted_fingerprints.py::test_c16_a_model_that_declares_no_set_is_checked_against_its_baseline_as_before`. [Narrative, line 173](archive/regressions-narrative.md#L173)

**C17. An unexpected worker exception stops dispatch loudly.** Tests (3 in 2 files): `tests/campaign/test_defect_log.py::test_c17_an_unwritable_log_never_costs_the_record_and_stops_dispatch_naming_it`, `tests/campaign/test_scheduler.py::test_c17_an_unexpected_worker_exception_stops_dispatch_loudly_and_leaves_the_run_for_recovery`. [Narrative, line 175](archive/regressions-narrative.md#L175)

**C18. Two conditions never share attempt keys.** Tests (3 in 1 file): `tests/campaign/test_factors.py::test_c18_two_conditions_with_the_same_model_produce_disjoint_run_keys`. [Narrative, line 177](archive/regressions-narrative.md#L177)

**C19. Leases on shared mutable resources fail safe.** Tests (135 in 17 files): `tests/campaign/test_lease.py::test_c19_a_key_is_held_by_one_lease_at_a_time`, `tests/onedata/placement/test_users.py::test_a_user_used_twice_is_refused_naming_the_slot_and_the_plane_and_not_the_user`. [Narrative, line 179](archive/regressions-narrative.md#L179)

**C20. Store schema changes are crash-safe.** Tests (14 in 3 files): `tests/campaign/test_store.py::test_c20_a_kill_between_two_migrations_reopens_and_finishes`, `tests/campaign/test_store_concurrent_open.py::test_c20_sixteen_processes_opening_new_databases_together_all_get_wal_and_full_synchronous`. [Narrative, line 181](archive/regressions-narrative.md#L181)

**C21. A snapshot of a live store is consistent.** Tests: none yet. [Narrative, line 183](archive/regressions-narrative.md#L183)

**C22. Model-level infrastructure faults are confirmed before relabelling.** Tests: none yet. [Narrative, line 185](archive/regressions-narrative.md#L185)

**C23. The report accounts for every planned run and every pair.** Tests (12 in 4 files): `tests/test_report.py::test_c23_each_condition_shows_its_planned_runs_how_each_ended_and_its_attempts_set_aside`, `tests/e2e/test_tiny_study.py::test_c23_analysis_json_and_the_report_account_for_every_planned_run_and_every_pair`. [Narrative, line 187](archive/regressions-narrative.md#L187)

**C24. A tiered price is applied request by request.** Tests (14 in 2 files): `tests/campaign/test_tiered_cost.py::test_c24_an_attempt_of_a_tiered_model_costs_each_request_at_its_own_tier`, `tests/config/test_price_tiers.py::test_c24_tiers_load_from_the_model_table_each_with_its_boundary_and_its_prices`. [Narrative, line 189](archive/regressions-narrative.md#L189)

**C25. A run's reservation is the most its caps let it cost, the request past its token cap included.** Tests (12 in 4 files): `tests/campaign/test_worst_case.py::test_c25_a_capped_reply_bounds_the_output_and_the_rest_of_the_cap_is_input_at_the_upper_tier`, `tests/campaign/test_scheduler_gates.py::test_c25_a_campaign_with_a_budget_refuses_to_open_with_a_priced_model_that_has_no_context_window`. [Narrative, line 191](archive/regressions-narrative.md#L191)

**C26. A send the token cap cannot account for reserves its own bound before it is sent.** Tests (31 in 6 files): `tests/campaign/test_topups.py::test_c26_the_bounds_of_this_file_are_the_stubs_cap_and_window_at_the_dearest_rate`, `tests/models/test_spend.py::test_c26_a_send_that_failed_after_it_may_have_been_billed_is_told_to_the_guard_before_it_is_sent_again`. [Narrative, line 193](archive/regressions-narrative.md#L193)

**C27. The bound by the reply maximum needs an endpoint shown to hold replies to it.** Tests (27 in 6 files): `tests/campaign/test_reply_cap.py::test_c27_the_bound_is_by_the_reply_maximum_only_when_the_caller_says_the_replies_are_held_to_it`, `tests/campaign/test_record_capped.py::test_c27_a_run_reserved_by_the_window_has_that_bound_and_the_stores_mark_in_its_record`. [Narrative, line 195](archive/regressions-narrative.md#L195)

**C28. A sharded campaign partitions its plan by pair, the same way on every host.** Tests (41 in 7 files): `tests/campaign/test_shard_run.py::test_c28_a_shards_plan_is_its_pairs_of_the_whole_plan_in_the_whole_plans_places_and_order`, `tests/campaign/test_shard.py::test_c28_the_partition_is_disjoint_and_covering_and_never_splits_a_pair`. [Narrative, line 197](archive/regressions-narrative.md#L197)

**C29. Shards merge into one batch only when they are one campaign run against one environment.** Tests (105 in 13 files): `tests/study/test_merge.py::test_c29_a_good_merge_writes_the_batch_the_snapshots_and_the_merge_file`, `tests/test_report_shards.py::test_c29_a_merged_batch_has_a_row_per_shard_and_condition_with_its_label_start_and_run_counts`. [Narrative, line 199](archive/regressions-narrative.md#L199)

**C30. Shares of a campaign's caps and budget never sum past the totals.** Tests (14 in 4 files): `tests/campaign/test_shard.py::test_c30_whole_number_shares_sum_to_the_total`, `tests/campaign/test_shard_run.py::test_c30_a_resume_with_other_shares_is_refused`. [Narrative, line 201](archive/regressions-narrative.md#L201)

**C31. An instrument that finds its manipulation unrealised sets the attempt aside.** Tests (58 in 12 files): `tests/records/test_instrument_hooks.py::test_c31_an_instrument_with_the_hooks_is_still_an_instrument_and_one_without_them_needs_no_change`, `tests/records/test_instrument_optional_hooks.py::test_c31_the_exported_list_names_each_optional_hook_once_and_none_of_the_required_members`. [Narrative, line 203](archive/regressions-narrative.md#L203)

**C32. A shard never holds pairs it cannot run, and a campaign can shard by model.** Tests (61 in 8 files): `tests/campaign/test_shard_budget.py::test_c32_a_runs_reservation_is_the_larger_of_its_bounds_with_and_without_the_reply_maximum`, `tests/study/test_merge_by_model.py::test_c32_each_shard_by_model_ran_its_models_runs_only_one_at_a_time`. [Narrative, line 205](archive/regressions-narrative.md#L205)

**C33. A start the platform holds back costs no attempt, and the campaign holds instead of spinning.** Tests (16 in 3 files): `tests/campaign/test_scheduler_holds.py::test_c33_a_start_held_back_at_the_attempt_costs_its_run_no_attempt_however_often`, `tests/campaign/test_liveness.py::test_c33_an_attempt_is_live_while_its_store_says_running_and_ended_once_it_holds_a_result`. [Narrative, line 207](archive/regressions-narrative.md#L207)

**C34. A fault on one target is declared with its target, and never scored without it.** Tests (15 in 5 files): `tests/onedata/test_fault_treatment.py::test_c34_an_outage_is_the_treatment_only_of_the_declared_provider_while_the_injector_held_it`, `tests/campaign/test_factors.py::test_c34_a_kind_that_requires_a_target_is_refused_without_one_naming_file_condition_and_kind`. [Narrative, line 209](archive/regressions-narrative.md#L209)

**C35. A resume says when the platform's settings outside the fingerprint are not the ones the campaign started with.** Tests (28 in 6 files): `tests/campaign/test_reset_settings.py::test_c35_a_first_start_records_the_effective_settings_and_says_nothing`, `tests/onedata/placement/test_rangemap.py::test_c35_the_settings_a_resume_compares_are_every_effective_value_of_the_table_but_the_providers_name`. [Narrative, line 211](archive/regressions-narrative.md#L211)

**C36. An export says which campaign it is of, and a reader can check it.** Tests (24 in 5 files): `tests/campaign/test_export_fingerprint.py::test_c36_the_export_carries_the_fingerprint_the_store_records_and_its_hash`, `tests/campaign/test_export_join.py::test_c36_shards_that_share_a_fingerprint_give_the_merged_export_that_one_where_the_shards_put_it`. [Narrative, line 213](archive/regressions-narrative.md#L213)

**C37. A study built in code runs through the one public entry, with its own kinds in scope and its config checked as a loaded one is.** Tests (23 in 2 files): `tests/study/test_run_built_study.py::test_c37_an_executor_thread_sees_the_kinds_of_a_study_built_in_code`, `tests/campaign/test_factors.py::test_c37_a_schema_rebuilt_from_its_parts_is_the_schema_and_holds_every_rule_again`. [Narrative, line 215](archive/regressions-narrative.md#L215)

**C38. A campaign run in batches by factor levels stays one campaign, and its batches never pass the totals.** Tests (44 in 4 files): `tests/study/test_merge_selection.py::test_c38_selections_merged_give_the_analysis_of_one_driver_byte_for_byte`, `tests/campaign/test_selection.py::test_c38_a_selection_reads_factor_levels_and_keeps_the_runs_they_select`. [Narrative, line 217](archive/regressions-narrative.md#L217)

**C39. A report says what each model cost, on which basis, and what served and retried its requests.** Tests (40 in 4 files): `tests/campaign/test_model_usage.py::test_c39_every_class_of_attempt_has_its_attempts_tokens_and_dollars_on_the_basis_it_was_charged_on`, `tests/test_report_model_usage.py::test_c39_the_report_has_a_section_with_each_models_spend_on_each_basis`. [Narrative, line 219](archive/regressions-narrative.md#L219)

**C40. A failed instrument start keeps a diagnostic snapshot on the attempt.** Tests (59 in 7 files): `tests/campaign/test_declared_secrets.py::test_c40_a_secret_the_study_declares_before_its_instruments_start_is_redacted_from_a_failed_starts_diagnostic`, `tests/campaign/test_attempt_diagnostic.py::test_c40_a_diagnostic_is_withheld_when_the_redaction_context_is_not_known_to_be_whole`. [Narrative, line 221](archive/regressions-narrative.md#L221)

**C41. A run taken on a lease runs exactly the one run it names, in a store of its own, says which lease in every record, and every other form keeps its bytes.** Tests (51 in 7 files): `tests/study/test_run_lease.py::test_c41_a_lease_runs_exactly_the_one_run_it_names_in_a_store_of_its_own`, `tests/campaign/test_run_lease.py::test_c41_a_lease_file_reads_into_the_lease_and_the_pinned_json_reads_back_to_it`. [Narrative, line 223](archive/regressions-narrative.md#L223)

**C42. A campaign leased to federations that come and go counts each run once, within its budget and caps.** Tests (100 in 13 files): `tests/campaign/elastic/test_ledger_leases.py::test_c42_a_lease_names_its_run_fingerprint_attempt_base_grant_and_hard_term`, `tests/campaign/elastic/test_ledger_attempts.py::test_c42_a_lost_lease_nobody_can_read_costs_its_run_one_charged_attempt_and_a_run_that_keeps_losing_ends`. [Narrative, line 225](archive/regressions-narrative.md#L225)

**C43. An elastic fleet comes up to what its ledger can use, and goes down only with its evidence collected and no lease in flight.** Tests (68 in 4 files): `tests/deploy/test_hpc_fleet_control.py::test_c43_observe_reads_members_jobs_nodes_and_quota_and_asks_slurm_only_of_its_own_jobs`, `tests/campaign/elastic/test_control_lifecycle.py::test_c43_a_federation_up_linked_and_verified_joins_with_its_earliest_job_end_and_queue_wait`. [Narrative, line 227](archive/regressions-narrative.md#L227)

**C44. A lease reaches exactly its federation, once, and every end of it is read once and only as that lease's.** Tests (43 in 4 files): `tests/campaign/elastic/test_dispatch.py::test_c44_a_lease_goes_out_after_its_site_answered_and_is_sent_only_once_the_listing_shows_it`, `tests/campaign/elastic/test_worker.py::test_c44_the_worker_runs_its_leases_one_at_a_time_in_lease_order_and_beats_while_each_runs`. [Narrative, line 229](archive/regressions-narrative.md#L229)

**C45. An elastic campaign is merged by run: exactly one counted lease per run, the rest kept as evidence, and today's merges unchanged.** Tests (73 in 5 files): `tests/study/test_merge_by_run.py::test_c45_the_batch_holds_exactly_the_records_of_each_runs_counted_lease`, `tests/stats/test_federation_effect.py::test_c45_the_estimated_site_effect_recovers_the_planted_shift`. [Narrative, line 231](archive/regressions-narrative.md#L231)

**C46. A lost lease's spend is read from its own spend journal, and the operator's keys never outlive the worker's home.** Tests (15 in 5 files): `tests/study/test_dead_store_journal.py::test_a_store_snapshotted_mid_run_is_read_with_its_journal`, `tests/deploy/test_hpc_fleet_worker.py::test_the_worker_runs_in_a_private_home_with_the_keys_and_nothing_of_them_is_recorded_or_printed`. [Narrative, line 233](archive/regressions-narrative.md#L233)

**C47. A remote site is read whole or not at all over ssh, and goes down only with its evidence copy here.** Tests (17 in 3 files): `tests/deploy/test_hpc_fleet_ssh.py::test_a_site_command_runs_over_ssh_from_the_fleet_with_site_env_and_every_word_unchanged`, `tests/campaign/elastic/test_ssh_transport.py::test_the_options_are_the_four_and_never_weaken_host_key_checking`. [Narrative, line 235](archive/regressions-narrative.md#L235)

**C50. A campaign's members run on any platform it declares, and on no other, and each run records the one it ran under.** Tests (17 in 6 files): `tests/campaign/elastic/test_ledger_platforms.py::test_c50_federations_on_two_declared_platforms_both_join_and_each_lease_keeps_its_federations`, `tests/study/test_declared_platforms.py::test_c50_members_on_two_declared_platforms_have_one_campaign_fingerprint_holding_the_set`. [Narrative, line 237](archive/regressions-narrative.md#L237)

**C48. A deployment nobody declared never counts, and declaring one never makes a new campaign.** Tests (12 in 6 files): `tests/campaign/elastic/test_ledger_declarations.py::test_c48_an_undeclared_fingerprint_pauses_its_model_alone_and_leaves_leases_in_flight_running`, `tests/campaign/test_lease_declared.py::test_c48_a_reply_with_no_fingerprint_is_undeclared_unless_none_is_declared_and_none_admits_no_fingerprint`. [Narrative, line 239](archive/regressions-narrative.md#L239)

**C49. A federation the controller adds gets its study data ingested and verified before it joins, and one whose prepare fails never joins.** Tests (14 in 1 file): `tests/deploy/test_hpc_fleet_prepare.py::test_c49_a_prepare_that_leaves_the_marker_runs_once_then_the_member_joins_its_log_stays_at_the_site`. [Narrative, line 241](archive/regressions-narrative.md#L241)

**C51. A host's Compose federations are one site's members: one fingerprint, no collision, an end proven over the worker's whole tree, and no down.** Tests (11 in 3 files): `tests/deploy/test_compose_site.py::test_two_static_members_of_one_site_join_and_each_takes_a_lease`, `tests/deploy/test_compose_instances.py::test_instances_of_one_layout_have_their_own_project_network_domain_ports_and_root`. [Narrative, line 243](archive/regressions-narrative.md#L243)

**C52. A Compose federation's declared data joins the campaign only once read back as its manifest.** Tests (8 in 3 files): `tests/deploy/test_compose_site.py::test_c52_a_marker_is_no_marker_when_any_field_is_not_the_files_now`, `tests/deploy/test_compose_instances.py::test_c52_up_writes_the_roots_compose_file_as_the_compose_command_prints_it`. [Narrative, line 246](archive/regressions-narrative.md#L246)

**C53. Controllers of several ledgers never pass a shared model cap or a shared site's maximum together, defer to a ledger with runs waiting, and never run two workers on one Compose federation.** Tests (15 in 3 files): `tests/deploy/test_hpc_fleet_share.py::test_c53_two_controllers_sharing_a_site_file_never_pass_its_maximum_together`, `tests/campaign/elastic/test_siblings.py::test_c53_a_shared_cap_holds_across_two_ledgers_over_many_rounds_and_a_freed_slot_goes_to_the_other`. [Narrative, line 248](archive/regressions-narrative.md#L248)

**C54. A down sweeps the agent's node after ending the steps that hold it, and a down that could not is never repeated by the controller.** Tests (7 in 4 files): `tests/deploy/test_hpc_fed_sandbox.py::test_c54_down_ends_a_live_step_of_the_agents_job_by_its_id_and_sweeps_once_it_ended`, `tests/campaign/elastic/test_control_lifecycle.py::test_c54_a_member_whose_down_could_not_sweep_a_node_is_never_taken_down_again_by_the_controller`. [Narrative, line 250](archive/regressions-narrative.md#L250)

**C55. An operator's pause of one model stops its new leases at once and lifts only itself.** Tests (20 in 2 files): `tests/campaign/elastic/test_ledger_pause_guard.py::test_c55_a_controller_of_this_core_declares_itself_while_it_holds_the_ledger_and_not_after`, `tests/campaign/elastic/test_ledger_pauses.py::test_c55_a_paused_model_gets_no_new_lease_while_the_others_go_on_and_says_why`. [Narrative, line 252](archive/regressions-narrative.md#L252)

**C56. A site that trusts the queue adds with no idle node, one waiting up at a time, and every other limit still binds.** Tests (9 in 2 files): `tests/campaign/elastic/test_control_node_room.py::test_c56_the_default_counts_idle_nodes_and_the_limits_name_the_mode`, `tests/deploy/test_hpc_fleet_control.py::test_c56_a_site_that_trusts_the_queue_adds_with_no_idle_node_and_the_log_names_the_mode`. [Narrative, line 254](archive/regressions-narrative.md#L254)

**C57. A joining federation's worker is launched while an add of its fleet holds the fleet's lock, and never beside a down of its own federation.** Tests (4 in 1 file): `tests/deploy/test_hpc_fleet_worker_launch.py::test_c57_a_worker_is_launched_while_an_add_holds_the_fleets_lifecycle_lock`. [Narrative, line 256](archive/regressions-narrative.md#L256)

**C59. An operator's drain of one federation beside a live controller is honoured at its next issue and tick, and a lease in flight runs to its end.** Tests (5 in 1 file): `tests/campaign/elastic/test_ledger_drain.py::test_c59_a_drain_beside_a_live_controller_is_honoured_at_its_next_issue_and_tick`. [Narrative, line 258](archive/regressions-narrative.md#L258)

**C60. A downed member the ledger shows ended counts what its jobs billed against its site's allowance, and one whose times are not known counts its whole --time.** Tests (6 in 2 files): `tests/campaign/elastic/test_control_allowance.py::test_c60_a_downed_member_the_ledger_shows_ended_counts_what_its_jobs_billed`, `tests/deploy/test_hpc_fleet_share.py::test_c60_a_sharing_controllers_held_units_count_a_downed_member_at_what_it_billed`. [Narrative, line 260](archive/regressions-narrative.md#L260)

**C61. A read log up to 256 MiB is kept whole: the collector and the reader share the cap, and the side file takes any log the collector wrote.** Tests (10 in 3 files): `tests/onedata/readlog/test_collector.py::test_c61_the_collectors_default_cap_is_256_mib_here_and_in_paths`, `tests/onedata/readlog/test_reader.py::test_c61_the_readers_limit_is_the_collectors_cap_of_256_mib_and_one_byte_more_is_not_read`. [Narrative, line 262](archive/regressions-narrative.md#L262)

**C62. A site adds nothing while a retirement there is planned or running, so its down gets the fleet's lock, and adds resume once it is done.** Tests (5 in 1 file): `tests/campaign/elastic/test_control_retire_hold.py::test_c62_a_retirement_planned_at_a_site_holds_its_adds_that_tick`. [Narrative, line 264](archive/regressions-narrative.md#L264)

**C63. A collector's log is copied out of the Apptainer sandbox, and its bytes handed on, only after the token scan has passed.** Tests (3 in 2 files): `tests/onedata/sandbox/apptainer/test_collect.py::test_c63_the_egress_log_is_copied_and_exposed_only_after_its_scan`, `tests/onedata/sandbox/apptainer/test_readlog.py::test_c63_the_read_log_is_copied_and_exposed_only_after_its_scan`. [Narrative, line 266](archive/regressions-narrative.md#L266)

**C64. A lease's budget gate counts its run once and holds nothing for a second run its store can never start.** Tests (4 in 2 files): `tests/campaign/test_gate.py::test_c64_a_single_run_gate_counts_its_run_in_flight_once_and_asks_about_no_second_run`, `tests/campaign/test_lease_gate_one_run.py::test_c64_a_lease_whose_grant_covers_one_reservation_runs_its_run_with_no_hold_and_no_stop`. [Narrative, line 268](archive/regressions-narrative.md#L268)

**C65. The fleet's read of a fault relay ages its heartbeat against a clock read for that member, not one taken before the walk.** Tests (9 in 2 files): `tests/deploy/test_hpc_fleet_observe_relay_clock.py::test_c65_a_member_read_a_minute_into_the_walk_with_a_heartbeat_5_s_old_at_its_read_is_not_gone`, `tests/onedata/test_fault_relay.py::test_c65_a_heartbeat_far_ahead_of_the_readers_clock_is_no_live_relay`. [Narrative, line 270](archive/regressions-narrative.md#L270)

**C66. A lease's grant can be raised before any lease of the model is issued, so a gate that counts its run twice never holds the lease and an issued lease's accounting never changes.** Tests (36 in 3 files): `tests/campaign/elastic/test_ledger_set_grant.py::test_c66_set_grant_raises_the_named_models_grant_and_every_later_lease_of_it_carries_it`, `tests/campaign/elastic/test_ledger_topup_allowance.py::test_c66_the_flag_raises_only_the_named_models_grant_by_exactly_the_allowance`. [Narrative, line 272](archive/regressions-narrative.md#L272)

**C67. A batch merged by run is packaged from the files its merge.json names, and an anonymised package moves the campaign fingerprint's hash everywhere the merge binds it.** Tests (9 in 2 files): `tests/package/test_by_run_package.py::test_c67_the_package_holds_every_snapshot_merge_json_lists_as_the_batch_holds_it_and_passes_its_own_check`, `tests/package/test_spec.py::test_c67_a_batch_merged_by_run_selects_exactly_the_snapshots_its_merge_json_lists`. [Narrative, line 274](archive/regressions-narrative.md#L274)

**C68. No lease lets a run pass `max_attempts` across its leases: a run is leased again only once its earlier leases' charged attempts are final.** Tests (14 in 3 files): `tests/campaign/elastic/test_ledger_holds.py::test_c68_a_stale_lease_whose_store_charged_two_holds_its_run_until_settled_and_then_leaves_one_try`, `tests/campaign/elastic/test_control_ledger.py::test_c68_a_held_run_last_in_its_set_leaves_demand_at_zero_and_the_controller_drains_only_idle_members`. [Narrative, line 276](archive/regressions-narrative.md#L276)

## P. Provenance

**P01. Unknown code is dirty code, and dirty code does not start a study run.** Tests (22 in 3 files): `tests/provenance/test_codestamp.py::test_p01_a_tree_with_neither_git_nor_stamp_is_unknown_and_dirty_and_refuses_start`, `tests/provenance/test_core_identity.py::test_p01_a_change_to_what_a_build_reads_is_dirt_and_one_elsewhere_or_a_marker_at_the_top_is_not`. [Narrative, line 280](archive/regressions-narrative.md#L280)

**P02. Code identity includes the data files the code reads, and is re-verified.** Tests (26 in 3 files): `tests/study/test_plugin_modules.py::test_p02_a_plugin_imports_a_module_beside_it_that_the_code_identity_covers`, `tests/study/test_plugin_import.py::test_p02_a_study_directory_that_holds_the_core_loads_and_keeps_the_core_in_the_process`. [Narrative, line 282](archive/regressions-narrative.md#L282)

**P03. Tree hashes ignore modification times and caches.** Tests (3 in 1 file): `tests/provenance/test_codestamp.py::test_p03_touching_a_file_leaves_the_hash_unchanged`. [Narrative, line 284](archive/regressions-narrative.md#L284)

**P04. Every output manifest carries the hash of its configuration and preregistration.** Tests (8 in 2 files): `tests/stats/test_prereg.py::test_p04_the_hash_of_the_file_goes_into_the_manifest`, `tests/stats/test_analysis.py::test_p04_the_result_carries_the_hash_of_the_preregistration_it_was_computed_under`. [Narrative, line 286](archive/regressions-narrative.md#L286)

**P05. Scoring and inference code are frozen by digest and a known-answer test.** Tests (20 in 2 files): `tests/stats/test_kat.py::test_p05_the_inference_code_gives_every_known_answer`, `tests/study/test_study_estimators.py::test_p05_a_study_estimator_registered_by_a_module_in_its_platforms_is_preregistered_and_analysed`. [Narrative, line 288](archive/regressions-narrative.md#L288)

**P06. One model table.** Tests (7 in 2 files): `tests/config/test_models.py::test_p06_every_name_resolves_to_exactly_one_entry`, `tests/study/test_study.py::test_p06_a_model_of_the_plan_the_table_lacks_is_refused_listing_the_table_with_the_closest_name`. [Narrative, line 290](archive/regressions-narrative.md#L290)

**P07. A replication package is not a code source.** Tests (30 in 4 files): `tests/test_provenance_history.py::test_parse_source_repos_rejects_malformed_pairs_naming_only_their_position`, `tests/test_sanitise.py::test_an_identifier_error_names_the_entry_by_number_never_its_token_or_replacement`. [Narrative, line 292](archive/regressions-narrative.md#L292)

## S. Statistics and cause coding

**S01. Float noise is snapped before rank tests.** Tests (3 in 1 file): `tests/stats/test_contrasts.py::test_s01_sums_in_a_different_order_snap_to_the_same_value`. [Narrative, line 296](archive/regressions-narrative.md#L296)

**S02. Holm keeps the declared family.** Tests (6 in 2 files): `tests/stats/test_contrasts.py::test_s02_a_missing_p_value_counts_as_one_and_keeps_the_family_size`, `tests/stats/test_analysis.py::test_s02_an_untestable_contrast_keeps_its_place_in_the_family`. [Narrative, line 298](archive/regressions-narrative.md#L298)

**S03. Degenerate contrasts are defined.** Tests (11 in 4 files): `tests/stats/test_contrasts.py::test_s03_all_zero_differences_give_p_one`, `tests/stats/test_estimators.py::test_s03_zero_differences_are_dropped_and_counted`. [Narrative, line 300](archive/regressions-narrative.md#L300)

**S04. The cluster bootstrap resamples clusters once for all models.** Tests (3 in 2 files): `tests/stats/test_contrasts.py::test_s04_one_resample_of_the_clusters_is_shared_by_all_models`, `tests/stats/test_estimators.py::test_s04_each_model_interval_comes_from_the_same_resamples_as_the_overall_one`. [Narrative, line 302](archive/regressions-narrative.md#L302)

**S05. An undefined resample is NaN and never supports the hypothesis.** Tests (11 in 4 files): `tests/stats/test_contrasts.py::test_s05_s01_a_study_with_an_infinite_value_goes_through_the_scalar_wilcoxon_p`, `tests/stats/test_rows.py::test_s05_s01_an_outcome_that_is_not_a_finite_number_or_none_is_refused_naming_the_run_and_the_outcome`. [Narrative, line 304](archive/regressions-narrative.md#L304)

**S06. Multiplicity levels are exact at the boundary.** Tests (17 in 6 files): `tests/stats/test_contrasts.py::test_s06_s09_the_p_values_of_many_studies_are_the_wilcoxon_p_of_each_one`, `tests/stats/test_estimators.py::test_s06_s09_the_registered_p_values_are_the_estimators_own_under_its_parameters`. [Narrative, line 306](archive/regressions-narrative.md#L306)

**S07. Kappa reports when it is undefined.** Tests (6 in 1 file): `tests/coding/test_kappa.py::test_s07_identical_single_code_ratings_give_nan`. [Narrative, line 308](archive/regressions-narrative.md#L308)

**S08. Blind coding sheets cannot leak the condition.** Tests: none yet. [Narrative, line 310](archive/regressions-narrative.md#L310)

**S09. The power simulator is independent of the pipeline it checks.** Tests (10 in 3 files): `tests/stats/test_independence.py::test_s09_the_simulator_imports_numpy_and_the_row_shape_only`, `tests/stats/test_sim.py::test_s09_the_true_contrast_is_the_plain_difference_of_the_stated_parameters`. [Narrative, line 312](archive/regressions-narrative.md#L312)

**S10. A treatment attempt never silently leaves its own contrast.** Tests (32 in 6 files): `tests/stats/test_analysis.py::test_s10_a_confirmatory_contrast_that_loses_a_pair_to_a_treatment_attempts_none_is_refused`, `tests/stats/test_pairing.py::test_s10_a_treatment_attempt_left_none_is_counted_as_such_whatever_became_of_its_partner`. [Narrative, line 314](archive/regressions-narrative.md#L314)

**S11. A contrast with no usable pair is untestable, never a null result.** Tests (7 in 3 files): `tests/stats/test_analysis.py::test_s11_a_contrast_with_no_usable_pair_is_untestable_whatever_the_cause`, `tests/test_report.py::test_s11_an_untestable_contrast_shows_the_causes_of_its_missing_pairs_in_its_own_row`. [Narrative, line 316](archive/regressions-narrative.md#L316)

**S12. A preregistration makes no confirmatory claim only by saying so.** Tests (18 in 3 files): `tests/stats/test_exploratory_only.py::test_s12_exploratory_only_loads_with_no_family`, `tests/test_report.py::test_s12_the_summary_says_plainly_that_no_confirmatory_claim_is_made`. [Narrative, line 318](archive/regressions-narrative.md#L318)

**S13. A ratio outcome sums every run, a zero sum is declared, never a number, and its cells are never independent units.** Tests (90 in 6 files): `tests/stats/test_analysis.py::test_s13_a_ratio_contrast_runs_through_the_analysis_with_its_estimand_on_the_log_scale`, `tests/stats/test_ratio.py::test_s13_a_cluster_is_the_log_of_the_ratio_of_the_arms_ratios_of_sums`. [Narrative, line 320](archive/regressions-narrative.md#L320)

**S14. A run lost to None is counted in the arm that lost it, and a one-arm rate is descriptive.** Tests (27 in 6 files): `tests/stats/test_onearm.py::test_s14_a_rate_is_aggregated_to_clusters_as_contrasts_are`, `tests/test_report.py::test_s14_each_contrast_shows_each_arms_finish_rate_and_its_runs_lost_by_cause`. [Narrative, line 322](archive/regressions-narrative.md#L322)

**S15. Equivalence claims made together are decided together, and only when reachable.** Tests (36 in 7 files): `tests/stats/test_analysis.py::test_s15_holm_over_the_tost_p_values_decides_equivalent_not_each_interval_alone`, `tests/stats/test_contrasts.py::test_s15_the_tost_p_is_the_larger_of_the_two_one_sided_t_tests_by_hand`. [Narrative, line 324](archive/regressions-narrative.md#L324)

**S16. A smallest effect of interest is judged on the scale of the estimate, after Holm, and only an estimate of the claimed sign meets it.** Tests (36 in 5 files): `tests/stats/test_smallest.py::test_s16_the_hand_derived_constant_is_the_normal_quantile_it_names`, `tests/test_report.py::test_s16_each_declaring_contrast_has_a_row_with_its_estimate_and_interval_against_its_smallest_effect`. [Narrative, line 326](archive/regressions-narrative.md#L326)

**S17. Each preregistered Holm family is adjusted on its own, never merged with another.** Tests (44 in 6 files): `tests/stats/test_holm_families.py::test_s17_named_families_load_in_declared_order_and_their_union_is_the_confirmatory_set`, `tests/test_report.py::test_s17_each_named_family_has_a_table_of_its_own_members_with_their_holm_p_within_it`. [Narrative, line 328](archive/regressions-narrative.md#L328)

**S18. A declared equivalence family is adjusted over its own claims, wherever their significance tests are.** Tests (28 in 4 files): `tests/stats/test_equivalence_families.py::test_s18_twelve_claims_across_four_holm_families_are_one_family_whose_first_step_is_alpha_over_12`, `tests/test_report.py::test_s18_the_report_gives_each_declared_equivalence_family_its_claims_and_its_tost_steps`. [Narrative, line 330](archive/regressions-narrative.md#L330)

**S19. A preregistration declares the sensitivity reruns it expects, and an analysis runs exactly those.** Tests (12 in 2 files): `tests/stats/test_sensitivity_reruns.py::test_s19_the_reruns_are_named_as_the_core_runs_them`, `tests/study/test_mountguard_pipeline.py::test_s19_an_analysis_that_runs_exactly_the_declared_reruns_goes_through_and_analysis_json_names_them`. [Narrative, line 332](archive/regressions-narrative.md#L332)

**S20. A run whose code reached for the read-log channel is reported and left out of a rerun, and a batch the scan did not check is unchanged.** Tests (11 in 5 files): `tests/test_guards_readlog.py::test_s20_a_run_whose_code_touched_the_channel_is_left_out_of_the_combined_rerun`, `tests/readlog/test_readlog_sensitivity.py::test_a_batch_whose_records_carry_no_read_log_instrument_is_not_checked`. [Narrative, line 334](archive/regressions-narrative.md#L334)

**S21. A preregistration with no contrast is accepted only when it says it makes no claim and declares one-arm estimates.** Tests (12 in 2 files): `tests/stats/test_descriptives_only.py::test_s21_a_descriptives_only_preregistration_loads`, `tests/e2e/test_descriptives_only_study.py::test_s21_analysis_json_has_no_contrast_and_holds_each_estimate`. [Narrative, line 336](archive/regressions-narrative.md#L336)

## O. Platform (Onedata)

**O01. Transfer status is not evidence of placement.** Tests (38 in 12 files): `tests/onedata/placement/test_reset_25.py::test_o01_a_directory_eviction_that_evicted_nothing_is_scheduled_again_and_judged_by_the_block_map`, `tests/onedata/placement/test_provision.py::test_o01_a_replication_reported_completed_with_zero_blocks_is_not_placed`. [Narrative, line 340](archive/regressions-narrative.md#L340)

**O02. Replication moves whole files.** Tests (11 in 3 files): `tests/onedata/placement/test_ranges.py::test_o02_a_range_placement_issues_range_reads_and_never_a_transfer_job`, `tests/onedata/placement/test_spaces_placement.py::test_o02_a_range_placement_lists_each_directory_once_whatever_the_number_of_files`. [Narrative, line 342](archive/regressions-narrative.md#L342)

**O03. Provider discovery returns every provider of the space.** Tests (19 in 6 files): `tests/onedata/test_federation.py::test_o03_discovery_returns_every_provider_of_the_space`, `tests/onedata/sandbox/test_sandbox.py::test_o03_the_gate_serves_the_zone_and_the_pinned_local_provider_only`. [Narrative, line 344](archive/regressions-narrative.md#L344)

**O04. Health checks take the expected providers from configuration.** Tests (21 in 3 files): `tests/onedata/test_health.py::test_o04_the_declared_provider_alone_is_healthy`, `tests/onedata/placement/test_spaces_review.py::test_o04_the_health_token_reaches_only_the_spaces_the_data_path_reaches`. [Narrative, line 346](archive/regressions-narrative.md#L346)

**O05. The data path is read-only, enforced fail-closed.** Tests (197 in 29 files): `tests/onedata/sandbox/test_gate.py::test_o05_an_allowed_read_reaches_the_upstream_with_the_gates_run_attribution`, `tests/onedata/sandbox/test_sandbox.py::test_o05_the_agent_is_read_only_with_no_capability_and_no_new_privilege`. [Narrative, line 348](archive/regressions-narrative.md#L348)

**O06. Token lifetimes follow the run.** Tests (25 in 7 files): `tests/onedata/test_tokens.py::test_o06_no_call_ever_revokes_a_token_and_a_token_ends_with_its_lifetime`, `tests/campaign/test_config.py::test_o06_without_a_ceiling_a_runs_whole_time_is_three_times_its_cap_as_before`. [Narrative, line 350](archive/regressions-narrative.md#L350)

**O07. Eventual consistency is waited out, with bounds.** Tests (37 in 9 files): `tests/onedata/placement/test_provision.py::test_o07_a_transfer_the_provider_does_not_show_yet_is_waited_for`, `tests/onedata/placement/test_consistency.py::test_o07_convergence_needs_two_consecutive_matching_polls`. [Narrative, line 352](archive/regressions-narrative.md#L352)

**O08. A probe that fails is recorded as failed, never guessed.** Tests (91 in 19 files): `tests/onedata/placement/test_probe_on_demand.py::test_o08_the_lower_bound_is_gained_less_the_transfer_bytes_into_the_provider`, `tests/onedata/placement/test_probe_transfers.py::test_o08_a_transfer_the_agent_started_through_the_tool_plane_is_recorded`. [Narrative, line 354](archive/regressions-narrative.md#L354)

**O09. Mutations are scoped.** Tests (100 in 16 files): `tests/onedata/placement/test_client_data.py::test_o09_a_range_read_of_a_file_in_another_space_sends_nothing_but_the_gates_reads`, `tests/onedata/test_client.py::test_o09_a_caller_cannot_assert_the_name_of_the_space_it_mutates`. [Narrative, line 356](archive/regressions-narrative.md#L356)

**O10. Destructive operations need explicit sanction.** Tests (6 in 1 file): `tests/onedata/test_faults.py::test_o10_the_platform_registers_a_treatable_outage_and_an_untreatable_injector_failure`. [Narrative, line 358](archive/regressions-narrative.md#L358)

**O11. Faults and fixtures are cleared in `finally`, and clearing is verified.** Tests (310 in 31 files): `tests/onedata/test_fault_drain.py::test_o11_session_drain_s_is_a_number_of_at_least_zero_and_zero_declares_no_drain`, `tests/onedata/test_reset_exclusive.py::test_o11_a_campaign_runs_shared_admission_holds_the_reset_lock_shared_and_lets_it_go`. [Narrative, line 360](archive/regressions-narrative.md#L360)

**O12. Federation names live in configuration only.** Tests (61 in 21 files): `tests/onedata/test_config.py::test_o12_a_good_file_loads_with_every_name_from_the_file`, `tests/onedata/test_messages.py::test_o12_the_scan_finds_a_configured_value_and_ignores_the_config_file_and_ordinary_words`. [Narrative, line 362](archive/regressions-narrative.md#L362)

**O13. Sandbox images are pinned by resolved id.** Tests (4 in 2 files): `tests/onedata/sandbox/test_sandbox.py::test_o13_a_moved_tag_refuses_the_start_before_anything_is_created`, `tests/onedata/sandbox/test_settings.py::test_o13_an_image_must_be_pinned_by_an_id_not_a_tag`. [Narrative, line 364](archive/regressions-narrative.md#L364)

**O14. Each sandbox gets its own small network from a dedicated pool.** Tests (9 in 3 files): `tests/onedata/sandbox/test_netpool.py::test_o14_sixteen_concurrent_creates_get_disjoint_networks`, `tests/onedata/sandbox/test_settings.py::test_o14_a_pool_that_is_not_a_strict_network_fails_at_load`. [Narrative, line 366](archive/regressions-narrative.md#L366)

**O15. FUSE teardown is ordered.** Tests (28 in 5 files): `tests/onedata/sandbox/test_teardown.py::test_o15_the_teardown_order_is_readers_then_unmount_then_sidecar_then_agent`, `tests/onedata/sandbox/test_sandbox.py::test_a_failure_while_starting_stops_everything_that_was_started_in_order`. [Narrative, line 368](archive/regressions-narrative.md#L368)

**O16. The data gate makes no errors of its own and marks cut transfers.** Tests (14 in 6 files): `tests/onedata/sandbox/test_gate.py::test_o16_concurrent_reads_give_no_gate_origin_5xx`, `tests/onedata/sandbox/test_support_modules.py::test_o16_the_summary_counts_a_policy_refusal_apart_from_an_error`. [Narrative, line 370](archive/regressions-narrative.md#L370)

**O17. Kill causes come from the kernel, never the exit code.** Tests (51 in 7 files): `tests/onedata/sandbox/test_killcause.py::test_o17_the_counters_of_the_cell_name_the_containers_own_limit`, `tests/onedata/sandbox/apptainer/test_infra_readings.py::test_o17_a_healthy_rest_run_has_dockers_shape_and_no_death_before_or_after_its_collection`. [Narrative, line 372](archive/regressions-narrative.md#L372)

**O18. Errors the agent caused are not platform errors.** Tests (12 in 3 files): `tests/onedata/sandbox/test_oneclient_log.py::test_o18_enoent_erofs_and_eisdir_on_a_client_log_line_are_not_sidecar_errors`, `tests/onedata/sandbox/test_infra_readings.py::test_o18_mount_errors_is_the_sidecar_summary_of_the_same_read_with_the_token_redacted`. [Narrative, line 374](archive/regressions-narrative.md#L374)

**O19. Collecting a run's output never follows or keeps a link.** Tests (24 in 1 file): `tests/onedata/sandbox/test_copyout.py::test_o19_a_symbolic_link_to_a_host_file_is_refused_and_named_by_its_path_never_its_target`. [Narrative, line 376](archive/regressions-narrative.md#L376)

**O20. A read-only input is read-only in the agent's container and named by its hash in the record.** Tests (18 in 3 files): `tests/onedata/sandbox/test_inputs.py::test_o20_the_input_is_copied_and_mounted_read_only_from_the_copy_and_its_hash_is_recorded`, `tests/onedata/sandbox/test_provider.py::test_o20_launch_hands_a_read_only_input_to_the_runs_sandbox_and_its_record`. [Narrative, line 378](archive/regressions-narrative.md#L378)

**O21. A complete listing of an unchanging directory is complete or refused, never a part taken for the whole.** Tests (25 in 6 files): `tests/onedata/sandbox/test_gate_listing.py::test_o21_a_complete_listing_merges_every_page_in_the_servers_order_and_a_paged_one_does_not`, `tests/onedata/sandbox/test_gatepolicy.py::test_o21_a_listing_in_the_complete_mode_is_merged_and_one_in_the_paged_mode_is_not`. [Narrative, line 380](archive/regressions-narrative.md#L380)

**O22. The bytes a run's agent read through its data path are counted, and unknown is never zero.** Tests (30 in 4 files): `tests/onedata/sandbox/test_served.py::test_o22_the_bytes_served_add_up_each_answer_by_what_its_body_was`, `tests/onedata/sandbox/test_settings.py::test_o22_the_caps_of_the_tables_of_the_bytes_served_are_declared_and_default_to_1000_1000_and_64`. [Narrative, line 382](archive/regressions-narrative.md#L382)

**O23. The published client works on a REST data path with a placeholder token, and no token the agent sends reaches the platform.** Tests (18 in 6 files): `tests/onedata/sandbox/test_sandbox.py::test_o23_a_rest_agent_holds_the_placeholder_as_its_token_and_the_gate_the_runs`, `tests/onedata/sandbox/test_gate.py::test_o23_a_request_with_a_folded_header_line_is_refused_and_nothing_reaches_the_upstream`. [Narrative, line 384](archive/regressions-narrative.md#L384)

**O24. A harness step before the agent's loop is kept apart from the agent's evidence.** Tests (15 in 2 files): `tests/onedata/sandbox/test_run_start.py::test_o24_a_harness_step_runs_as_the_agent_and_is_recorded_apart_from_the_agents_cells`, `tests/onedata/sandbox/test_gate_listing.py::test_o24_through_a_real_gate_the_count_takes_only_the_answers_after_its_run_start_mark`. [Narrative, line 386](archive/regressions-narrative.md#L386)

**O25. A large file moves in bounded chunks, resumes where it stopped, and counts as moved only when its hash matches.** Tests (63 in 7 files): `tests/onedata/placement/test_tar_members.py::test_o25_a_slices_chunks_are_its_bytes_at_its_own_offsets`, `tests/onedata/placement/test_large_files.py::test_o25_a_large_file_goes_in_a_chunk_at_a_time_and_is_never_read_whole`. [Narrative, line 388](archive/regressions-narrative.md#L388)

**O26. A listing without its last-page marker is refused, never taken as complete.** Tests (18 in 2 files): `tests/onedata/placement/test_listing_marker.py::test_o26_a_children_page_without_a_boolean_last_page_marker_is_refused_not_taken_as_the_end`, `tests/deploy/test_fedcontent_listing.py::test_o26_the_baseline_writer_lists_a_directory_to_its_last_page_and_never_past_it`. [Narrative, line 390](archive/regressions-narrative.md#L390)

**O27. Data that arrives during a run arrives on its schedule, verified, every file id recorded, and the dataset's baseline comes back without losing what the study keeps.** Tests (52 in 3 files): `tests/onedata/placement/test_ingest.py::test_o27_files_arrive_on_their_schedule_and_not_before`, `tests/onedata/placement/test_ingest_bind.py::test_o27_the_plan_that_made_a_snapshot_binds_to_it`. [Narrative, line 392](archive/regressions-narrative.md#L392)

**O28. A provider is taken down only on sanction and only to be measured, is restored in `finally` and shown restored, and what the outage answered is recorded as it came.** Tests (77 in 5 files): `tests/onedata/placement/test_day0_outage.py::test_o28_the_provider_is_taken_down_seen_down_and_restored_and_nothing_is_left_down`, `tests/onedata/placement/test_day0_outage_agent.py::test_o28_the_mount_cell_reads_whole_files_names_an_errno_and_kills_a_read_that_blocks`. [Narrative, line 394](archive/regressions-narrative.md#L394)

**O29. A plumbing read that times out is tried again, boundedly and in the log; a measurement and a write never are.** Tests (101 in 5 files): `tests/onedata/test_read_retry.py::test_o29_the_plumbing_policy_is_three_attempts_with_pauses_of_two_and_five_seconds`, `tests/onedata/placement/test_read_retry_plumbing.py::test_o29_a_listing_page_that_times_out_is_asked_again_after_two_seconds_and_counted`. [Narrative, line 396](archive/regressions-narrative.md#L396)

**O30. The data gate starts on the deployment it is given, and reaches the federation by the names its certificates hold.** Tests (17 in 6 files): `tests/onedata/sandbox/test_containers.py::test_o03_with_a_federation_network_the_gate_starts_on_it_and_dials_the_zone_and_provider_by_their_names`, `tests/onedata/sandbox/test_sandbox.py::test_o05_the_gates_tls_keys_are_given_to_its_user_read_only_as_its_token_file_is`. [Narrative, line 398](archive/regressions-narrative.md#L398)

**O31. One campaign interleaves conditions of different tool-server rights, each run on a slot whose user holds its condition's.** Tests (31 in 3 files): `tests/onedata/test_config_condition_rights.py::test_o31_a_write_tool_without_its_write_right_is_refused_naming_the_tool_and_the_right`, `tests/onedata/sandbox/test_lease_groups.py::test_o31_one_campaign_runs_a_read_only_and_a_writing_condition_interleaved_each_on_a_slot_of_its_rights`. [Narrative, line 400](archive/regressions-narrative.md#L400)

**O32. A reader of a run's transfers reads the run's window of the ended listing, newest first, never the space's whole history, and fails closed when the order it rests on does not hold.** Tests (84 in 13 files): `tests/onedata/test_transferorder.py::test_o32_an_order_violation_across_the_stopping_pages_boundary_fails_closed`, `tests/onedata/placement/test_reset_history.py::test_o32_a_job_in_the_margin_below_the_window_is_not_counted_and_says_older_jobs_exist`. [Narrative, line 402](archive/regressions-narrative.md#L402)

**O33. The reset removes the run's own QoS requirements, found without a read per file where it can be, and shows their files settled and quiet after the eviction.** Tests (59 in 8 files): `tests/onedata/placement/test_reset_quiet.py::test_o33_a_quiet_reset_records_both_stages_and_their_seconds`, `tests/onedata/placement/test_reset_qos.py::test_o33_the_runs_requirements_are_removed_and_the_baselines_kept`. [Narrative, line 404](archive/regressions-narrative.md#L404)

**O34. A cell's deadline holds even when a process of the cell outlives its kill, and such a cell is never the agent's outcome, but for the restored mount of O97.** Tests (55 in 5 files): `tests/onedata/sandbox/test_cell_deadline_bounds.py::test_o34_a_slow_daemon_cannot_stretch_a_grace_past_its_seconds`, `tests/onedata/sandbox/test_cell_deadline.py::test_o34_a_cell_whose_processes_end_at_the_kill_is_killed_at_its_deadline_and_nothing_more`. [Narrative, line 406](archive/regressions-narrative.md#L406)

**O35. Every provider link a run can fetch through, between any two providers that share a space, is shown to transfer before any run, after a restore, and again while the campaign runs, or nothing runs.** Tests (402 in 31 files): `tests/onedata/test_fault_heal.py::test_o35_the_heal_is_off_by_default_and_its_bounds_default_to_the_designed_ones`, `tests/onedata/test_fault_gate_heal.py::test_o35_a_stuck_pair_at_the_health_check_is_healed_by_all_links_and_the_gate_then_opens`. [Narrative, line 408](archive/regressions-narrative.md#L408)

**O36. The mount's I/O mode is declared and never left to oneclient's own detection, which hangs the first read of a second space on one storage.** Tests (46 in 7 files): `tests/onedata/sandbox/test_containers.py::test_o36_the_default_world_mounts_with_proxied_io`, `tests/onedata/sandbox/test_settings.py::test_o36_a_mount_that_does_not_declare_its_io_mode_is_refused_naming_both_choices_and_why`. [Narrative, line 410](archive/regressions-narrative.md#L410)

**O37. A REST read says what the platform answered, and never takes a whole file, a mismatched range or an empty answer for the bytes asked for.** Tests (8 in 4 files): `tests/onedata/placement/test_client_data.py::test_o35_a_range_read_reports_the_status_and_the_range_it_was_answered_with`, `tests/onedata/placement/test_large_files.py::test_o35_a_streamed_read_reports_each_range_it_was_answered_with`. [Narrative, line 412](archive/regressions-narrative.md#L412)

**O38. A platform built without slots and a journal takes no lease, mints as the fixed data-path user and never as a slot's, and refuses what needs a slot, naming what is missing.** Tests (6 in 1 file): `tests/onedata/sandbox/test_provider_leaseless.py::test_o38_a_leaseless_platform_gives_no_run_a_lease_group`. [Narrative, line 414](archive/regressions-narrative.md#L414)

**O39. A harness step ended by the sandbox's own bound says so, and a step that exits 137 by itself is not a timeout.** Tests (7 in 2 files): `tests/onedata/sandbox/test_cell_bound.py::test_o39_a_harness_step_the_containers_timeout_killed_is_timed_out_and_names_that_bound`, `tests/live/test_sandbox.py::test_o39_a_harness_step_the_containers_timeout_killed_is_timed_out_and_a_step_that_kills_itself_is_not`. [Narrative, line 416](archive/regressions-narrative.md#L416)

**O40. A direct mount reads the storage it declares, from the sidecar alone, and is handed out only once its start shows direct I/O in effect.** Tests (57 in 7 files): `tests/onedata/sandbox/test_settings_direct.py::test_o40_a_direct_mount_reads_its_storage_mapping_and_check_file`, `tests/deploy/test_measure_direct_vs_proxy.py::test_o40_each_round_runs_both_modes_from_the_same_state_and_alternates_which_goes_first`. [Narrative, line 418](archive/regressions-narrative.md#L418)

**O41. A space provisioned by storage import holds exactly its dataset, is checked like an uploaded copy, and is never written where its storage is read-only.** Tests (37 in 7 files): `tests/onedata/placement/test_storage_import.py::test_o41_a_trees_manifest_lists_every_file_with_its_size_and_hash_and_every_directory`, `tests/live/test_storage_import.py::test_o41_the_owner_supports_the_imported_space_on_a_read_only_auto_import_that_does_not_rescan`. [Narrative, line 420](archive/regressions-narrative.md#L420)

**O42. A teardown ends within its deadline, whatever the host does, and says how it ended.** Tests (5 in 2 files): `tests/onedata/sandbox/test_teardown_deadline.py::test_o42_a_teardown_past_its_deadline_is_cut_with_what_it_left_and_the_run_is_infrastructure`, `tests/onedata/sandbox/test_hostops_output.py::test_o42_a_command_whose_descendant_holds_its_pipes_past_the_time_is_a_timeout_and_never_a_success`. [Narrative, line 422](archive/regressions-narrative.md#L422)

**O43. What is kept of a cell's stdout and stderr is capped, and the cut is recorded.** Tests (9 in 2 files): `tests/onedata/sandbox/test_cell_output.py::test_o43_the_model_is_told_what_the_sandbox_cut_and_the_record_flags_the_source_limit`, `tests/onedata/sandbox/test_hostops_output.py::test_o43_memory_stays_flat_however_much_a_command_writes`. [Narrative, line 424](archive/regressions-narrative.md#L424)

**O44. A file that is still arriving shows its final size from the start and holds only what was written, its baseline comes back whole without being removed, and no write of content truncates.** Tests (70 in 11 files): `tests/onedata/placement/test_ingest_preallocated_safety.py::test_o44_a_damaged_or_missing_staged_copy_of_any_file_refuses_the_start_before_anything_is_removed`, `tests/onedata/placement/test_ingest_preallocated.py::test_o44_the_namespace_shows_the_file_at_its_final_size_from_the_start_with_only_its_prefix_held`. [Narrative, line 426](archive/regressions-narrative.md#L426)

**O45. A preallocated ingest's mark names its attempt: a start it holds back costs no attempt, and a mark no live attempt owns is unhealthy at once.** Tests (16 in 3 files): `tests/onedata/placement/test_ingest_health.py::test_o45_a_mark_names_the_attempt_that_wrote_it_and_this_process_outside_one`, `tests/onedata/placement/test_ingest_hold.py::test_o45_a_start_on_a_held_baseline_is_held_back_as_a_hold_that_costs_no_attempt`. [Narrative, line 428](archive/regressions-narrative.md#L428)

**O46. The reset reads the occupancy only once every eviction's change can show in it, so the quiet check is never held to a figure that still counts evicted bytes, and judges it by each file's block map, never by the directory-statistics counter alone.** Tests (70 in 10 files): `tests/onedata/placement/test_reset_occupancy_files.py::test_o46_a_counter_stale_high_while_every_file_is_empty_passes_with_the_event`, `tests/onedata/placement/test_reset_occupancy_lag.py::test_o46_a_growth_before_t_is_not_hidden_by_an_evictions_drop_that_had_not_shown`. [Narrative, line 430](archive/regressions-narrative.md#L430)

**O47. A large HTTP body is freed when its exchange is used, never at the next full collection, and no 3xx answer is taken for a result.** Tests (46 in 3 files): `tests/onedata/placement/test_http_bodies.py::test_o47_an_upload_leaves_no_request_or_answer_alive_without_a_collection`, `tests/onedata/placement/test_http_redirects.py::test_o47_a_3xx_answer_to_a_read_is_an_error_that_names_the_status_and_is_not_retried`. [Narrative, line 432](archive/regressions-narrative.md#L432)

**O48. A tool outside a campaign holds the federation's shared admission, so no outage can overlap it, and the hold is recorded.** Tests (43 in 2 files): `tests/onedata/test_shared_admission.py::test_o48_an_outage_run_cannot_take_the_federation_while_a_tool_holds_it`, `tests/onedata/test_shared_admission_drain.py::test_o48_a_tool_waits_for_the_session_drain_an_outage_run_left`. [Narrative, line 434](archive/regressions-narrative.md#L434)

**O49. A mount run's record carries the declared and the effective I/O mode, and a run that did not run in the declared mode, or whose log cannot say, is refused and never scored as the declared mode.** Tests (27 in 2 files): `tests/onedata/sandbox/test_iomode.py::test_o49_a_proxy_run_whose_start_lines_force_proxy_agrees_with_its_declared_proxy`, `tests/onedata/sandbox/test_sandbox_direct.py::test_o49_a_direct_run_records_both_modes_agreeing_through_the_instrument`. [Narrative, line 436](archive/regressions-narrative.md#L436)

**O50. A check of the probe space leaves out exactly the files the link check writes, and tells a pair's current probe from its leftovers.** Tests (25 in 1 file): `tests/onedata/placement/test_link_entries.py::test_o50_generation_zero_alone_is_the_current_probe`. [Narrative, line 438](archive/regressions-narrative.md#L438)

**O51. A reset waits for what can still change, once: a space with nothing to cancel settles its transfers on two observations, several spaces share each wait and work at once, and the eviction waits for no job the reset saw end.** Tests (49 in 10 files): `tests/onedata/placement/test_reset_shortcut.py::test_o51_the_shortcut_rereads_only_the_held_files_and_those_a_transfer_touched`, `tests/onedata/placement/test_reset_plan.py::test_o46_one_listing_gives_the_files_and_each_files_holdings_at_every_provider_that_can_hold`. [Narrative, line 440](archive/regressions-narrative.md#L440)

**O52. A run whose network could not be restricted is checked for egress, and a missing or damaged egress log is never read as clean.** Tests (39 in 12 files): `tests/deploy/test_hpc_run_evidence.py::test_an_item_whose_evidence_file_is_missing_fails_the_run`, `tests/deploy/test_hpc_run_steps.py::test_a_token_in_any_scanned_file_fails_the_run_and_is_counted_never_printed`. [Narrative, line 442](archive/regressions-narrative.md#L442)

**O53. A federation's Couchbase on HPC never runs without this launch's administrator.** Tests (15 in 2 files): `tests/deploy/test_hpc_couchbase_guard.py::test_o53_the_guard_passes_when_this_launchs_administrator_answers_and_an_anonymous_request_is_refused`, `tests/deploy/test_hpc_credentials.py::test_o53_a_generated_password_is_24_random_alphanumerics`. [Narrative, line 444](archive/regressions-narrative.md#L444)

**O54. Every mount's oneclient writes each log line as it is logged, so the collection finds a proxy mount's start lines as it finds a direct mount's.** Tests (5 in 3 files): `tests/onedata/sandbox/test_containers.py::test_o54_the_command_refuses_a_second_log_switch_in_either_mode`, `tests/onedata/sandbox/test_oneclient_args.py::test_o54_the_log_buffering_switch_is_the_cores_own_in_every_io_mode`. [Narrative, line 446](archive/regressions-narrative.md#L446)

**O55. A cell's exec is known to have run its program whole and ended, or it raises naming why: never exit 0 with no output.** Tests (28 in 6 files): `tests/onedata/sandbox/test_hostops_marks.py::test_o55_a_marker_line_is_taken_out_of_the_output_and_its_payload_handed_back`, `tests/onedata/sandbox/test_cell_incomplete.py::test_o55_a_program_the_containers_stdin_never_got_raises_and_is_never_run`. [Narrative, line 448](archive/regressions-narrative.md#L448)

**O56. On an HPC batch node the agent's cell holds no token, every exec is checked whole, the harness keeps its bounds, its egress is logged, and its teardown leaves nothing.** Tests (173 in 21 files): `tests/onedata/sandbox/apptainer/test_node_no_pidfd.py::test_o56_without_pidfd_open_a_helper_the_node_spawned_is_signalled_while_it_is_its_unreaped_child`, `tests/onedata/sandbox/apptainer/test_runs.py::test_a_run_writes_its_record_naming_its_lease_its_owner_and_its_helpers`. [Narrative, line 450](archive/regressions-narrative.md#L450)

**O57. An HPC federation's held job is what was asked or is cancelled, every step runs exact behind an allowlist on the job's own nodes, and down finds and stops everything up placed, cancelling only that job.** Tests (423 in 31 files): `tests/deploy/test_hpc_fed_updown.py::test_up_places_the_zone_and_each_provider_on_its_own_node_in_the_layouts_order`, `tests/deploy/test_hpc_fed_sandbox.py::test_the_agents_node_has_its_own_shape_and_the_service_nodes_keep_theirs`. [Narrative, line 452](archive/regressions-narrative.md#L452)

**O58. An outage and a heal on an HPC federation keep the Compose federation's journal, restore, settle and fail-closed rules, and an unconfirmed stop or start is never read as done.** Tests (371 in 24 files): `tests/deploy/test_hpc_control.py::test_o58_the_four_verbs_are_stop_start_status_exec`, `tests/deploy/test_hpc_keep.py::test_o58_a_kept_stop_ends_the_service_and_removes_nothing`. [Narrative, line 454](archive/regressions-narrative.md#L454)

**O59. A tree several federations import is read-only for every one of them, and nothing a federation does writes to it.** Tests (158 in 11 files): `tests/deploy/test_hpc_shared_import.py::test_o59_an_import_argument_is_a_space_and_the_path_of_its_tree`, `tests/deploy/test_federation_import_shared.py::test_o59_a_shared_import_declares_its_manifest_and_whether_the_mount_reads_it_directly`. [Narrative, line 456](archive/regressions-narrative.md#L456)

**O60. A mount run on an HPC node, where the agent shares oneclient's uid, is guarded and reported, and a missing or damaged guard log or an unproven isolation is never read as clean.** Tests (34 in 14 files): `tests/onedata/sandbox/apptainer/test_hostmount.py::test_oneclient_reads_the_token_from_a_private_file_that_is_gone_when_start_returns`, `tests/onedata/sandbox/test_mountwatch.py::test_a_run_that_never_touches_the_token_reads_clean`. [Narrative, line 458](archive/regressions-narrative.md#L458)

**O61. On a node whose loopback other users share, the data gate serves only a peer of its own uid, and the cell's connects to port 443 reach the gate and nothing else of the cell's is touched.** Tests (44 in 3 files): `tests/onedata/sandbox/test_gatepeer.py::test_a_peer_of_our_own_uid_is_served_by_the_kernels_tables`, `tests/onedata/sandbox/test_gate_peer_owner.py::test_with_the_flag_off_the_gate_has_no_check_and_serves_as_before`. [Narrative, line 460](archive/regressions-narrative.md#L460)

**O62. A shard step killed outright resumes from its last good snapshot, consistent and verified, and the spend the kill took out of its store is counted once.** Tests (60 in 6 files): `tests/campaign/test_lost_spend.py::test_o62_what_the_copy_lacks_of_its_own_journal_is_lost`, `tests/campaign/test_out_snapshot.py::test_o62_a_snapshot_restores_the_store_and_runs_with_directories_under_the_new_out`. [Narrative, line 462](archive/regressions-narrative.md#L462)

**O63. The HPC path from `up` to `down` holds together: the agent's sandbox is declared by the pilot's template and pinned from `site.env`, the shard step makes its work root and carries its federation's platform file, and no step's directory is left on a node or lost.** Tests (529 in 35 files): `tests/deploy/test_hpc_shard_pass_env.py::test_o63_a_declared_name_is_pinned_on_every_line_with_its_value_and_nothing_else_changes`, `tests/deploy/test_hpc_shards_root_evidence.py::test_the_root_archive_holds_exactly_the_evidence_allow_list`. [Narrative, line 464](archive/regressions-narrative.md#L464)

**O64. A test selection run on the HPC allocation tests the shipped commit, in a step of an allocation of ours behind the environment allowlist, writes only to the node's tmpfs, and comes back checked; nothing the runner does reaches another job.** Tests (33 in 3 files): `tests/deploy/test_hpc_tests_alloc.py::test_o64_a_submit_asks_for_a_bounded_unrequeued_sleeping_job_with_the_account_off_the_command_line`, `tests/deploy/test_hpc_tests_run.py::test_o64_a_selection_runs_at_the_commit_in_an_exact_step_and_its_results_come_back`. [Narrative, line 466](archive/regressions-narrative.md#L466)

**O65. A mount run on an HPC node runs the oneclient the Compose sidecar runs, from a pinned bundle on the image's own loader with no RPATH of the image and no cache of the node consulted, and the campaign fingerprint and the sandbox's metadata name it.** Tests (31 in 6 files): `tests/onedata/sandbox/test_oneclient_build.py::test_o65_the_build_id_is_read_through_any_reader_as_it_is_from_a_file`, `tests/deploy/test_hpc_oneclient_bundle.py::test_the_closure_follows_runpath_origin_and_absolute_links_inside_the_image`. [Narrative, line 468](archive/regressions-narrative.md#L468)

**O66. Every reset, full or shortcut, holds the federation's reset lock exclusively for its whole run, or refuses at its bound: none runs beside another holder.** Tests (20 in 1 file): `tests/onedata/placement/test_reset_hold.py::test_o66_no_reset_starts_while_another_process_holds_a_shared_admission`. [Narrative, line 470](archive/regressions-narrative.md#L470)

**O67. An ingest lists each directory once, as its space's sole writer, and ends with the space's listing equal to its manifest.** Tests (23 in 2 files): `tests/onedata/placement/test_bulk_ingest.py::test_o67_an_ingest_without_the_federation_held_alone_is_refused_before_anything_is_sent`, `tests/onedata/placement/test_upload_listings.py::test_o67_the_same_files_and_actions_with_the_cache_as_without_it`. [Narrative, line 472](archive/regressions-narrative.md#L472)

**O68. A fleet's federations are each brought up in a process of its own, refused past the operator's maximum and the quota before anything is made, given shards of one campaign only when their platform fingerprints agree, and taken down only where the fleet's own up made them.** Tests (102 in 5 files): `tests/deploy/test_hpc_fleet_ramp.py::test_o68_the_agents_job_is_submitted_to_start_after_the_services_job`, `tests/deploy/test_hpc_fleet.py::test_o68_up_brings_n_federations_up_each_its_own_root_state_file_and_held_job`. [Narrative, line 474](archive/regressions-narrative.md#L474)

**O69. On an HPC node the agent's REST cell sees the names its layout declares, on 443, never a node's name or its port.** Tests (17 in 3 files): `tests/onedata/sandbox/apptainer/test_declared_names.py::test_o69_the_cell_is_given_the_declared_names_on_the_loopback_and_never_a_url_s_host_or_port`, `tests/onedata/sandbox/apptainer/test_settings.py::test_o69_the_federation_table_gives_this_backend_the_names_its_gate_serves_and_no_network`. [Narrative, line 476](archive/regressions-narrative.md#L476)

**O70. On an HPC batch node the harness keeps a cell's cpus, pids and open-file limit and the gate's memory limit as far as an unprivileged user can, and every run's record says which readings were shown.** Tests (63 in 4 files): `tests/onedata/sandbox/apptainer/test_limits.py::test_o70_a_run_over_its_pids_limit_has_its_processes_killed_as_a_pids_limit`, `tests/onedata/sandbox/apptainer/test_limits_cells.py::test_o70_every_cell_command_starts_under_prlimit_and_taskset`. [Narrative, line 478](archive/regressions-narrative.md#L478)

**O71. A write past the Apptainer cell's /work size can be refused with ENOSPC, as on Docker, behind a setting the start proves.** Tests (76 in 9 files): `tests/onedata/sandbox/apptainer/test_workdisk.py::test_o71_every_cell_binds_a_directory_of_an_ext3_image_of_the_work_disk_size_at_work`, `tests/onedata/sandbox/apptainer/test_workproof.py::test_o71_the_first_start_on_a_node_fills_and_keeps_its_proof_owner_only_where_no_cell_binds`. [Narrative, line 480](archive/regressions-narrative.md#L480)

**O72. A cell's processes end with it on both backends, so the code tool's "State does not carry between calls" holds, and a memory kill ends the cell, not the run, unless the cell cannot be isolated.** Tests (55 in 11 files): `tests/onedata/sandbox/test_pid_reuse.py::test_o72_the_sweep_never_signals_a_pid_another_process_took_since_the_listing`, `tests/onedata/sandbox/test_killhelper.py::test_o72_a_pidfd_is_opened_first_and_held_while_the_process_is_checked_and_signalled`. [Narrative, line 482](archive/regressions-narrative.md#L482)

**O73. On an HPC federation every Onedata service registers and is reached by the name its layout declares, so no node's name, address or public port reaches the agent.** Tests (193 in 21 files): `tests/onedata/sandbox/apptainer/test_scan_own_node.py::test_o73_an_fqdn_gives_its_one_label_form_and_a_one_label_name_only_itself`, `tests/deploy/test_hpc_declared_names.py::test_o73_up_writes_the_address_map_into_the_root_private_before_any_service_starts`. [Narrative, line 484](archive/regressions-narrative.md#L484)

**O74. A federation records what it rendered as hashes alone, and a shard step runs only against the render its plan expects.** Tests (83 in 4 files): `tests/deploy/test_hpc_render_identity.py::test_o74_up_writes_the_record_0600_with_exactly_the_declared_keys_and_nothing_of_the_site`, `tests/deploy/test_hpc_artifacts_tree.py::test_o74_the_digest_is_the_sha256_of_the_canonical_listing_sorted_by_the_paths_bytes`. [Narrative, line 486](archive/regressions-narrative.md#L486)

**O75. A run with no mount is not applicable for the mount guard: it stays in the mount guard's rerun and in the rerun of every guard, is counted and shown as not applicable, and is still judged by the other guards; a mount run without its snapshot stays unknown and is left out.** Tests (23 in 9 files): `tests/mountguard/test_mountguard_sensitivity.py::test_a_rest_run_is_not_applicable_and_stays_in_the_mount_guards_rerun`, `tests/mountguard/test_mountguard_flags.py::test_a_run_whose_record_says_it_had_no_mount_is_not_applicable_and_stays_in_the_rerun`. [Narrative, line 488](archive/regressions-narrative.md#L488)

**O76. The rerun of the guards together covers every guard that checked the batch, the process-visibility check included, and leaves a run out only for a guard that applies to it.** Tests (5 in 3 files): `tests/test_report_mountguard.py::test_o76_the_section_of_three_guards_is_named_for_all_of_them_and_counts_each_alone_and_several`, `tests/study/test_mountguard_pipeline.py::test_o76_a_study_checked_by_all_three_guards_reruns_without_the_runs_any_of_them_leaves_out`. [Narrative, line 490](archive/regressions-narrative.md#L490)

**O79. The HPC render always carries a complete `[placement]`: the template's declared holder and the core's default for every other setting, so every reader reads one file and none supplies a default of its own.** Tests (21 in 1 file): `tests/deploy/test_hpc_fed_placement.py::test_o79_every_shipped_hpc_template_declares_the_holder_of_its_placement`. [Narrative, line 492](archive/regressions-narrative.md#L492)

**O80. A failure an earlier attempt left in the fault journal charges no run that meets it.** Tests (13 in 1 file): `tests/onedata/test_fault_owner.py::test_o80_an_injection_line_names_the_attempt_that_made_it_and_outside_one_only_the_process`. [Narrative, line 494](archive/regressions-narrative.md#L494)

**O81. A launch-time or check-time git read never writes the clone it reads.** Tests (9 in 3 files): `tests/onedata/test_pin.py::test_o81_the_launch_check_does_not_write_the_checkout_it_checks`, `tests/provenance/test_git_env.py::test_o81_git_env_keeps_the_environment_and_asks_for_no_optional_locks`. [Narrative, line 496](archive/regressions-narrative.md#L496)

**O82. A health check can be told which attempt it judges.** Tests (16 in 2 files): `tests/campaign/test_healthgate_context.py::test_o82_a_context_names_the_run_the_attempt_and_the_phase_and_cannot_change`, `tests/campaign/test_health_context_attempt.py::test_o82_the_runner_names_each_attempt_to_the_checks_that_judge_it`. [Narrative, line 498](archive/regressions-narrative.md#L498)

**O83. A layout's slot users are provisioned the same on Compose and on HPC, an existing one is verified and never changed, and a platform template's slots and tool server are checked against the layout, so the tool server of a federation brought up on HPC starts as on Compose, from the study's own artifacts.** Tests (48 in 4 files): `tests/deploy/test_hpc_fed_slots.py::test_o83_every_slot_user_is_mapped_to_the_jobs_uid_on_a_providers_storage_like_a_fixed_user`, `tests/deploy/test_federation_slots_render.py::test_o83_the_platform_file_holds_the_slots_and_tool_server_the_template_declares_and_the_core_loads_it`. [Narrative, line 500](archive/regressions-narrative.md#L500)

**O84. The tool server is told to read no `.env` file and starts in an empty private directory, so nothing it is configured with comes from a file the launch does not name.** Tests (35 in 7 files): `tests/onedata/test_toolserver_dotenv.py::test_o84_the_servers_environment_says_no_dotenv_on_both_platforms`, `tests/onedata/test_toolpaths.py::test_o84_a_command_with_a_directory_that_is_not_absolute_is_relative`. [Narrative, line 502](archive/regressions-narrative.md#L502)

**O85. The data gate never reuses an upstream connection after a request that carried a body, and sends nothing twice.** Tests (19 in 3 files): `tests/onedata/sandbox/test_gate_read_timeout.py::test_o85_the_default_is_the_constant_the_gate_always_had`, `tests/onedata/sandbox/test_gate_no_reuse_after_body.py::test_o85_the_request_after_the_largest_relayed_body_is_not_stalled_and_goes_on_a_new_connection`. [Narrative, line 504](archive/regressions-narrative.md#L504)

**O86. The federation's own services are observed over a window, the same on both backends: a restart is explained only by the injector's journal (and, on HPC, by the launches and recorded stops), an unreadable read is unknown and never healthy, and every call only reads.** Tests (121 in 6 files): `tests/onedata/test_fedwatch.py::test_o86_a_stable_window_has_no_restart_and_every_service_live_at_both_ends`, `tests/onedata/sandbox/test_fedwindow.py::test_o86_a_run_on_a_stable_federation_carries_a_stable_window`. [Narrative, line 506](archive/regressions-narrative.md#L506)

**O87. The content check reads through the provider a study names, so the local provider keeps the blocks it had, and every run records its node's OS release, glibc and kernel, refusing for none of them.** Tests (35 in 7 files): `tests/onedata/sandbox/apptainer/test_node_readings.py::test_o87_the_readings_carry_the_os_release_the_glibc_version_and_the_kernel_release`, `tests/onedata/placement/test_check_provider.py::test_o87_with_the_key_every_request_of_the_check_goes_to_the_named_provider_and_the_local_one_keeps_its_blocks`. [Narrative, line 508](archive/regressions-narrative.md#L508)

**O89. A run's infrastructure facts have one writer, on both backends, which merges and refuses to overwrite a key another feature owns.** Tests (24 in 4 files): `tests/onedata/sandbox/test_infrafacts.py::test_o89_a_run_has_no_facts_until_one_is_written_and_the_first_write_makes_the_table`, `tests/onedata/sandbox/apptainer/test_cell_facts_one_writer.py::test_o89_every_read_of_the_metadata_carries_both_facts_and_the_run_stores_neither`. [Narrative, line 510](archive/regressions-narrative.md#L510)

**O90. A study tells an outage run's own provider outage from a wider one by a structured reading of the platform check, never by its text, and a reading that cannot say never says yes.** Tests (107 in 4 files): `tests/onedata/test_health_reading.py::test_o90_the_target_down_in_one_of_four_spaces_reads_target_only`, `tests/onedata/test_health_text.py::test_o90_four_spaces_all_online_pass_with_the_count_text`. [Narrative, line 512](archive/regressions-narrative.md#L512)

**O91. A study's canonical scripts log every read they make to a collector the agent can neither read nor rewrite, and a read that was not recorded, or a record that was lost, never reads as fewer reads: the run's log is unknown.** Tests (178 in 19 files): `tests/onedata/sandbox/test_readlog_docker.py::test_o91_the_collector_container_is_the_gates_sibling_started_before_the_agent`, `tests/onedata/sandbox/apptainer/test_readlog.py::test_o91_every_cell_binds_the_socket_directory_and_the_client_read_only`. [Narrative, line 514](archive/regressions-narrative.md#L514)

**O92. A CA the core makes declares each extension once, so it is a trust anchor on any OpenSSL, the 1.1.1 of an EL8 HPC node included.** Tests (10 in 2 files): `tests/deploy/test_ca_extensions.py::test_o92_a_made_ca_has_each_extension_once_whatever_the_default_config_adds`, `tests/onedata/sandbox/test_ca_extensions.py::test_o92_a_made_ca_has_each_extension_once_whatever_the_default_config_adds`. [Narrative, line 516](archive/regressions-narrative.md#L516)

**O93. A job reaches the group's LLM fleet through one ssh hop that its step starts before the dispatcher and kills on every way out.** Tests (27 in 3 files): `tests/deploy/test_hpc_fleet_hop.py::test_f03_the_hop_runs_exactly_the_ssh_command_and_returns_once_its_port_accepts`, `tests/deploy/test_hpc_fleet_worker_launch.py::test_o93_a_worker_whose_hop_never_opens_ends_inside_the_launchs_longer_watch_and_is_no_launch`. [Narrative, line 518](archive/regressions-narrative.md#L518)

**O94. One template's federations at two sites' paths of the study's artifacts directory are one platform and one tree.** Tests (9 in 2 files): `tests/onedata/test_runsettings.py::test_o94_one_template_with_its_artifacts_at_two_sites_paths_gives_one_fingerprint`, `tests/deploy/test_hpc_artifacts_tree.py::test_o94_one_recipe_built_at_two_sites_paths_of_other_lengths_gives_one_digest`. [Narrative, line 520](archive/regressions-narrative.md#L520)

**O95. An install from a declared package index is reported in its own class and flags nothing; every other hit and every outside connection flag as before.** Tests (12 in 6 files): `tests/egress/test_egress_package_index.py::test_a_plain_install_from_the_default_index_is_a_package_index_hit_that_does_not_flag`, `tests/campaign/test_config.py::test_o95_egress_package_indexes_is_read_sorted_and_enters_the_caps_only_when_declared`. [Narrative, line 522](archive/regressions-narrative.md#L522)

**O96. A kept stop of an HPC provider keeps a process of ours beside its kept work directory until the restore's new step runs.** Tests (11 in 4 files): `tests/deploy/test_hpc_control_wiring.py::test_o96_a_kept_stop_launches_a_holder_on_the_providers_node_before_teardown_and_records_it`, `tests/deploy/test_hpc_late_steps.py::test_o96_a_kept_stops_holder_lingering_beside_the_service_is_never_taken_for_a_late_step`. [Narrative, line 524](archive/regressions-narrative.md#L524)

**O97. A cell whose process outlives its kill at the deadline is the agent's outcome only when its mount was aborted and restored and every survivor was blocked on what the study's own manipulation holds down; every other case stays infrastructure.** Tests (381 in 33 files): `tests/onedata/sandbox/apptainer/test_stuckread.py::test_o97_a_reader_blocked_on_a_data_file_is_found_by_its_descriptor`, `tests/onedata/sandbox/test_docker_restore.py::test_o97_the_restore_brings_the_mount_back_as_a_new_sidecar_on_a_new_device`. [Narrative, line 526](archive/regressions-narrative.md#L526)

**O98. An owner outage fails a space's reads over to a mirror only when a mirror's provider id sorts below the owner's, so that order is checked at `up` and before the stop, and an owner that would be asked first refuses the member and the injection.** Tests (154 in 12 files): `tests/onedata/test_failover.py::test_o98_a_failover_holder_whose_id_sorts_below_the_owners_is_asked_first_and_the_order_passes`, `tests/deploy/test_hpc_baked_vanished.py::test_o98_the_defaults_give_a_compaction_time_to_finish_between_several_passes`. [Narrative, line 528](archive/regressions-narrative.md#L528)

**O99. A file the agent left outside its collected output is fetched one file at a time, after the collection and before the stop, with the collection's copy rules, and never by changing what the run left.** Tests (4 in 2 files): `tests/onedata/sandbox/test_fetch.py::test_a_file_under_tmp_is_copied_from_the_frozen_container_with_its_bytes_and_hash_recorded`, `tests/onedata/sandbox/apptainer/test_fetch.py::test_a_file_under_tmp_or_under_work_outside_the_output_is_copied_with_its_hash_recorded`. [Narrative, line 530](archive/regressions-narrative.md#L530)

## K. Replication packages

**K01. A check with no input fails.** Tests (9 in 4 files): `tests/package/test_build.py::test_k01_a_hash_file_that_is_missing_or_names_nothing_private_refuses_the_build`, `tests/test_study_tokens.py::test_k01_a_file_of_plain_sha256_digests_is_refused_saying_how_to_generate_one`. [Narrative, line 535](archive/regressions-narrative.md#L535)

**K02. Canaries run before every build.** Tests: none yet. [Narrative, line 537](archive/regressions-narrative.md#L537)

**K03. The private name list never enters the repository or the output.** Tests (55 in 4 files): `tests/package/test_scan.py::test_k03_plain_text_is_found_as_before`, `tests/package/test_anonymise.py::test_k03_a_list_inside_the_study_or_the_output_is_refused`. [Narrative, line 539](archive/regressions-narrative.md#L539)

**K04. Anonymisation must not change numbers, model names or parseability.** Tests (4 in 1 file): `tests/package/test_anonymise.py::test_k04_a_term_that_would_change_a_number_or_a_model_name_is_refused`. [Narrative, line 541](archive/regressions-narrative.md#L541)

**K05. Findings never carry the matched value.** Tests (32 in 7 files): `tests/package/test_scan.py::test_k05_a_finding_says_it_is_a_private_name_and_gives_the_line_once`, `tests/provenance/test_redact.py::test_k05_a_label_that_holds_a_private_name_or_a_term_is_named_by_its_hash_and_remembered`. [Narrative, line 543](archive/regressions-narrative.md#L543)

**K06. Archives are deterministic.** Tests (6 in 4 files): `tests/package/test_archive.py::test_k06_two_writes_of_the_same_files_are_byte_identical_whatever_the_order_or_the_moment`, `tests/package/test_anonymised.py::test_k06_two_anonymised_builds_of_one_tree_are_byte_identical`. [Narrative, line 545](archive/regressions-narrative.md#L545)

**K07. `make check` regenerates every table from records and compares byte for byte.** Tests (6 in 5 files): `tests/package/test_build.py::test_k07_the_unpacked_package_of_the_example_passes_its_own_make_check`, `tests/campaign/test_export.py::test_k07_the_exports_kinds_come_from_the_study_never_from_what_this_process_imported`. [Narrative, line 547](archive/regressions-narrative.md#L547)

**K08. Shipped code parses on the oldest supported Python.** Tests (2 in 1 file): `tests/test_oldest_python.py::test_k08_the_distribution_and_the_linter_name_the_same_oldest_version`. [Narrative, line 549](archive/regressions-narrative.md#L549)

**K09. Temporary credential copies are removed.** Tests: none yet. [Narrative, line 551](archive/regressions-narrative.md#L551)

**K10. A package installs the environment it was checked under, offline.** Tests (24 in 3 files): `tests/package/test_wheels.py::test_k10_an_installed_distribution_is_packed_again_with_its_files_and_without_what_the_installer_added`, `tests/package/test_build.py::test_k10_the_package_records_the_checks_environment_and_vendors_one_pinned_wheel_per_distribution`. [Narrative, line 553](archive/regressions-narrative.md#L553)

**K11. An anonymised package holds no commit id and no source URL, and passes its own check.** Tests (26 in 3 files): `tests/package/test_anonymised.py::test_k11_no_commit_id_or_source_url_of_the_study_or_the_core_is_anywhere_in_the_package`, `tests/package/test_lockfile.py::test_k11_a_pypi_release_whose_bytes_the_lock_records_skips_the_token_list_and_package_json_lists_it`. [Narrative, line 555](archive/regressions-narrative.md#L555)

**K12. A package lists every included file no commit holds.** Tests (8 in 1 file): `tests/package/test_tracking.py::test_k12_a_study_committed_in_full_has_nothing_to_list_and_nothing_to_warn_about`. [Narrative, line 557](archive/regressions-narrative.md#L557)

**K13. A package never publishes where a model's key lives.** Tests (56 in 3 files): `tests/package/test_key_locations.py::test_k13_no_part_of_a_key_location_is_anywhere_in_the_package`, `tests/package/test_keycopies.py::test_k13_a_copy_of_the_key_file_behind_a_refused_stream_is_found_attested_or_not`. [Narrative, line 559](archive/regressions-narrative.md#L559)
