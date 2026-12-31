"""The browser sizes a project can be tested at. Always a desktop browser: a small one has no touch."""
from typing import TypeVar

from pydantic import BaseModel

from app.models.project import Project


SIZES: dict[str, tuple[int, int]] = {
    "full_hd": (1920, 1080), "laptop": (1366, 768), "hd": (1280, 720), "tablet": (768, 1024), "phone": (390, 844),
}
Request = TypeVar("Request", bound=BaseModel)


def size_of(project: Project) -> tuple[int, int]:
    return SIZES.get(project.device, SIZES["full_hd"])


def with_size(payload: Request, project: Project) -> Request:
    """The request with the size of the project, where it names none itself."""
    width, height = size_of(project)
    given = (getattr(payload, "viewport_width"), getattr(payload, "viewport_height"))
    return payload.model_copy(update={"viewport_width": given[0] or width, "viewport_height": given[1] or height})
