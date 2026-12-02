import json

from vector_prime.application.assessment.types.allocation import (
    AllocationEvaluation,
    DirectionEvaluation,
)
from vector_prime.application.assessment.types.user_choice import RetainedProfileChoice
from vector_prime.application.assessment.types.decision import (
    AssessmentDecision,
    Evaluation,
)
from vector_prime.application.assessment.types.work_relation import WorkRelation
from vector_prime.application.assessment.types.profile import ActiveProfile
from vector_prime.application.submission.types.json import JsonValue
from vector_prime.application.submission.decoding import checked_object
from pydantic import TypeAdapter, ValidationError


DECISION_ADAPTER = TypeAdapter(AssessmentDecision)
PROFILE_ADAPTER = TypeAdapter(ActiveProfile)
EVALUATION_ADAPTER = TypeAdapter(Evaluation)
ALLOCATION_ADAPTER = TypeAdapter(AllocationEvaluation)
DIRECTION_ADAPTER = TypeAdapter(DirectionEvaluation)


def state_aware_schema(active: ActiveProfile) -> dict[str, JsonValue]:
    schema = checked_object(EVALUATION_ADAPTER.json_schema())
    if active["speed"] is None:
        properties = checked_object(schema["properties"])
        for field in ("active_speed", "recommended_speed"):
            properties[field] = {"type": "null"}
    return schema


def decode_allocation(value: object) -> AllocationEvaluation:
    try:
        evaluation = ALLOCATION_ADAPTER.validate_json(
            json.dumps(checked_object(value)), strict=True
        )
    except ValidationError:
        raise ValueError(
            "Preflight result does not match the allocation schema"
        ) from None
    if (
        evaluation["work_relation"] is WorkRelation.EXECUTION
        and evaluation["state_dependency"] is not None
        and evaluation["target"] is not None
    ):
        raise ValueError("Allocation cannot select a target on a state-dependent route")
    return evaluation


def decode_direction(value: object) -> DirectionEvaluation:
    try:
        comparison = DIRECTION_ADAPTER.validate_python(value, strict=True)
    except ValidationError:
        raise ValueError(
            "Preflight result does not match the direction schema"
        ) from None
    if not comparison["reason"].strip():
        raise ValueError("Preflight comparison reason is empty")
    return comparison


def decode_evaluation(value: object) -> tuple[WorkRelation, dict[str, JsonValue]]:
    evaluation = checked_object(value)
    relation = WorkRelation(required_text(evaluation.get("work_relation")))
    return relation, {
        key: item for key, item in evaluation.items() if key != "work_relation"
    }


def required_text(value: object) -> str:
    if not isinstance(value, str):
        raise ValueError("Decision text must be a string")
    return value


def optional_text(value: object) -> str | None:
    if value is None:
        return None
    return required_text(value)


def decode_decision(value: object) -> AssessmentDecision:
    try:
        return DECISION_ADAPTER.validate_python(value, strict=True)
    except ValidationError:
        raise ValueError(
            "Preflight result does not match the decision schema"
        ) from None


def decode_profile(value: object) -> ActiveProfile:
    try:
        return PROFILE_ADAPTER.validate_python(value, strict=True)
    except ValidationError:
        raise ValueError("Active profile fields are invalid or incomplete") from None


def decode_retained_choice(value: object) -> RetainedProfileChoice:
    if (
        not isinstance(value, dict)
        or set(value) != {"user_selected", "same_work", "profile"}
        or value["user_selected"] is not True
        or value["same_work"] is not True
    ):
        raise ValueError("prior_choice does not confirm this active profile and work")
    return {
        "user_selected": True,
        "same_work": True,
        "profile": decode_profile(value["profile"]),
    }
