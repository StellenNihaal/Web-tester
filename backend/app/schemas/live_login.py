from typing import Annotated, Literal, Optional, Union

from pydantic import BaseModel, Field, SecretStr

X = Annotated[float, Field(ge=0, le=4000)]


class LiveLoginStart(BaseModel):
    """Without a saved login, a new one is made from what the person does in the browser."""

    profile_id: Optional[int] = Field(default=None, ge=1)


class PointerEvent(BaseModel):
    type: Literal["move", "down", "up"]
    x: X
    y: X


class WheelEvent(BaseModel):
    type: Literal["wheel"]
    x: X
    y: X
    y_by: float = Field(..., ge=-3000, le=3000)


class TextEvent(BaseModel):
    type: Literal["text"]
    text: SecretStr = Field(..., min_length=1, max_length=500)  # may be a password: never in a log


class KeyEvent(BaseModel):
    type: Literal["key"]
    key: str = Field(..., max_length=20)


class PageEvent(BaseModel):
    type: Literal["back", "reload"]


LiveEvent = Annotated[Union[PointerEvent, WheelEvent, TextEvent, KeyEvent, PageEvent], Field(discriminator="type")]


class LiveEvents(BaseModel):
    events: list[LiveEvent] = Field(..., min_length=1, max_length=100)


class LiveLoginState(BaseModel):
    id: str
    state: Literal["opening", "open", "checking", "saved", "failed", "closed"]
    message: str
    url: str
    signed_in: bool
    version: int
    width: int
    height: int
    picture: Optional[str] = None  # JPEG as base64; only when it is newer than the one the window has
