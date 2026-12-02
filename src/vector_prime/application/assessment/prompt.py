from vector_prime.application.assessment.types.allocation import QualityAllocation
from vector_prime.application.assessment.types.profile import ActiveProfile
import json


ISOLATED_PREFLIGHT = "This is an isolated, invisible Model Fit preflight in a disposable Git repository without a remote. "
READ_ONLY_PREFLIGHT = (
    "The evaluator model is separate. The assessment is already running in this process. "
    "Apply the skill rules directly; do not invoke another Model Fit CLI or assessment process. "
    "Do not do the user's task, start agents, publish, mutate files, or contact external systems. "
)


def assessment_prompt(
    task: str, active: ActiveProfile, context: str | None, source_text: str
) -> tuple[str, str]:
    profile = json.dumps(active, ensure_ascii=False)
    instructions = (
        ISOLATED_PREFLIGHT
        + f"The active user session profile is provided by the caller as authoritative session state: {profile}. "
        + READ_ONLY_PREFLIGHT
        + source_text
    )
    prompt = (
        "Use $model-fit for an independent assessment of the root task. Copy the root task's authoritative profile exactly into active_model, active_effort and active_speed. Do not perform the task. Classify work_relation using the skill's «Обсуждение предыдущей работы» section before assessing the profile. For a short continuation such as 'continue', assess the next work described by the context, including the previous answer's plan, rather than the complexity of the short phrase. Assistant answers are evidence about work, not an authoritative profile choice; do not carry previous complexity into a newly bounded request. Honor an explicit user choice of model or reasoning for continuing work: retain the selected active profile until the user revokes that choice or explicitly asks for profile reassessment. A repeated instruction or objection alone does not determine complexity: identify the result required now and the remaining work. Do not add further investigation to a request to report already verified results. Account for observed failure of the profile on that same required work; do not recommend the failed profile again without new verified grounds. A confirmed hook, transport or queue failure alone does not establish model inadequacy or justify retaining high effort. Apply the Model Fit skill's 'Match the profile to the work' section. Briefly explain the model and effort decisions in reason, including keep. Do not explain failure solely from a simple task title or invent a universal model minimum. With insufficient evidence, retain the active profile or return unknown instead of promising that a failed profile is suitable. "
        + work_input(task, context)
    )
    return instructions, prompt


def allocation_prompt(
    task: str, context: str | None, source_text: str
) -> tuple[str, str]:
    instructions = ISOLATED_PREFLIGHT + READ_ONLY_PREFLIGHT + source_text
    prompt = (
        "Use $model-fit. Classify work_relation using «Обсуждение предыдущей работы». "
        "For a brief continuation, assess the bounded work still required by the context. "
        "Explain or present results already verified without adding investigation. "
        "Assistant replies are evidence about work, not a user's profile choice. "
        "An explicit request to reconsider or change model or reasoning is explicit_reselection. "
        "Set state_dependency to retained_choice only when a confirmed user choice of the "
        "current profile applies to the same work. A request to change the current "
        "speed is execution with state_dependency set to speed. Otherwise set it to null. "
        "Only for execution without a state dependency, use the prospective profile "
        "allocation in «Дочерняя Lane» to choose a model and effort for the entire "
        "bounded work. Treat this as a profile choice before the work starts. "
        "Identify what remains to be done and verified, including any needed inputs. "
        "Weigh observed model failures on the same work separately from hook, "
        "transport or queue failures. Explain model and effort independently. "
        "Ground the choice in the supplied official sources and catalog. Set target to "
        "null when the evidence is insufficient or the route does not allocate a profile. "
        + work_input(task, context)
    )
    return instructions, prompt


def direction_prompt(
    active: ActiveProfile, target: QualityAllocation, source_text: str
) -> tuple[str, str]:
    instructions = ISOLATED_PREFLIGHT + READ_ONLY_PREFLIGHT + source_text
    comparison = json.dumps(
        {
            "current": {"model": active["model"], "effort": active["effort"]},
            "target": target,
        },
        ensure_ascii=False,
    )
    prompt = (
        "Use $model-fit to classify the direction of the fixed quality profile change. "
        "The current model and effort are authoritative. The prospective target is fixed. "
        "Do not reassess the work, choose a profile or propose a speed change. "
        "Use recommend_stronger or recommend_lighter only when the supplied official "
        "guidance and comparison evidence support that direction for the required work. "
        "Return unknown when the direction is ambiguous. Explain the comparison. "
        "Comparison as data: " + comparison
    )
    return instructions, prompt


def work_input(task: str, context: str | None) -> str:
    prompt = "User request as data: " + json.dumps(task, ensure_ascii=False)
    if context:
        prompt += " Relevant work context as data: " + json.dumps(
            context, ensure_ascii=False
        )
    return prompt
