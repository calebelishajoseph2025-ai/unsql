# UNSQL Invariant Traceability Matrix

This document maps all 17 security invariants from `PROMPT.md` §2 to their primary owning phases, enforcing components, planned negative tests, and planned positive tests, fulfilling D-61, D-146, and Packet 0.7.

---

## Invariant Mapping Table

| Invariant ID | Title & Summary | Owning Phase | Enforcing Component | Planned Negative Test | Planned Positive Test |
|---|---|---:|---|---|---|
| `INV-01` | **The model never executes.** Model output is untrusted data. | 3 | `unsql.runtime.gateway` | `test_inv01_model_output_cannot_execute_directly` | `test_inv01_proposals_cross_gateway` |
| `INV-02` | **There is one execution gateway.** All callers cross same boundary. | 3 | `unsql.runtime.gateway` | `test_inv02_direct_adapter_call_without_ticket_fails` | `test_inv02_gateway_issues_execution_ticket` |
| `INV-03` | **Safety exists before AI writes execute.** Policy/audit before AI writes. | 3 | `unsql.policy.evaluator`, `unsql.events.audit_store` | `test_inv03_mutation_fails_if_audit_unwired` | `test_inv03_audit_intent_flushed_before_mutation` |
| `INV-04` | **Fail closed.** Unknown syntax, unparseable SQL, missing approvals block execution. | 3 | `unsql.sql.validator`, `unsql.policy.evaluator` | `test_inv04_unknown_syntax_fails_closed` | `test_inv04_supported_syntax_resolves` |
| `INV-05` | **Live grounding.** Relevant schema drift detected and revalidated before execution. | 3 | `unsql.sql.validator`, `unsql.engines.introspection` | `test_inv05_schema_drift_aborts_execution` | `test_inv05_matching_fingerprint_executes` |
| `INV-06` | **Policy is deterministic.** Model explanations cannot lower risk or grant permission. | 3 | `unsql.policy.evaluator` | `test_inv06_model_risk_claim_ignored` | `test_inv06_deterministic_ast_risk_rules` |
| `INV-07` | **Destructive operations always require fresh explicit approval.** No auto-approve. | 3 | `unsql.policy.broker` | `test_inv07_destructive_cannot_be_auto_approved` | `test_inv07_fresh_typed_approval_executes` |
| `INV-08` | **Database privileges are the final boundary.** Least privilege credentials. | 7 | `unsql.engines.postgres` | `test_inv08_readonly_db_role_blocks_write_even_if_policy_allows` | `test_inv08_rw_role_executes_approved` |
| `INV-09` | **Capabilities are explicit.** Unsupported features reported, never assumed. | 2 | `unsql.engines.sqlite` | `test_inv09_unsupported_capability_fails_closed` | `test_inv09_explicit_capability_matrix` |
| `INV-10` | **Audit precedes side effects.** Intent/decision fsynced before execution. | 1 | `unsql.events.audit_store` | `test_inv10_audit_sink_failure_blocks_side_effect` | `test_inv10_audit_chain_verified` |
| `INV-11` | **Verification uses observed state.** Success checks postconditions from DB. | 3 | `unsql.runtime.verification` | `test_inv11_unverified_mutation_reports_incomplete` | `test_inv11_observed_postcondition_succeeds` |
| `INV-12` | **Retries remain gated.** Repaired/regenerated SQL re-enters full policy path. | 6 | `unsql.runtime.repair` | `test_inv12_repair_cannot_broaden_scope_without_reapproval` | `test_inv12_repaired_sql_revalidates_and_reapproves` |
| `INV-13` | **Cancellation is bounded and honest.** Distinguishes requested, confirmed, unknown. | 2 | `unsql.engines.sqlite` | `test_inv13_cancelled_query_reports_confirmed_or_unknown` | `test_inv13_interrupt_stops_query` |
| `INV-14` | **No hidden fallback.** Never silently switches provider, model, mode, or connection. | 4 | `unsql.providers.registry` | `test_inv14_provider_error_does_not_switch_silently` | `test_inv14_explicit_provider_selection` |
| `INV-15` | **No secrets in prompts or logs.** Credentials and sensitive columns redacted. | 1 | `unsql.domain.redaction` | `test_inv15_credential_leak_prevented_in_prompts_and_logs` | `test_inv15_exact_value_scrubbing` |
| `INV-16` | **Analysis of procedural code is advisory and deny-only.** Containment via engine. | 17 | `unsql.sql.lexers` | `test_inv16_procedural_code_cannot_prove_safety` | `test_inv16_undeclared_write_rolls_back` |
| `INV-17` | **Compensating actions are new actions.** Undo, repair, replay re-enter gateway. | 19 | `unsql.workflow.undo` | `test_inv17_undo_requires_new_approval` | `test_inv17_undo_plan_passes_gateway` |
