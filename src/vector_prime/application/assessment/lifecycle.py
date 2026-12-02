"""Own assessment registration, execution and evaluation progress."""

from __future__ import annotations

import json
from time import monotonic

from vector_prime.application.assessment.constraints.is_context_within_limit import (
    MAX_CONTEXT_CHARS,
)
from vector_prime.application.assessment.constraints.is_official_source import (
    is_official_source,
)
from vector_prime.application.assessment.constraints.is_task_inference_distinct import (
    is_task_inference_distinct,
)


from vector_prime.application.assessment.types.result import UnknownAssessment
from vector_prime.application.assessment.helpers.failure import evaluator_failure_name
from vector_prime.application.assessment.types.cache import ResultCache
from vector_prime.application.assessment.types.recommendation import (
    RecommendationRecord,
)
from vector_prime.application.assessment.guards.cache import (
    require_blocking_record,
)
from vector_prime.application.assessment.types.reassessment import Reassessment
from vector_prime.application.assessment.request import require_reassessment
from vector_prime.application.assessment.helpers.context import requirements_context
from vector_prime.application.submission.helpers.content import prompt_digest
from uuid import uuid4
from vector_prime.application.assessment.types.state import (
    PendingAssessment,
    Waiting,
    Running,
    Failed,
)
from dataclasses import replace
from vector_prime.application.submission.types.input import SubmissionInput


from vector_prime.application.submission.types.json import JsonValue
from vector_prime.application.submission.decoding import checked_object

from vector_prime.application.assessment.types.allocation import QualityAllocation
from vector_prime.application.assessment.types.catalog import ProfileCatalog
from vector_prime.application.assessment.types.profile import ActiveProfile
from vector_prime.application.assessment.types.decision import AssessmentDecision
from vector_prime.application.assessment.types.evaluator import AssessmentEvaluator
from vector_prime.application.assessment.types.request import ProfileAssessmentInput
from vector_prime.application.assessment.types.sources import AssessmentSources
from vector_prime.application.assessment.prompt import (
    allocation_prompt,
    assessment_prompt,
    direction_prompt,
)
from vector_prime.application.assessment.types.work_relation import WorkRelation
from vector_prime.application.assessment.guards.catalog import require_profiles
from vector_prime.application.assessment.helpers.diagnostics import (
    record_stage,
    record_user_choice,
    record_work_relation,
)
from vector_prime.application.assessment.decoding import (
    ALLOCATION_ADAPTER,
    DIRECTION_ADAPTER,
    decode_allocation,
    decode_direction,
    decode_evaluation,
    state_aware_schema,
)
from vector_prime.application.assessment.helpers.decision import empty_decision
from vector_prime.application.assessment.decision import validate
from vector_prime.application.assessment.request import validated_request


def assess(
    request: ProfileAssessmentInput,
    evaluator_model: str,
    evaluator_effort: str,
    timeout: int,
    source_bundle: tuple[str, ProfileCatalog] | None = None,
    diagnostics: dict[str, JsonValue] | None = None,
    *,
    source_reader: AssessmentSources,
    evaluator: AssessmentEvaluator,
) -> AssessmentDecision:
    task, active, context, prior = validated_request(request)
    if prior is not None:
        record_user_choice(diagnostics, request)
        if diagnostics is not None:
            diagnostics["decision_origin"] = "user_choice"
        return empty_decision(
            active,
            "keep",
            "The user already selected the active profile for the same work",
        )
    source_text, models = (
        source_bundle if source_bundle is not None else source_reader()
    )
    require_profiles(
        active,
        {"model": evaluator_model, "effort": evaluator_effort, "speed": None},
        models,
    )
    deadline = monotonic() + timeout
    if diagnostics is not None:
        diagnostics["source_bundle_sha256"] = prompt_digest(source_text)

    def evaluate(
        stage: str,
        packet: tuple[str, str],
        schema: dict[str, JsonValue],
        native_input: list[dict[str, JsonValue]] | None = None,
    ) -> object:
        started = monotonic()
        remaining = deadline - started
        observed: dict[str, JsonValue] = {}
        outcome = "failed"
        try:
            if remaining <= 0:
                raise TimeoutError("Model Fit assessment exhausted its shared deadline")
            output = evaluator(
                *packet,
                evaluator_model,
                evaluator_effort,
                remaining,
                observed if diagnostics is not None else None,
                output_schema=schema,
                native_input=native_input,
            )
            outcome = "returned"
            return output
        finally:
            if diagnostics is not None:
                record_stage(
                    diagnostics,
                    stage,
                    packet[1],
                    observed,
                    round((monotonic() - started) * 1000),
                    outcome,
                )

    native_input = request.get("input")
    allocation = decode_allocation(
        evaluate(
            "allocation",
            allocation_prompt(task, context, source_text),
            checked_object(ALLOCATION_ADAPTER.json_schema()),
            native_input,
        )
    )
    relation = allocation["work_relation"]
    record_work_relation(diagnostics, relation)
    if retained := retain_for_relation(relation, active):
        return retained
    if (
        relation is WorkRelation.EXPLICIT_RESELECTION
        or allocation["state_dependency"] is not None
    ):
        stateful_relation, proposal = decode_evaluation(
            evaluate(
                "state_aware",
                assessment_prompt(task, active, context, source_text),
                state_aware_schema(active),
                native_input,
            )
        )
        record_work_relation(diagnostics, stateful_relation)
        return complete(proposal, stateful_relation, active, models)

    target = allocation["target"]
    if target is None:
        return empty_decision(
            active, "unknown", "The evaluator could not establish a suitable profile."
        )
    require_quality_allocation(target, models)
    if diagnostics is not None:
        diagnostics["allocation_sha256"] = prompt_digest(
            json.dumps(target, ensure_ascii=False, sort_keys=True)
        )
    allocated_profile: ActiveProfile = {
        "model": target["model"],
        "effort": target["effort"],
        "speed": active["speed"],
    }
    reason = target["model_reason"] + " " + target["effort_reason"]
    if allocated_profile == active:
        return empty_decision(active, "keep", reason)
    if not models.supported(allocated_profile):
        return empty_decision(
            active,
            "unknown",
            "The allocated quality profile does not support the current speed.",
        )
    comparison = decode_direction(
        evaluate(
            "direction",
            direction_prompt(active, target, source_text),
            checked_object(DIRECTION_ADAPTER.json_schema()),
        )
    )
    if comparison["decision"] == "unknown":
        return empty_decision(active, "unknown", comparison["reason"])
    decision: AssessmentDecision = {
        **empty_decision(
            active, comparison["decision"], reason + " " + comparison["reason"]
        ),
        "recommended_model": target["model"],
        "recommended_effort": target["effort"],
        "official_source_url": target["official_source_url"],
        "official_guidance": target["official_guidance"],
        "task_inference": target["task_inference"],
    }
    return validate(decision, active, models)


