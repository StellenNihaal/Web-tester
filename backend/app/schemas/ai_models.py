from pydantic import BaseModel


class AIModel(BaseModel):
    id: str  # "openai:gpt-6.2-sol"
    provider: str
    label: str
    hint: str = ""
    free: bool = False
    available: bool  # false: the server has no key for its provider. Never the key itself


class AIModels(BaseModel):
    models: list[AIModel]
    automatic: list[str]  # who is asked when no model is chosen, in this order
