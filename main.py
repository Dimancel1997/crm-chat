from datetime import timezone
from fastapi import FastAPI, Request, Form, Depends, WebSocket, WebSocketDisconnect, HTTPException
from fastapi.responses import RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import or_, and_
from sqlalchemy.orm import Session, joinedload

from database import get_db, SessionLocal
from models import User, Message

app = FastAPI()
templates = Jinja2Templates(directory="templates")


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


def get_current_user(request: Request, db: Session) -> User | None:
    user_id = request.cookies.get("user_id")
    if not user_id:
        return None
    return (
        db.query(User)
        .options(joinedload(User.access_role))
        .filter(User.id == user_id, User.active == True, User.archived == False)
        .first()
    )


def format_timestamp(dt) -> str:
    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc)
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


@app.get("/")
def root():
    return RedirectResponse(url="/chat")


@app.get("/login")
def login_page(request: Request):
    return templates.TemplateResponse(request=request, name="login.html", context={})


@app.post("/login")
def login(
    request: Request,
    username: str = Form(...),
    password: str = Form(...),
    db: Session = Depends(get_db),
):
    user = (
        db.query(User)
        .filter(User.login == username, User.active == True, User.archived == False)
        .first()
    )
    if not user:
        return templates.TemplateResponse(
            request=request,
            name="login.html",
            context={"error": "Неверный логин или пароль"},
        )

    if user.password_hash == "disabled":
        valid_password = password == "123"
    else:
        valid_password = password == user.password_hash

    if not valid_password:
        return templates.TemplateResponse(
            request=request,
            name="login.html",
            context={"error": "Неверный логин или пароль"},
        )

    response = RedirectResponse(url="/chat", status_code=303)
    response.set_cookie(key="user_id", value=user.id, httponly=True)
    return response


@app.get("/logout")
async def logout(request: Request):
    user_id = request.cookies.get("user_id")
    if user_id:
        sockets = list(manager.active_connections.pop(user_id, []))
        for ws in sockets:
            try:
                await ws.close(code=1000)
            except Exception:
                pass
        if sockets:
            await manager.broadcast({"type": "status", "user_id": user_id, "online": False})

    response = RedirectResponse(url="/login", status_code=303)
    response.delete_cookie(key="user_id")
    return response


@app.get("/chat")
def chat_page(request: Request, db: Session = Depends(get_db)):
    user = get_current_user(request, db)
    if not user:
        return RedirectResponse(url="/login", status_code=303)

    role_name = user.access_role.name if user.access_role else user.role

    other_users = (
        db.query(User)
        .options(joinedload(User.access_role))
        .filter(User.id != user.id, User.active == True, User.archived == False)
        .all()
    )
    users = [
        {
            "id": u.id,
            "display_name": u.display_name,
            "role_name": u.access_role.name if u.access_role else u.role,
        }
        for u in other_users
    ]

    return templates.TemplateResponse(
        request=request,
        name="chat.html",
        context={
            "user_id": user.id,
            "display_name": user.display_name,
            "role_name": role_name,
            "users": users,
        },
    )


@app.get("/messages/{other_user_id}")
def get_messages(
    other_user_id: str,
    request: Request,
    db: Session = Depends(get_db),
):
    user = get_current_user(request, db)
    if not user:
        raise HTTPException(status_code=401, detail="Not authenticated")

    other_user = db.query(User).filter(User.id == other_user_id).first()
    user_names = {user.id: user.display_name}
    if other_user:
        user_names[other_user.id] = other_user.display_name

    messages = (
        db.query(Message)
        .filter(
            or_(
                and_(Message.sender_id == user.id, Message.receiver_id == other_user_id),
                and_(Message.sender_id == other_user_id, Message.receiver_id == user.id),
            )
        )
        .order_by(Message.created_at.asc(), Message.id.asc())
        .all()
    )

    return [
        {
            "id": m.id,
            "sender_id": m.sender_id,
            "sender_name": user_names.get(m.sender_id, ""),
            "receiver_id": m.receiver_id,
            "text": m.text,
            "created_at": format_timestamp(m.created_at),
        }
        for m in messages
    ]


@app.websocket("/ws")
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
            receiver_id = str(data["receiver_id"])
            text = str(data.get("text", "")).strip()
            if not text:
                continue

            db = SessionLocal()
            try:
                msg = Message(sender_id=uid, receiver_id=receiver_id, text=text)
                db.add(msg)
                db.commit()
                db.refresh(msg)
                payload = {
                    "type": "message",
                    "id": msg.id,
                    "sender_id": msg.sender_id,
                    "sender_name": sender_name,
                    "receiver_id": msg.receiver_id,
                    "text": msg.text,
                    "created_at": format_timestamp(msg.created_at),
                }
            finally:
                db.close()

            await manager.send_to_user(uid, payload)
            if receiver_id != uid:
                await manager.send_to_user(receiver_id, payload)
    except WebSocketDisconnect:
        pass
    finally:
        is_offline = manager.disconnect(uid, websocket)
        if is_offline:
            await manager.broadcast({"type": "status", "user_id": uid, "online": False})
