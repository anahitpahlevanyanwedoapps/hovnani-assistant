"""Memory endpoints. Mounted under /api by app.main. Only the signed-in user's own memory."""

from fastapi import APIRouter, Depends, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.backend import current_active_user
from app.core.db import get_async_session
from app.memory import store
from app.memory.schemas import MemoryOut
from app.models import User

router = APIRouter(tags=["memory"])


@router.get("/users/me/memory", response_model=MemoryOut)
async def read_memory(
    user: User = Depends(current_active_user), session: AsyncSession = Depends(get_async_session)
) -> MemoryOut:
    memory = await store.get_memory(session, user.id)
    facts = store.current_facts(memory)
    if memory is None or facts is None:
        return MemoryOut()
    return MemoryOut(**facts, saved_at=memory.updated_at)


@router.delete("/users/me/memory", status_code=status.HTTP_204_NO_CONTENT)
async def clear_memory(
    user: User = Depends(current_active_user), session: AsyncSession = Depends(get_async_session)
) -> Response:
    await store.clear_memory(session, user.id)
    await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
