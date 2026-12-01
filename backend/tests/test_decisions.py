from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from app.models.models import DecisionAction, DecisionStatus
from app.schemas.autonomy import Proposal
from app.services.decisions import apply_action, make_decision
from app.services.rules import RULE_BLOCKED, RULE_OVERDUE, RULE_UNASSIGNED, Finding

NOW = datetime(2026, 6, 1, tzinfo=timezone.utc)
TEAM = {"u1", "u2"}


def proposal(**overrides):
    base = dict(finding_index=0, action="assign", assignee_id="u1", confidence=0.95, reasoning="r")
    base.update(overrides)
    return Proposal(**base)


def decide(rule, prop, threshold=0.75):
    return make_decision("p1", Finding(rule, "t1", "detail"), prop, TEAM, threshold, NOW)


def test_confident_assignment_executes():
    d = decide(RULE_UNASSIGNED, proposal())
    assert d.status == DecisionStatus.EXECUTED
    assert d.action == DecisionAction.ASSIGN
    assert d.params == {"assignee_id": "u1"}
    assert d.confidence == 0.9  # min(0.95 model, 0.90 rule)


def test_low_confidence_escalates_but_keeps_the_proposal():
    d = decide(RULE_UNASSIGNED, proposal(confidence=0.6))
    assert d.status == DecisionStatus.ESCALATED
    assert d.action == DecisionAction.ASSIGN          # a human can approve it as-is
    assert d.params == {"assignee_id": "u1"}


def test_assignee_outside_team_is_never_accepted():
    d = decide(RULE_UNASSIGNED, proposal(assignee_id="stranger", confidence=0.99))
    assert d.status == DecisionStatus.ESCALATED
    assert d.action == DecisionAction.ESCALATE
    assert d.params == {}
    assert d.confidence == 0.0


def test_model_cannot_exceed_rule_certainty():
    d = decide(RULE_UNASSIGNED, proposal(confidence=1.0))
    assert d.model_confidence == 1.0
    assert d.confidence == 0.9


def test_overdue_extension_respects_threshold():
    ok = decide(RULE_OVERDUE, proposal(action="extend_due_date", extend_days=3, assignee_id=None))
    assert ok.status == DecisionStatus.EXECUTED
    assert ok.confidence == 0.8 and ok.params == {"days": 3}

    unsure = decide(RULE_OVERDUE, proposal(action="extend_due_date", extend_days=3,
                                           assignee_id=None, confidence=0.7))
    assert unsure.status == DecisionStatus.ESCALATED


def test_blocked_work_always_escalates():
    d = decide(RULE_BLOCKED, proposal(action="escalate", assignee_id=None, confidence=0.99))
    assert d.status == DecisionStatus.ESCALATED


def test_action_not_allowed_for_rule_is_escalated():
    d = decide(RULE_BLOCKED, proposal(action="assign"))
    assert d.action == DecisionAction.ESCALATE
    assert d.status == DecisionStatus.ESCALATED


def test_missing_proposal_escalates():
    d = decide(RULE_UNASSIGNED, None)
    assert d.status == DecisionStatus.ESCALATED
    assert d.confidence == 0.0


def test_higher_threshold_escalates_more():
    assert decide(RULE_UNASSIGNED, proposal(), threshold=0.95).status == DecisionStatus.ESCALATED


def test_assign_proposal_requires_assignee():
    with pytest.raises(ValidationError):
        proposal(assignee_id=None)


def test_extension_counts_from_today():
    task = SimpleNamespace(assignee_id=None, due_date=NOW - timedelta(days=10))
    apply_action(task, DecisionAction.EXTEND_DUE_DATE, {"days": 3}, NOW)
    assert task.due_date == NOW + timedelta(days=3)