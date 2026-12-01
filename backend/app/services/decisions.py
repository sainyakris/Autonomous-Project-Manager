from datetime import datetime, timedelta

from app.models.models import Decision, DecisionAction, DecisionStatus
from app.schemas.autonomy import Proposal
from app.services.rules import RULE_BLOCKED, RULE_OVERDUE, RULE_UNASSIGNED, Finding

# Which actions may even be proposed for each rule
ALLOWED_ACTIONS = {
    RULE_UNASSIGNED: {DecisionAction.ASSIGN, DecisionAction.ESCALATE},
    RULE_OVERDUE: {DecisionAction.EXTEND_DUE_DATE, DecisionAction.ESCALATE},
    RULE_BLOCKED: {DecisionAction.ESCALATE},  # blocked work always needs a human
}

# How far a rule + action pair deserves to be trusted, whatever the model says.
# Assigning an unowned task is routine; moving a deadline is a bigger call.
RULE_CERTAINTY = {
    (RULE_UNASSIGNED, DecisionAction.ASSIGN): 0.90,
    (RULE_OVERDUE, DecisionAction.EXTEND_DUE_DATE): 0.80,
}
DEFAULT_CERTAINTY = 0.40  # anything else is not auto-executable


def make_decision(
    project_id: str,
    finding: Finding,
    proposal: Proposal | None,
    team_ids: set[str],
    threshold: float,
    now: datetime,
) -> Decision:
    action = DecisionAction.ESCALATE
    params: dict = {}
    model_conf = 0.0
    reasoning = "The model gave no proposal for this finding."

    if proposal is not None:
        reasoning = proposal.reasoning
        model_conf = proposal.confidence
        proposed = DecisionAction(proposal.action)

        if proposed not in ALLOWED_ACTIONS[finding.rule]:
            reasoning = (
                f"Model proposed '{proposal.action}', which is not allowed for rule "
                f"'{finding.rule}'. Escalated. " + reasoning
            )
            model_conf = 0.0
        elif proposed == DecisionAction.ASSIGN:
            # The UUID allow-list: the model may only pick people on this project's team
            if proposal.assignee_id in team_ids:
                action = DecisionAction.ASSIGN
                params = {"assignee_id": proposal.assignee_id}
            else:
                reasoning = (
                    "Model proposed an assignee who is not on this project's team. "
                    "Escalated. " + reasoning
                )
                model_conf = 0.0
        elif proposed == DecisionAction.EXTEND_DUE_DATE:
            action = DecisionAction.EXTEND_DUE_DATE
            params = {"days": proposal.extend_days}
        # proposed == ESCALATE: nothing to do, a human takes it from here

    rule_certainty = RULE_CERTAINTY.get((finding.rule, action), DEFAULT_CERTAINTY)
    confidence = min(model_conf, rule_certainty)  # the model can't out-argue the rule
    auto = action != DecisionAction.ESCALATE and confidence >= threshold

    return Decision(
        project_id=project_id,
        task_id=finding.task_id,
        rule=finding.rule,
        action=action,
        status=DecisionStatus.EXECUTED if auto else DecisionStatus.ESCALATED,
        params=params,
        reasoning=reasoning,
        model_confidence=model_conf,
        rule_certainty=rule_certainty,
        confidence=confidence,
        threshold=threshold,
        resolved_at=now if auto else None,
    )


def apply_action(task, action: DecisionAction, params: dict, now: datetime) -> None:
    """Carry out an action on a task. ESCALATE changes nothing."""
    if action == DecisionAction.ASSIGN:
        task.assignee_id = params["assignee_id"]
    elif action == DecisionAction.EXTEND_DUE_DATE:
        task.due_date = now + timedelta(days=params["days"])