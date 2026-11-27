from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from chat.router import format_timestamp, get_user_company
from database import SessionLocal
from models import ChatMember, Message, User

router = APIRouter()


class ConnectionManager:
    def __init__(self):
        self.active_connections: dict[str, list[WebSocket]] = {}

    async def connect(self, user_id: str, websocket: WebSocket) -> bool:
        await websocket.accept()
        is_first = user_id not in self.active_connections
        self.active_connections.setdefault(user_id, []).append(websocket)
        return is_first

    def disconnect(self, user_id: str, websocket: WebSocket) -> bool:
        sockets = self.active_connections.get(user_id)
        if not sockets:
            return False
        if websocket in sockets:
            sockets.remove(websocket)
        if not sockets:
            self.active_connections.pop(user_id, None)
            return True
        return False

    async def send_to_user(self, user_id: str, message: dict):
        sockets = list(self.active_connections.get(user_id, []))
        for websocket in sockets:
            try:
                await websocket.send_json(message)
            except Exception:
                self.disconnect(user_id, websocket)

    async def broadcast(self, data: dict):
        for user_id in list(self.active_connections.keys()):
            await self.send_to_user(user_id, data)


manager = ConnectionManager()


@router.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    uid = websocket.cookies.get("user_id")
    if not uid:
        await websocket.close(code=1008)
        return

    db = SessionLocal()
    try:
        user = (
            db.query(User)
            .filter(User.id == uid, User.active == True, User.archived == False)
            .first()
        )
        sender_company = get_user_company(db, uid) if user else "Без компании"
    finally:
        db.close()

    if not user:
        await websocket.close(code=1008)
        return

    sender_name = user.display_name
    is_first = await manager.connect(uid, websocket)

    try:
        await websocket.send_json(
            {"type": "online_list", "user_ids": list(manager.active_connections.keys())}
        )
        if is_first:
            await manager.broadcast({"type": "status", "user_id": uid, "online": True})

        while True:
            data = await websocket.receive_json()
            try:
                chat_id = int(data["chat_id"])
            except (KeyError, TypeError, ValueError):
                continue

            if data.get("type") == "typing":
                db = SessionLocal()
                try:
                    membership = (
                        db.query(ChatMember)
                        .filter(ChatMember.chat_id == chat_id, ChatMember.user_id == uid)
                        .first()
                    )
                    if not membership:
                        continue
                    member_ids = [
                        m.user_id
                        for m in db.query(ChatMember.user_id)
                        .filter(ChatMember.chat_id == chat_id, ChatMember.user_id != uid)
                        .all()
                    ]
                finally:
                    db.close()

                typing_payload = {
                    "type": "typing",
                    "chat_id": int(chat_id),
                    "user_id": str(uid),
                    "user_name": sender_name,
                }
                for member_id in member_ids:
                    await manager.send_to_user(member_id, typing_payload)
                continue

            text = str(data.get("text", "")).strip()
            if not text:
                continue

            db = SessionLocal()
            try:
                membership = (
                    db.query(ChatMember)
                    .filter(ChatMember.chat_id == chat_id, ChatMember.user_id == uid)
                    .first()
                )
                if not membership:
                    continue

                msg = Message(chat_id=chat_id, sender_id=uid, text=text)
                db.add(msg)
                db.commit()
                db.refresh(msg)

                member_ids = [
                    m.user_id
                    for m in db.query(ChatMember.user_id)
                    .filter(ChatMember.chat_id == chat_id)
                    .all()
                ]
                payload = {
                    "type": "message",
                    "id": msg.id,
                    "chat_id": chat_id,
                    "sender_id": msg.sender_id,
                    "sender_name": sender_name,
                    "sender_company": sender_company,
                    "text": msg.text,
                    "attachments": [],
                    "created_at": format_timestamp(msg.created_at),
                }
            finally:
                db.close()

            for member_id in member_ids:
                await manager.send_to_user(member_id, payload)
    except WebSocketDisconnect:
        pass
    finally:
        is_offline = manager.disconnect(uid, websocket)
        if is_offline:
            await manager.broadcast({"type": "status", "user_id": uid, "online": False})
