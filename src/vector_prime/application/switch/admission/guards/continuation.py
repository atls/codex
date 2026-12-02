from __future__ import annotations

from vector_prime.application.switch.helpers.transfer import is_bound_replay
from vector_prime.application.assessment.types.state import Failed

from vector_prime.application.switch.types.state import ProcessSnapshot

from vector_prime.application.switch.admission.types.tools import TransferTools
from vector_prime.application.switch.admission.types.input import ToolAdmissionInput


def is_admitted_submission(state: ProcessSnapshot | None, turn_id: str) -> bool:
    if state is None:
        return False
    if failed_assessment_allows_ordinary_work(state, turn_id):
        return True
    pending = state.get("pending_assessment")
    if pending is not None and pending.turn_id in (None, turn_id):
        return False
    if state["phase"] == "passed":
        return state["source_turn_id"] == turn_id
    return state["phase"] == "queued" and is_bound_replay(state, turn_id)


def can_continue_admitted_tool(
    event: ToolAdmissionInput,
    state: ProcessSnapshot | None,
    *,
    actions: TransferTools,
) -> bool:
    if can_continue_failed_assessment(event, state, actions=actions):
        return True
    if (
        state is None
        or state.get("pending_assessment")
        or (not isinstance(event.turn_id, str))
        or actions.matches_transfer(event)
        or actions.matches_assessment(event)
    ):
        return False
    if state["phase"] == "passed":
        return state["source_turn_id"] == event.turn_id
    if state["phase"] == "queued":
        return is_bound_replay(state, event.turn_id)
    return False


def can_continue_failed_assessment(
    event: ToolAdmissionInput,
    state: ProcessSnapshot | None,
    *,
    actions: TransferTools,
) -> bool:
    return (
        failed_assessment_allows_ordinary_work(state, event.turn_id)
        and not actions.matches_transfer(event)
        and not actions.matches_assessment(event)
    )


def failed_assessment_allows_ordinary_work(
    state: ProcessSnapshot | None, turn_id: str | None
) -> bool:
    if state is None or not turn_id:
        return False
    if state["phase"] not in {"submitted", "passed", "ready"}:
        return False
    pending = state.get("pending_assessment")
    return (
        pending is not None
        and pending.turn_id == turn_id
        and isinstance(pending.progress, Failed)
        and pending.failure_reason == "assessment_failed"
    )
