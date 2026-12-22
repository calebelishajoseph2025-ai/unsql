"""Approval batching for same-risk, same-scope operations (INV-06, INV-07, D-94).

Enforces:
- Up to 20 statements per batch (MAX_BATCH_SIZE = 20)
- All statements must share:
  - same target resources
  - same risk class (e.g. bounded_write, structural_definition)
  - same connection context
  - same schema fingerprint
- Full display of all statements in the batch (no opaque summary grant)
- Upon batch approval, generates individual cryptographically bound ApprovalRecords
  in the ApprovalBroker, each bound to that statement's unique fingerprints
- Strict prohibition against batching:
  - destructive operations (destructive_structural, destructive_data)
  - privileged operations (privileged)
  - unknown risk operations
  - unobserved procedures / writes
  - cross-target / heterogeneous operations
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any

from unsql.domain.contracts import RiskClass
from unsql.domain.errors import ErrorCode, PolicyError
from unsql.domain.ids import ApprovalID
from unsql.policy.broker import ApprovalBroker, ApprovalRecord, ApprovalRequest, ApprovalResponse

MAX_BATCH_SIZE: int = 20

# Risk classes permitted for batching (D-94)
ALLOWED_BATCH_RISK_CLASSES: set[RiskClass] = {
    "read",
    "bounded_write",
    "structural",
}

# Risk classes strictly prohibited from batching (INV-07, D-94)
PROHIBITED_BATCH_RISK_CLASSES: set[RiskClass] = {
    "destructive_structural",
    "privileged",
    "unknown",
}


class BatchApprovalError(PolicyError):
    """Raised when batch approval constraints are violated (INV-06, INV-07, D-94)."""

    def __init__(
        self,
        message: str,
        error_code: ErrorCode = ErrorCode.POLICY_DENIED,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message=message, error_code=error_code, details=details or {})


@dataclass(frozen=True)
class BatchApprovalRequest:
    """Approval request covering a batch of same-risk, same-scope operations (D-94)."""

    batch_id: str
    connection_id: str
    risk_class: RiskClass
    target_resources: list[str]
    schema_fingerprint: str
    requests: list[ApprovalRequest]
    created_at: float
    expires_at: float


@dataclass(frozen=True)
class BatchApprovalResponse:
    """Explicit human response to a BatchApprovalRequest (D-94)."""

    approved: bool
    batch_id: str
    typed_token: str | None = None
    rejection_reason: str | None = None


class ApprovalBatcher:
    """Creates and resolves batch approvals for same-risk, same-scope actions (D-94)."""

    @staticmethod
    def _validate_batch_safety(requests: list[ApprovalRequest]) -> None:
        """Validate batch bounds and prohibited risk classes (INV-07, D-94)."""
        if not requests:
            raise BatchApprovalError("Cannot create an empty approval batch.")

        if len(requests) > MAX_BATCH_SIZE:
            raise BatchApprovalError(
                f"Batch size {len(requests)} cannot exceed {MAX_BATCH_SIZE} statements (D-94)."
            )

        for req in requests:
            if (
                req.risk_class in PROHIBITED_BATCH_RISK_CLASSES
                or req.risk_class not in ALLOWED_BATCH_RISK_CLASSES
            ):
                raise BatchApprovalError(
                    f"Risk class '{req.risk_class}' is prohibited from batching (INV-07, D-94). "
                    "Destructive and privileged operations require individual explicit approval."
                )

    @staticmethod
    def _validate_batch_homogeneity(requests: list[ApprovalRequest]) -> None:
        """Validate that all requests in the batch share identical context (D-94)."""
        first = requests[0]

        for req in requests:
            if req.risk_class != first.risk_class:
                raise BatchApprovalError(
                    f"Cannot batch heterogeneous risk classes: "
                    f"'{first.risk_class}' vs '{req.risk_class}' (D-94)."
                )
            if req.connection_id != first.connection_id:
                raise BatchApprovalError(
                    f"Cannot batch heterogeneous connection contexts: "
                    f"'{first.connection_id}' vs '{req.connection_id}' (D-94)."
                )
            if req.schema_fingerprint != first.schema_fingerprint:
                raise BatchApprovalError(
                    "Cannot batch heterogeneous schema states (fingerprint mismatch) (D-94)."
                )

        if not first.target_resources:
            raise BatchApprovalError("Cannot batch requests with empty target resources.")

        first_targets = sorted(first.target_resources)
        for req in requests:
            if sorted(req.target_resources) != first_targets:
                raise BatchApprovalError(
                    f"Cannot batch requests with different target resources: "
                    f"{first.target_resources} vs {req.target_resources} (D-94)."
                )

    def create_batch(
        self,
        requests: list[ApprovalRequest],
        *,
        now: float | None = None,
    ) -> BatchApprovalRequest:
        """Create a BatchApprovalRequest from a list of ApprovalRequests."""
        self._validate_batch_safety(requests)
        self._validate_batch_homogeneity(requests)

        current_time = now if now is not None else time.time()
        first = requests[0]
        batch_id = f"bat_{ApprovalID.generate().value[4:]}"
        min_expires_at = min(r.expires_at for r in requests)

        return BatchApprovalRequest(
            batch_id=batch_id,
            connection_id=first.connection_id,
            risk_class=first.risk_class,
            target_resources=list(first.target_resources),
            schema_fingerprint=first.schema_fingerprint,
            requests=list(requests),
            created_at=current_time,
            expires_at=min_expires_at,
        )

    def process_batch_approval(
        self,
        batch_request: BatchApprovalRequest,
        response: BatchApprovalResponse,
        broker: ApprovalBroker,
        *,
        now: float | None = None,
    ) -> list[ApprovalRecord]:
        """Process batch approval response and generate individual ApprovalRecords (D-94)."""
        if response.batch_id != batch_request.batch_id:
            raise BatchApprovalError(
                f"Batch response ID '{response.batch_id}' does not match "
                f"request ID '{batch_request.batch_id}'."
            )

        records: list[ApprovalRecord] = []
        for req in batch_request.requests:
            ind_resp = ApprovalResponse(
                approved=response.approved,
                approval_id=req.approval_id,
                typed_token=response.typed_token,
                rejection_reason=response.rejection_reason,
            )
            rec = broker.submit_response(req, ind_resp, now=now)
            records.append(rec)

        return records
