"""The AI models that a project can use."""
from fastapi import APIRouter, Depends

from app.models.user import User
from app.schemas.ai_models import AIModels
from app.security.access_control import get_current_user
from app.services.ai_models import overview

router = APIRouter(prefix="/api/v1/ai", tags=["ai"])


@router.get("/models", response_model=AIModels)
def list_models(_: User = Depends(get_current_user)) -> AIModels:
    return overview()
