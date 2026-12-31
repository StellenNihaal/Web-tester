from typing import Any

from pydantic import BaseModel, model_validator


class AIAnswer(BaseModel):
    """Base of everything an AI answers. Some models write null for a field they do not need.

    That means "not given": the field gets its default. A required field that is null is still an error.
    """

    @model_validator(mode="before")
    @classmethod
    def _null_is_not_given(cls, value: Any) -> Any:
        return {k: v for k, v in value.items() if v is not None} if isinstance(value, dict) else value
