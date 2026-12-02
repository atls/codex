"""Own assessment registration, execution and evaluation progress."""

from __future__ import annotations

from vector_prime.application.assessment.constraints.is_context_within_limit import (
    MAX_CONTEXT_CHARS,
)


from vector_prime.application.assessment.types.result import UnknownAssessment
from vector_prime.application.assessment.helpers.failure import (
    evaluator_failure_name,
    set_failure_stage,
)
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


import hashlib
from vector_prime.application.submission.types.json import JsonValue

from vector_prime.application.assessment.types.catalog import ProfileCatalog
from vector_prime.application.assessment.types.profile import ActiveProfile
from vector_prime.application.assessment.types.decision import AssessmentDecision
from vector_prime.application.assessment.types.evaluator import AssessmentEvaluator
from vector_prime.application.assessment.types.request import ProfileAssessmentInput
from vector_prime.application.assessment.types.sources import AssessmentSources
from vector_prime.application.assessment.prompt import assessment_prompt
from vector_prime.application.assessment.types.work_relation import WorkRelation
from vector_prime.application.assessment.guards.catalog import require_profiles
from vector_prime.application.assessment.helpers.diagnostics import record_user_choice
from vector_prime.application.assessment.decoding import decode_evaluation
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
    set_failure_stage(diagnostics, "sources")
    source_text, models = (
        source_bundle if source_bundle is not None else source_reader()
    )
    require_profiles(
        active,
        {"model": evaluator_model, "effort": evaluator_effort, "speed": None},
        models,
    )
    set_failure_stage(diagnostics, "prepare")
    instructions, prompt = assessment_prompt(task, active, context, source_text)
    if diagnostics is not None:
        diagnostics["prompt_sha256"] = hashlib.sha256(prompt.encode()).hexdigest()
    if "input" in request:
        output = evaluator(
            instructions,
            prompt,
            evaluator_model,
            evaluator_effort,
            timeout,
            diagnostics,
            native_input=request["input"],
        )
    else:
        output = evaluator(
            instructions,
            prompt,
            evaluator_model,
            evaluator_effort,
            timeout,
            diagnostics,
        )
    set_failure_stage(diagnostics, "decision_validation")
    relation, proposal = decode_evaluation(output)
    if diagnostics is not None:
        diagnostics["work_relation"] = relation.value
        diagnostics["decision_origin"] = {
            WorkRelation.DISCUSSION: "discussion_rule",
            WorkRelation.UNCERTAIN: "uncertain_relation",
        }.get(relation, "evaluator")
    return complete(proposal, relation, active, models)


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
    return decision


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
