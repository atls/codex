from vector_prime.infrastructure.adapters.codex.transport.assessment.types.runtime import (
    AssessmentRuntimeFactory,
)
from vector_prime.application.submission.decoding import (
    checked_object,
    checked_content,
    native_text,
)
from pathlib import Path
from time import monotonic
from vector_prime.application.submission.types.json import JsonValue

from vector_prime.infrastructure.adapters.codex.transport.assessment.response import (
    assessment_response,
)
from vector_prime.infrastructure.adapters.codex.transport.assessment.workspace import (
    assessment_workspace,
)


def execute_assessment(
    instructions: str,
    prompt: str,
    evaluator_model: str,
    evaluator_effort: str,
    timeout: float,
    diagnostics: dict[str, JsonValue] | None,
    codex_path: str,
    runtime_factory: AssessmentRuntimeFactory,
    skill_directory: Path | None,
    *,
    output_schema: dict[str, JsonValue],
    native_input: list[dict[str, JsonValue]] | None = None,
) -> dict[str, JsonValue]:
    deadline = monotonic() + timeout

    def remaining(limit: float) -> float:
        available = deadline - monotonic()
        if available <= 0:
            raise TimeoutError("Model Fit assessment exhausted its shared deadline")
        return min(available, limit)

    with assessment_workspace() as scratch:
        runtime_options = (
            {"skill_dir": skill_directory} if skill_directory is not None else {}
        )
        with runtime_factory(scratch, codex_path=codex_path, **runtime_options) as app:
            try:
                listed = app.call(
                    "skills/list",
                    {"cwds": [str(scratch)], "forceReload": True},
                    remaining(15),
                )
                available = [
                    skill
                    for group in checked_content(listed.get("data", []))
                    for skill in checked_content(group.get("skills", []))
                ]
                if not any(
                    (
                        skill.get("name") == "model-fit"
                        and skill.get("enabled") is True
                        and (
                            Path(native_text(skill.get("path", ""))).resolve()
                            == app.skill_file.resolve()
                        )
                        for skill in available
                    )
                ):
                    raise RuntimeError(
                        "Model Fit is absent from app-server skills/list"
                    )
                thread = checked_object(
                    app.call(
                        "thread/start",
                        {
                            "model": evaluator_model,
                            "cwd": str(scratch),
                            "approvalPolicy": "never",
                            "sandbox": "read-only",
                            "ephemeral": True,
                            "developerInstructions": instructions,
                        },
                        remaining(15),
                    )["thread"]
                )
                thread_id = native_text(thread["id"])
                if diagnostics is not None:
                    diagnostics["native_thread_id"] = thread_id
                response = app.call(
                    "turn/start",
                    {
                        "threadId": thread_id,
                        "input": [
                            {"type": "text", "text": prompt},
                            *(native_input or []),
                            {
                                "type": "skill",
                                "name": "model-fit",
                                "path": str(app.skill_file),
                            },
                        ],
                        "effort": evaluator_effort,
                        "sandboxPolicy": {"type": "readOnly"},
                        "outputSchema": output_schema,
                    },
                    remaining(15),
                )
                turn_id = native_text(checked_object(response["turn"])["id"])
                if diagnostics is not None:
                    diagnostics["native_turn_id"] = turn_id
                status = app.wait_turn(thread_id, turn_id, remaining(timeout))
                if diagnostics is not None:
                    diagnostics["native_status"] = status
                events = app.events
            finally:
                if diagnostics is not None:
                    diagnostics["events"] = list[JsonValue](app.events)
                    diagnostics["usage"] = next(
                        (
                            checked_object(event.get("params") or {}).get("tokenUsage")
                            for event in reversed(app.events)
                            if event.get("method") == "thread/tokenUsage/updated"
                        ),
                        None,
                    )
    if status != "completed":
        raise RuntimeError(f"Preflight turn ended with {status}")
    output = assessment_response(events, app.skill_file, diagnostics)
    return output
