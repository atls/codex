from __future__ import annotations

from time import monotonic, sleep

from vector_prime.application.switch.helpers.transfer import (
    is_bound_replay,
    is_control_turn,
)
from vector_prime.application.handoff.types.state import ReadyTransfer

from vector_prime.application.submission.types.json import JsonValue

from vector_prime.application.switch.admission.types.result import (
    AllowedTool,
    DeniedTool,
    ToolAdmission,
)

from typing import Callable

from vector_prime.application.switch.admission.types.tools import TransferTools
from vector_prime.application.switch.types.audit import AuditWriter
from vector_prime.application.handoff.types.conversation import (
    NativeConversationFactory,
)
from vector_prime.application.assessment.types.cache import (
    ResultCache,
)
from vector_prime.application.switch.types.state import ProcessSnapshot
from vector_prime.application.switch.types.storage import TransferStateStore
from vector_prime.application.switch.admission.types.input import ToolAdmissionInput
from vector_prime.application.switch.admission.guards.continuation import (
    can_continue_failed_assessment,
)
from vector_prime.application.switch.admission.denial import (
    deny_replay_transfer,
    deny_unprepared_transfer,
)
from vector_prime.application.switch.admission.authorization import authorize_transfer
from vector_prime.application.handoff.types.clock import Clock
from vector_prime.application.switch.admission.recovery import (
    recover_unsubmitted_successor,
)


_LOCK_WAIT_SECONDS = 0.05
_LOCK_RETRY_SECONDS = 0.005


def _read_admission_state(
    event: ToolAdmissionInput, store: TransferStateStore
) -> ProcessSnapshot | None:
    deadline = monotonic() + _LOCK_WAIT_SECONDS
    while True:
        try:
            with store.transaction(
                event.thread_id,
                nonblocking=True,
                operation="pre_tool_use",
                turn_id=event.turn_id,
            ) as slot:
                return slot.load()
        except BlockingIOError:
            remaining = deadline - monotonic()
            if remaining <= 0:
                raise
            sleep(min(_LOCK_RETRY_SECONDS, remaining))
            if monotonic() >= deadline:
                raise


def guard_tool(
    event: ToolAdmissionInput,
    *,
    actions: TransferTools,
    audit: AuditWriter,
    recommendations: ResultCache,
    clock: Clock,
    conversation: NativeConversationFactory,
    store: TransferStateStore,
    working_directory: Callable[[], str],
    replay_context: str,
) -> ToolAdmission:
    thread_id = event.thread_id
    try:
        state = _read_admission_state(event, store)
    except BlockingIOError:
        state = store.snapshot(thread_id)
        details: dict[str, JsonValue] = {
            "hook_event": "PreToolUse",
            "state_phase": state["phase"] if state else "missing",
        }
        details.update(store.owner(thread_id))
        if can_continue_failed_assessment(event, state, actions=actions):
            audit(
                thread_id,
                event.turn_id,
                "auto_guard_lock_contention",
                details | {"reason_code": "assessment_failed_continue"},
            )
            return AllowedTool()
        if (
            state is not None
            and (not state.get("pending_assessment"))
            and (state["phase"] == "passed")
            and (state["source_turn_id"] == event.turn_id)
        ):
            audit(
                thread_id,
                event.turn_id,
                "auto_guard_lock_contention",
                details | {"reason_code": "passed_same_turn"},
            )
            return deny_unprepared_transfer(
                event,
                state,
                actions=actions,
                audit=audit,
                replay_context=replay_context,
            )
        if (
            state is not None
            and (not state.get("pending_assessment"))
            and (state["phase"] == "queued")
            and isinstance(event.turn_id, str)
            and is_bound_replay(state, event.turn_id)
        ):
            audit(
                thread_id,
                event.turn_id,
                "auto_guard_lock_contention",
                details | {"reason_code": "confirmed_replay_same_turn"},
            )
            return deny_replay_transfer(
                event,
                state,
                actions=actions,
                audit=audit,
                replay_context=replay_context,
            )
        audit(
            thread_id,
            event.turn_id,
            "auto_guard_block",
            details | {"reason_code": "state_lock_busy"},
        )
        return DeniedTool(
            "Model Fit: could not check tool admission because the state lock is busy."
        )
    pending = state.get("pending_assessment") if state is not None else None
    if state is not None and pending is not None:
        if can_continue_failed_assessment(event, state, actions=actions):
            return AllowedTool()
        if pending.turn_id == event.turn_id and actions.matches_assessment(event):
            return AllowedTool()
        if (
            state["phase"] in {"submitted", "passed"}
            and isinstance(event.turn_id, str)
            and (pending.turn_id != event.turn_id)
            and actions.matches_assessment(event)
        ):
            if recover_unsubmitted_successor(
                event,
                state,
                conversation=conversation,
                working_directory=working_directory,
                store=store,
                recommendations=recommendations,
                audit=audit,
            ):
                return AllowedTool()
        audit(
            thread_id,
            event.turn_id,
            "auto_guard_block",
            {
                "hook_event": "PreToolUse",
                "reason_code": "assessment_pending",
                "state_phase": state["phase"],
            },
        )
        return DeniedTool(
            "Model Fit: first run the technical assessment command for the accepted input. The original task has not yet been assessed."
        )
    if (
        state is not None
        and state["phase"] == "ready"
        and is_control_turn(state, event.turn_id)
        and actions.matches_assessment(event)
    ):
        return AllowedTool()
    replay_denial = deny_replay_transfer(
        event, state, actions=actions, audit=audit, replay_context=replay_context
    )
    if isinstance(replay_denial, DeniedTool):
        return replay_denial
    if (
        state is None
        or state["phase"] == "passed"
        or not is_control_turn(state, event.turn_id)
    ):
        return deny_unprepared_transfer(
            event, state, actions=actions, audit=audit, replay_context=replay_context
        )
    transfer = state.get("transfer")
    prepared = transfer.prepared if isinstance(transfer, ReadyTransfer) else None
    if prepared is not None and (
        actions.matches_profile_switch(event, prepared)
        or actions.matches_queue(event, prepared)
    ):
        return authorize_transfer(
            event,
            state,
            None,
            audit=audit,
            clock=clock,
            store=store,
        )
    if prepared is not None:
        bound = actions.bound_transfer_input(event, prepared)
        if bound is not None:
            return authorize_transfer(
                event,
                state,
                bound,
                audit=audit,
                clock=clock,
                store=store,
            )
    audit(
        thread_id,
        event.turn_id,
        "auto_guard_block",
        {
            "hook_event": "PreToolUse",
            "reason_code": "technical_turn_tool_denied",
            "state_phase": state["phase"],
        },
    )
    return DeniedTool(
        "Model Fit: this technical turn permits only a profile change and queueing the original request."
    )
