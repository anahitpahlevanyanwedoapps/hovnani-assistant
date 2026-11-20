"""Auth endpoints. Mounted under /api by app.main."""

from fastapi import APIRouter, Depends

from app.auth.backend import auth_backend, current_active_user, fastapi_users
from app.auth.schemas import UserCreate, UserRead
from app.models import User

router = APIRouter()

# POST /auth/login (form: username=<email>, password) and POST /auth/logout
router.include_router(fastapi_users.get_auth_router(auth_backend), prefix="/auth", tags=["auth"])
# POST /auth/register {email, password, name}
router.include_router(fastapi_users.get_register_router(UserRead, UserCreate), prefix="/auth", tags=["auth"])


# Only GET /users/me: the library's users router would also expose PATCH /me and the /{id} admin routes.
@router.get("/users/me", response_model=UserRead, tags=["users"])
async def read_me(user: User = Depends(current_active_user)) -> User:
    return user
