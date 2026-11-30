# JARVIS Phase 4: Test Matrix

Branch `dev/phase-4`. All tests are automated and use local fakes (FakeRunner, temp SQLite stores, in-memory keyring). No external account, network or real model call is involved. **Hardware and live-model validation is PENDING** (validation register, V4-xx).

Phase 4 files: 46 tests, all passing. Last broad targeted run (Phase 4 files plus policy, worker, killswitch, line-ending and registry-sync tests): **182 passed, 0 failed**.

| Area | Requirement | Test | Level |
|---|---|---|---|
| Roles (P4-01) | 7 built-ins are complete and never hold autonomy tools | `test_roles_modes::test_builtin_roles_are_complete_and_never_hold_autonomy_tools` | unit |
| | Custom role validation (bad id, never-grantable tools, MCP, level) | `test_custom_role_validation` | unit |
| | Creating a role is LVL3 (owner on the HUD) | `test_role_tool_create_needs_owner_approval` | unit |
| | An existing custom role cannot be silently replaced | `test_creating_an_existing_custom_role_is_refused` | unit |
| | Every allowed tool fits the role's level | `test_every_role_tool_fits_the_role_level` | unit |
| Enforcement (P4-02) | DENY outside the allowlist and above the level | `test_role_denies_tools_outside_allowlist_and_above_level` | unit |
| | Role comes from the task record and is immutable | `test_role_comes_from_the_task_record_and_cannot_be_changed` | unit |
| | Unknown role or failed lookup fails closed | `test_unknown_role_on_a_task_fails_closed`, `test_role_lookup_failure_fails_closed` | unit |
| | Planner and replanner only see the role's tools | `test_role_filters_the_planner_view`, `test_phase4_security_review::test_replan_declarations_are_filtered_by_task_role` | unit |
| | Role goal completes with an allowed tool | `e2e/test_role_scoped_goals::test_role_with_the_tool_completes` | e2e (real GoalRunner + worker + policy, fake model) |
| | Planner cannot pick a tool outside the role | `test_planner_cannot_use_a_tool_outside_the_role` | e2e |
| | Execution DENY even if a step slips past the planner | `test_execution_is_denied_even_if_a_step_slips_past_the_planner` | e2e |
| | Unknown role blocks before any model call | `test_unknown_role_blocks_before_anything_runs` | e2e |
| Modes (P4-03) | Default `personal` mode changes nothing | `test_default_mode_is_personal_and_unchanged` | unit |
| | Mode narrows the live tool list and policy | `test_mode_narrows_the_live_conversation` | unit |
| | Switch is LVL3 | `test_mode_switch_needs_owner_approval` | unit |
| | Delegated work keeps the mode it was created in | `test_delegated_work_keeps_the_owner_mode` | unit |
| | Unattended work cannot touch role / mode / team | `test_unattended_work_cannot_touch_roles_modes_or_team` | unit |
| Business (P4-04, P4-06) | No data: every section listed as missing, no zeros | `test_business_manager::test_report_with_no_data_lists_everything_as_missing` | unit |
| | Facts cite store and record ids | `test_report_facts_come_from_stored_records_with_sources` | unit |
| | Unified overdue view (6 sources) | `test_unified_overdue_view` | unit |
| | One capped digest per day | `test_deadline_monitor_sends_one_capped_digest_per_day` | unit |
| | Unreadable store is MISSING, not 0 | `test_unreadable_store_is_missing_not_zero` | unit |
| | Progress written inside a task is attributed to the agent | `test_progress_source_names_an_agent_inside_a_task` | unit |
| | Objective validation | `test_objective_validation` | unit |
| | Business Manager role reports but cannot spend | `test_business_manager_role_can_report_but_not_spend` | unit |
| | Read-only store opens with odd path characters | `test_phase4_security_review::test_store_opens_paths_with_special_characters_read_only` | unit |
| Goal trees (P4-05) | Invalid trees rejected (cycle, size, unknown role) | `test_goal_tree::test_validation_rejects_bad_trees` | unit |
| | Dependency order, completion | `test_dependency_order_and_completion` | unit |
| | ≤ 2 concurrent nodes, ≤ 3 open trees | `test_concurrency_is_bounded`, `test_active_tree_cap` | unit |
| | Failure or partial skips dependents; tree is not COMPLETED | `test_failed_dependency_skips_dependents_and_tree_is_not_completed`, `test_partial_dependency_also_skips` | unit |
| | Cancel stops running and pending nodes | `test_cancel_stops_running_and_pending` | unit |
| | Per-role runtime limit | `test_runtime_limit_cancels_a_stuck_node` | unit |
| | Blocked node closes immediately | `test_blocked_node_closes_immediately_and_tree_is_blocked` | unit |
| | Team tool is owner-only, reports honestly | `test_team_tool_is_owner_only_and_reports_honestly` | unit |
| | Delegation rate cap; junk ids are safe | `test_phase4_security_review::test_delegation_rate_limit`, `test_tree_ids_are_parsed_safely` | unit |
| | Templates are valid trees | `test_templates_are_valid_trees` | unit |

## Not covered by an automated test
- **Concurrent start / cancel races (review H1, H2).** Fixed with per-tree locks and compare-and-set claims. Verified with two threaded reproduction scripts during the review ("C started 1 times"; cancel no longer starts new nodes). These are not in the suite because they depend on timing.
- **Live behaviour:** model quality of role plans, the Live tool list after a mode switch (reconnect), deadline digest on the phone. See V4-xx.
