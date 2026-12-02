from vector_prime.application.submission.types.json import JsonValue
from typing import Protocol


class AssessmentEvaluator(Protocol):
    def __call__(
        self,
        instructions: str,
        prompt: str,
        model: str,
        effort: str,
        timeout: float,
        diagnostics: dict[str, JsonValue] | None,
        *,
        output_schema: dict[str, JsonValue],
        native_input: list[dict[str, JsonValue]] | None = None,
    ) -> object: ...
