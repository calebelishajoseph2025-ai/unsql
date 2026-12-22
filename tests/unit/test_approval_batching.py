"""Tests for Packet 6.9: Approval batching for same-risk actions (INV-06, INV-07, D-94).

Covers:
- Batches up to 20 statements sharing:
  - same target (e.g. table, schema)
  - same risk class (e.g. bounded_write, structural_definition)
  - same connection context
  - same schema fingerprint
- Full display of all statements in batch (no opaque summary grant)
- Approved batch issues individual, non-fungible ApprovalRecords bound to fingerprints (INV-07)
- Negative control: Cannot batch destructive operations (DROP TABLE, TRUNCATE, unbounded delete)
- Negative control: Cannot batch privileged operations (GRANT, REVOKE, PRAGMA, ALTER USER)
- Negative control: Cannot batch heterogeneous targets or risk classes
- Negative control: Cannot exceed max batch size of 20 statements
"""

from __future__ import annotations

import time

import pytest

from unsql.domain.contracts import RiskClass
from unsql.policy.batching import (
    MAX_BATCH_SIZE,
    ApprovalBatcher,
    BatchApprovalError,
    BatchApprovalRequest,
    BatchApprovalResponse,
)
from unsql.policy.broker import ApprovalBroker, ApprovalRequest


def make_sample_request(
    step_num: int,
    *,
    risk_class: RiskClass = "bounded_write",
    target: str = "users",
    connection_id: str = "con_01ARZ3NDEKTSV4RRFFQ69G5FA1",
    schema_fingerprint: str = "0" * 64,
) -> ApprovalRequest:
    now = time.time()
    return ApprovalRequest(
        approval_id=f"app_01ARZ3NDEKTSV4RRFFQ69G5F{step_num:02d}",
        step_id=f"stp_01ARZ3NDEKTSV4RRFFQ69G5F{step_num:02d}",
        statement_fingerprint=f"stmt_fp_{step_num:04d}",
        parameter_digest=f"param_digest_{step_num:04d}",
        action_fingerprint=f"act_fp_{step_num:04d}",
        connection_id=connection_id,
        schema_fingerprint=schema_fingerprint,
        risk_class=risk_class,
        required_approval_type="simple",
        target_resources=[target],
        display_sql=f"INSERT INTO {target} VALUES ({step_num});",  # noqa: S608
        masked_parameters={"id": step_num},
        purpose=f"Insert row {step_num}",
        created_at=now,
        expires_at=now + 300.0,
    )


def test_batch_creation_success() -> None:
    """ApprovalBatcher groups up to 20 same-risk, same-target, same-connection statements."""
    batcher = ApprovalBatcher()
    requests = [make_sample_request(i) for i in range(5)]

    batch = batcher.create_batch(requests)
    assert isinstance(batch, BatchApprovalRequest)
    assert len(batch.requests) == 5
    assert batch.risk_class == "bounded_write"
    assert batch.target_resources == ["users"]
    assert batch.connection_id == "con_01ARZ3NDEKTSV4RRFFQ69G5FA1"

    # Full statement display: every statement is accessible in full (D-94)
    display_sqls = [r.display_sql for r in batch.requests]
    assert display_sqls == [f"INSERT INTO users VALUES ({i});" for i in range(5)]  # noqa: S608


@pytest.mark.invariant("INV-07", "positive")
def test_batch_approval_issues_individual_bound_records() -> None:
    """An approved batch creates distinct, non-fungible ApprovalRecords (INV-07, D-94)."""
    batcher = ApprovalBatcher()
    broker = ApprovalBroker()
    requests = [make_sample_request(i) for i in range(3)]

    batch = batcher.create_batch(requests)
    response = BatchApprovalResponse(approved=True, batch_id=batch.batch_id)

    records = batcher.process_batch_approval(batch, response, broker)
    assert len(records) == 3

    for i, rec in enumerate(records):
        assert rec.approved is True
        assert rec.approval_id == requests[i].approval_id
        assert rec.statement_fingerprint == requests[i].statement_fingerprint
        assert rec.action_fingerprint == requests[i].action_fingerprint

        # Individual verification succeeds with exact bindings
        assert broker.verify_approval(
            rec.approval_id,
            action_fingerprint=requests[i].action_fingerprint,
            connection_id=requests[i].connection_id,
            schema_fingerprint=requests[i].schema_fingerprint,
        )


def test_batch_rejection_marks_all_individual_records_rejected() -> None:
    """Rejection of a batch rejects all constituent statements."""
    batcher = ApprovalBatcher()
    broker = ApprovalBroker()
    requests = [make_sample_request(i) for i in range(3)]

    batch = batcher.create_batch(requests)
    response = BatchApprovalResponse(
        approved=False, batch_id=batch.batch_id, rejection_reason="Operator aborted batch"
    )

    records = batcher.process_batch_approval(batch, response, broker)
    assert len(records) == 3
    for rec in records:
        assert rec.approved is False


@pytest.mark.invariant("INV-07", "negative")
def test_negative_cannot_batch_more_than_max_size() -> None:
    """Negative control: Batch size cannot exceed MAX_BATCH_SIZE (20) (D-94)."""
    batcher = ApprovalBatcher()
    requests = [make_sample_request(i) for i in range(MAX_BATCH_SIZE + 1)]

    with pytest.raises(BatchApprovalError, match=f"cannot exceed {MAX_BATCH_SIZE}"):
        batcher.create_batch(requests)


@pytest.mark.invariant("INV-07", "negative")
def test_negative_cannot_batch_destructive_structural() -> None:
    """Negative control: Destructive operations can NEVER be batched (INV-07, D-94)."""
    batcher = ApprovalBatcher()
    req = make_sample_request(1, risk_class="destructive_structural")

    with pytest.raises(BatchApprovalError, match="destructive"):
        batcher.create_batch([req])


@pytest.mark.invariant("INV-07", "negative")
def test_negative_cannot_batch_privileged_operations() -> None:
    """Negative control: Privileged operations can NEVER be batched (INV-07, D-94)."""
    batcher = ApprovalBatcher()
    req = make_sample_request(1, risk_class="privileged")

    with pytest.raises(BatchApprovalError, match="privileged"):
        batcher.create_batch([req])


@pytest.mark.invariant("INV-06", "negative")
def test_negative_cannot_batch_heterogeneous_risk_classes() -> None:
    """Negative control: Heterogeneous risk classes cannot be batched together (D-94)."""
    batcher = ApprovalBatcher()
    req1 = make_sample_request(1, risk_class="bounded_write")
    req2 = make_sample_request(2, risk_class="structural")

    with pytest.raises(BatchApprovalError, match="risk class"):
        batcher.create_batch([req1, req2])


@pytest.mark.invariant("INV-06", "negative")
def test_negative_cannot_batch_heterogeneous_targets() -> None:
    """Negative control: Differing target resources cannot be batched together (D-94)."""
    batcher = ApprovalBatcher()
    req1 = make_sample_request(1, target="users")
    req2 = make_sample_request(2, target="orders")

    with pytest.raises(BatchApprovalError, match="target"):
        batcher.create_batch([req1, req2])


@pytest.mark.invariant("INV-06", "negative")
def test_negative_cannot_batch_different_connections() -> None:
    """Negative control: Different connections cannot be batched together (D-94)."""
    batcher = ApprovalBatcher()
    req1 = make_sample_request(1, connection_id="con_11111111111111111111111111")
    req2 = make_sample_request(2, connection_id="con_22222222222222222222222222")

    with pytest.raises(BatchApprovalError, match="connection"):
        batcher.create_batch([req1, req2])
