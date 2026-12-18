from fastapi import APIRouter, status

from app.api.deps import CurrentUser, DbSession
from app.models.user import current_period
from app.schemas.user import UserOut
from app.services.storage import delete_user_files

router = APIRouter(prefix="/users", tags=["users"])


@router.get("/me", response_model=UserOut)
def get_me(user: CurrentUser, db: DbSession) -> UserOut:
    if user.minutes_period != current_period():
        user.roll_minutes_period()
        db.commit()
    return user


@router.delete("/me", status_code=status.HTTP_204_NO_CONTENT)
def delete_me(user: CurrentUser, db: DbSession) -> None:
    """Удаляет пользователя со всеми встречами, аудио и задачами (152-ФЗ)."""
    delete_user_files(user.id)
    db.delete(user)
    db.commit()
