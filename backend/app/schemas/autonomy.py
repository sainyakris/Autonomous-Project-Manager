from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.models.models import DecisionAction, DecisionStatus

# ---------- what the LLM returns ----------


class Proposal(BaseModel):
    finding_index: int = Field(ge=0)
    action: Literal["assign", "extend_due_date", "escalate"]
    assignee_id: str | None = None
    extend_days: int | None = Field(default=None, ge=1, le=7)
    confidence: float = Field(ge=0.0, le=1.0)
    reasoning: str = Field(max_length=500)

    @model_validator(mode="after")
    def check_params(self) -> "Proposal":
        if self.action == "assign" and not self.assignee_id:
            raise ValueError("action 'assign' needs an assignee_id")
        if self.action == "extend_due_date" and self.extend_days is None:
            raise ValueError("action 'extend_due_date' needs extend_days")
        return self


class ProposalBatch(BaseModel):
    proposals: list[Proposal]


# ---------- what the API returns ----------


class DecisionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    task_id: str | None
    rule: str
    action: DecisionAction
    status: DecisionStatus
    params: dict
    reasoning: str
    model_confidence: float
    rule_certainty: float
    confidence: float
    threshold: float
    created_at: datetime
    resolved_at: datetime | None


class RunResult(BaseModel):
    findings: int
    executed: int
    escalated: int
    decisions: list[DecisionOut]