def require_quality_allocation(
    target: QualityAllocation, models: ProfileCatalog
) -> None:
    if not is_official_source(target["official_source_url"]):
        raise ValueError("Allocation lacks a supported official source")
    if not is_task_inference_distinct(
        target["task_inference"], target["official_guidance"]
    ) or not all(
        target[field].strip()
        for field in (
            "model",
            "effort",
            "official_guidance",
            "model_reason",
            "effort_reason",
        )
    ):
        raise ValueError("Allocation lacks work evidence or separate quality reasons")
    if not models.supported(
        {"model": target["model"], "effort": target["effort"], "speed": None}
    ):
        raise ValueError("Allocation target is not in the supplied catalog")


def register(event: SubmissionInput, prompt_hash: str) -> PendingAssessment:
    return PendingAssessment(
        progress=Waiting(),
        thread_id=event.thread_id,
        turn_id=event.turn_id,
        root_session_id=event.session_id or event.thread_id,
        agent_id=event.thread_id
        if event.session_id and event.session_id != event.thread_id
        else None,
        working_directory=event.working_directory,
        active_model=event.active_model,
        prompt_hash=prompt_hash,
        empty_text=not event.text.strip(),
        stored_fields=frozenset(
            {
                "thread_id",
                "turn_id",
                "root_session_id",
                "agent_id",
                "working_directory",
                "active_model",
                "prompt_hash",
                "empty_text",
                "generation",
            }
        ),
        generation=new_generation(),
    )


def start(pending: PendingAssessment) -> PendingAssessment:
    if not isinstance(pending.progress, Waiting):
        raise RuntimeError("Submitted Model Fit input is not awaiting assessment")
    return replace(pending, progress=Running(pending.failure_reason))


def fail(pending: PendingAssessment, reason: str | None = None) -> PendingAssessment:
    return replace(
        pending,
        progress=Failed(reason if reason is not None else pending.failure_reason),
    )


def complete(
    proposed: object,
    relation: WorkRelation,
    active: ActiveProfile,
    models: ProfileCatalog,
) -> AssessmentDecision:
    decision = validate(proposed, active, models)
    return retain_for_relation(relation, active) or decision


def retain_for_relation(
    relation: WorkRelation, active: ActiveProfile
) -> AssessmentDecision | None:
    if relation is WorkRelation.DISCUSSION:
        return empty_decision(
            active,
            "keep",
            "Ordinary conversation and discussion of previous work retain the active model and reasoning effort.",
        )
    if relation is WorkRelation.UNCERTAIN:
        return empty_decision(
            active,
            "unknown",
            "The relation to the previous work is uncertain; the active profile is retained without a new suitability finding.",
        )
    return None


def recover(error: Exception) -> UnknownAssessment | None:
    failure = evaluator_failure_name(error)
    if failure is None:
        return None
    return UnknownAssessment("The evaluator is unavailable (" + failure + ").")


def load_blocking_recommendation(
    thread_id: str, *, recommendations: ResultCache
) -> RecommendationRecord | None:
    cached = recommendations.load(thread_id)
    if cached is not None:
        require_blocking_record(cached)
    return cached


def reassess(
    event: SubmissionInput,
    request: ProfileAssessmentInput,
    requirements: str,
    profile: ActiveProfile,
) -> Reassessment:
    require_reassessment(requirements)
    context = requirements_context(requirements)
    updated: ProfileAssessmentInput = {
        **request,
        "active_profile": profile,
        "context": context
        + (request.get("context") or "")[: MAX_CONTEXT_CHARS - len(context)],
    }
    return Reassessment(register(event, prompt_digest(event.text)), updated)


def new_generation() -> str:
    return uuid4().hex
