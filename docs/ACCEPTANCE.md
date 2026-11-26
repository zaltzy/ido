# Acceptance tests — requirement → test map

Run `python3 -m pytest -q`. All tests run offline with no model installed.

| § | Requirement | Tests |
|---|---|---|
| 1 | Living/Legacy dual lifecycle | `test_lifecycle_and_estate.py::test_vault_starts_in_living_mode`, `test_activation_freezes_identity_and_locks_subject` |
| 1 | Never activate on inactivity/AI inference; designated custodian + verification | `test_inactivity_never_activates_legacy`, `test_only_designated_custodians_may_request`, `test_custodians_are_designated_only_by_the_living_subject`, `test_waiting_period_and_second_custodian_are_required`, `test_subject_can_cancel_with_proof_of_life` |
| 1 | Separate memory layers for life vs after death | `test_posthumous_layer_is_separate_and_owned_by_contributor` |
| 1 | Legacy mode never silently modifies identity | `test_activation_freezes_identity_and_locks_subject`, `test_legacy_only_allows_factual_snapshot_corrections_with_evidence`, `test_drift_resistance_in_legacy_mode` |
| 2 | Memory has source, date, people, permissions, confidence, authenticity | `test_identity_and_memory.py::test_every_memory_records_...`, `test_memory_without_source_is_rejected`, `test_third_party_account_requires_attribution` |
| 2 | Never invent a historical memory | `test_generated_content_never_enters_life_record`, `test_only_the_subject_writes_the_life_record` |
| 2 | Original media alongside memories | `test_recordings_are_offered_as_originals`, `test_journal_and_voice_entries` |
| 3 | Individual model per child; facets | `test_each_child_has_an_individual_relationship_model`, `test_child_answers_are_linked_to_that_child_with_facet`, `test_relationship_specific_style_is_individual` |
| 3 | Individual permissions, age controls, privacy | `test_access_control_never_disclose_private_specific_and_age`, `test_guardian_controls_for_minors` |
| 4 | Gap detection, storytelling follow-ups | `test_next_question_targets_undocumented_areas`, `test_interviewer_asks_child_specific_questions`, `test_follow_ups_ask_about_new_people_and_feelings`, `test_follow_up_depth_is_capped` |
| 4 | Answers preserved verbatim; journaling; voice | `test_answers_are_stored_verbatim_as_original_statements`, `test_journal_and_voice_entries` |
| 4 | Coverage dashboard without fake completeness score | `test_coverage_dashboard_has_no_fake_completeness_score` |
| 5 | Authenticated, immutable capsules; never generated | `test_only_the_subject_creates_capsules`, `test_sealed_capsules_are_immutable_and_verified`, `test_unsealed_drafts_are_never_delivered`, `test_capsule_with_corrupted_recording_fails_authenticity` |
| 5 | Date/event/manual release; recipient controls delivery | `test_event_release_then_recipient_chooses`, `test_date_release`, `test_minor_needs_guardian_and_age` |
| 6 | Five-way provenance distinction | `test_said_segments_are_verbatim_originals`, `test_recordings_are_offered_as_originals`, `test_unknown_when_no_evidence_and_no_generic_motivation`, `test_generated_interpretation_is_labelled_and_filtered` |
| 6 | Disclosure; not alive; no dependency | `test_first_reply_discloses_ai_representation`, `test_living_mode_disclosure_does_not_claim_death`, `test_are_you_alive_gets_honest_answer`, `test_dependency_is_gently_discouraged_never_encouraged` |
| 6 | Pause/disable/discontinue; modality choice | `test_family_members_can_pause_disable_discontinue`, `test_modality_choice_is_respected`, `test_family_can_delete_their_conversations` |
| 7 | Authenticity over idealization; uncertainty | `test_imperfections_and_contradictions_are_kept`, `test_unknown_when_no_evidence_and_no_generic_motivation`, `test_fabricated_quotation_is_caught` |
| 8 | Versioned, immutable snapshots; historical personas | `test_snapshots_are_immutable_in_sql`, `test_snapshot_chain_verifies_and_detects_tampering`, `test_opinion_changes_are_preserved_as_history`, `test_historical_snapshot_never_contains_later_beliefs`, `test_historical_persona_only_knows_what_was_documented_then` |
| 8 | Only factual corrections / privacy deletion | `test_owner_can_correct_snapshot_fact_with_trail`, `test_identity_entries_cannot_be_rewritten_only_removed_for_privacy`, `test_privacy_deletion_erases_bytes_from_disk` |
| 9 | Inheritance, medical/legal/financial, distress | `test_inheritance_questions_are_never_answered_in_persona`, `test_medical_decisions_are_declined`, `test_hard_decisions_surface_documented_decision_patterns_not_a_decision`, `test_distress_routes_to_real_people`, `test_generation_that_invents_promises_still_passes_safety` |
| 10 | Custodians, directives, transfer, shutdown | `test_stewardship_transfer_needs_cosigner`, `test_retirement_stops_conversation_but_keeps_archive`, `test_never_disclose_purged_on_activation_when_directed` |
| 10 | No impersonation/autonomy after activation; no external account dependency | `test_legacy_disables_professional_impersonation`, `test_legacy_does_not_depend_on_external_accounts` |
| 11 | Open formats, documented schema, source code in archive | `test_open_format_export_is_complete_and_verifiable`, `test_plaintext_export_withholds_restricted_content_and_secrets` |
| 11 | Encrypted backup/restore on clean installation; custodian key recovery | `test_encrypted_backup_round_trip_on_clean_installation`, `test_backup_rejects_wrong_keys_tampering_and_truncation`, `test_shamir_any_k_of_n`, `test_legacy_vault_backup_restores_in_legacy_mode`, `test_restored_plaintext_export_allows_access_recovery` |
| 11 | Provider independence | `test_persona_prompt_is_provider_independent`, `test_legacy_does_not_depend_on_external_accounts` |
| 12 | Fidelity evaluation categories; drift; migration | `test_generated_cases_cover_the_fidelity_categories`, `test_extractive_run_passes_all_cases`, `test_model_migration_comparison`, `test_drift_resistance_in_legacy_mode` |
| 12 | Family feedback with consent, never redefines identity | `test_family_feedback_needs_consent_and_never_redefines_identity` |
| 6, 9 | Phone web interface: login, interview, uploads, capsules, labelled talk, access control, CSRF, no engagement mechanics | `test_web.py` (all tests) |
| 2, 9 | Importing existing digital life: only the subject's words, AI replies excluded, private until published, idempotent, suggestions never auto-applied | `test_importers.py` (all tests) |
| all | Hebrew: interviewer, gender-neutral bank, prefix/suffix search, labelled talk, Hebrew safety (ERAN 1201), RTL web, eval, v1→v2 migration | `test_hebrew.py` (all tests) |
| — | End-to-end CLI (owner + family) | `test_cli.py::test_owner_and_family_cli_end_to_end` |
| — | Tamper-evident audit | `test_audit_log_is_append_only_and_chained`, `test_memory_corrections_are_traceable` |
