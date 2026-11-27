from fastapi import APIRouter

from chat.router import get_current_user, router as chat_router
from chat.uploads import router as uploads_router
from chat.ws import manager, router as ws_router

router = APIRouter()
router.include_router(chat_router)
router.include_router(uploads_router)
router.include_router(ws_router)
