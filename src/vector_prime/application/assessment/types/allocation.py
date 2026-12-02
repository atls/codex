from typing import Literal
from typing_extensions import TypedDict

from pydantic import ConfigDict, with_config

from vector_prime.application.assessment.types.work_relation import WorkRelation


@with_config(ConfigDict(extra="forbid"))
class QualityAllocation(TypedDict):
    model: str
    effort: str
    official_source_url: str
    official_guidance: str
    task_inference: str
    model_reason: str
    effort_reason: str


@with_config(ConfigDict(extra="forbid"))
class AllocationEvaluation(TypedDict):
    work_relation: WorkRelation
    state_dependency: Literal["retained_choice", "speed"] | None
    target: QualityAllocation | None


@with_config(ConfigDict(extra="forbid"))
class DirectionEvaluation(TypedDict):
    decision: Literal["recommend_lighter", "recommend_stronger", "unknown"]
    reason: str
