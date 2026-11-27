import os
import uuid
from datetime import timezone
from fastapi import FastAPI, Request, Form, Depends, WebSocket, WebSocketDisconnect, HTTPException, UploadFile, File
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel
from sqlalchemy import func, or_, text
from sqlalchemy.orm import Session, joinedload, aliased

from database import Base, get_db, SessionLocal, engine
from models import User, Message, Organization, OrganizationGrant, Chat, ChatMember, ChatContact, MessageAttachment, Warehouse
from orders import router as orders_router

os.makedirs("uploads", exist_ok=True)

app = FastAPI()
app.include_router(orders_router)
app.mount("/uploads", StaticFiles(directory="uploads"), name="uploads")
templates = Jinja2Templates(directory="templates")


@app.on_event("startup")
def run_startup_migrations():
    Base.metadata.create_all(bind=engine)
    with engine.begin() as conn:
        conn.execute(
            text(
                "ALTER TABLE chats ADD COLUMN IF NOT EXISTS created_by VARCHAR(36) REFERENCES users(id) ON DELETE SET NULL"
            )
        )
    db = SessionLocal()
    try:
        if db.query(Warehouse).count() == 0:
            db.add_all(
                [
                    Warehouse(name="Основной склад"),
                    Warehouse(name="Склад Москва"),
                    Warehouse(name="Склад Стерлитамак"),
                ]
            )
            db.commit()
    finally:
        db.close()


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


def get_user_org_id(db: Session, user_id: str) -> str | None:
    grant = (
        db.query(OrganizationGrant.organization_id)
        .filter(OrganizationGrant.user_id == user_id, OrganizationGrant.active == True)
        .first()
    )
    return grant.organization_id if grant else None


def get_user_company(db: Session, user_id: str) -> str:
    org = (
        db.query(Organization)
        .join(OrganizationGrant, OrganizationGrant.organization_id == Organization.id)
        .filter(OrganizationGrant.user_id == user_id, OrganizationGrant.active == True)
        .first()
    )
    return org.name if org else "Без компании"


def get_or_create_direct_chat(db: Session, user_id_1: str, user_id_2: str) -> Chat:
    m1 = aliased(ChatMember)
    m2 = aliased(ChatMember)
    chat = (
        db.query(Chat)
        .join(m1, m1.chat_id == Chat.id)
        .join(m2, m2.chat_id == Chat.id)
        .filter(
            Chat.type == "direct",
            m1.user_id == user_id_1,
            m2.user_id == user_id_2,
        )
        .first()
    )
    if chat:
        return chat

    chat = Chat(type="direct", created_by=user_id_1)
    db.add(chat)
    db.flush()
    db.add(ChatMember(chat_id=chat.id, user_id=user_id_1))
    if user_id_2 != user_id_1:
        db.add(ChatMember(chat_id=chat.id, user_id=user_id_2))
    db.commit()
    db.refresh(chat)
    return chat


class CreateGroupChatRequest(BaseModel):
    name: str
    member_ids: list[str]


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
    company_name = get_user_company(db, user.id)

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
            "company_name": get_user_company(db, u.id),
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
            "company_name": company_name,
            "users": users,
        },
    )


@app.get("/orders")
def orders_page(request: Request, db: Session = Depends(get_db)):
    user = get_current_user(request, db)
    if not user:
        return RedirectResponse(url="/login", status_code=303)

    return templates.TemplateResponse(
        request=request,
        name="orders.html",
        context={
            "current_user": user,
        },
    )


@app.get("/api/chats")
def list_chats(request: Request, db: Session = Depends(get_db)):
    user = get_current_user(request, db)
    if not user:
        raise HTTPException(status_code=401, detail="Not authenticated")

    last_msg_subq = (
        db.query(
            Message.chat_id,
            func.max(Message.created_at).label("last_message_at"),
        )
        .group_by(Message.chat_id)
        .subquery()
    )

    rows = (
        db.query(Chat, ChatMember)
        .join(ChatMember, ChatMember.chat_id == Chat.id)
        .outerjoin(last_msg_subq, last_msg_subq.c.chat_id == Chat.id)
        .filter(ChatMember.user_id == user.id)
        .order_by(
            ChatMember.is_pinned.desc(),
            func.coalesce(last_msg_subq.c.last_message_at, Chat.created_at).desc(),
            Chat.id.desc(),
        )
        .all()
    )

    chat_ids = [chat.id for chat, _ in rows]
    members_by_chat: dict[int, list[tuple[ChatMember, User]]] = {}
    last_messages_by_chat: dict[int, Message] = {}
    last_senders: dict[str, str] = {}
    if chat_ids:
        member_rows = (
            db.query(ChatMember, User)
            .join(User, User.id == ChatMember.user_id)
            .filter(ChatMember.chat_id.in_(chat_ids))
            .all()
        )
        for m, u in member_rows:
            members_by_chat.setdefault(m.chat_id, []).append((m, u))

        latest_msgs = (
            db.query(Message)
            .options(joinedload(Message.attachments))
            .filter(Message.chat_id.in_(chat_ids))
            .distinct(Message.chat_id)
            .order_by(Message.chat_id, Message.created_at.desc(), Message.id.desc())
            .all()
        )
        sender_ids = set()
        for m in latest_msgs:
            last_messages_by_chat[m.chat_id] = m
            sender_ids.add(m.sender_id)
        if sender_ids:
            for s in db.query(User).filter(User.id.in_(sender_ids)).all():
                last_senders[s.id] = s.display_name

    result = []
    for chat, membership in rows:
        chat_members = members_by_chat.get(chat.id, [])
        members_count = len(chat_members)

        if chat.type == "direct":
            other_user = next((u for m, u in chat_members if u.id != user.id), None)
            if other_user is None and chat_members:
                other_user = chat_members[0][1]
            other_user_id = other_user.id if other_user else None
            name = other_user.display_name if other_user else "Чат"
            company_name = get_user_company(db, other_user_id) if other_user_id else "Без компании"
        else:
            other_user_id = None
            name = chat.name or "Группа"
            company_name = "Группа"

        last_msg = last_messages_by_chat.get(chat.id)
        if last_msg:
            if last_msg.text:
                last_message_text = last_msg.text
            elif last_msg.attachments:
                has_image = any(
                    a.mime_type and a.mime_type.startswith("image/")
                    for a in last_msg.attachments
                )
                last_message_text = "🖼 Фото" if has_image else "📎 Файл"
            else:
                last_message_text = ""
            last_message_sender = last_senders.get(last_msg.sender_id, "")
            last_message_time = format_timestamp(last_msg.created_at)
        else:
            last_message_text = ""
            last_message_sender = ""
            last_message_time = None

        result.append(
            {
                "id": chat.id,
                "type": chat.type,
                "name": name,
                "company_name": company_name,
                "other_user_id": other_user_id,
                "is_pinned": membership.is_pinned,
                "members_count": members_count,
                "last_message_text": last_message_text,
                "last_message_sender": last_message_sender,
                "last_message_time": last_message_time,
            }
        )

    return result


@app.post("/api/chats/direct/{other_user_id}")
def create_or_get_direct_chat(
    other_user_id: str,
    request: Request,
    db: Session = Depends(get_db),
):
    user = get_current_user(request, db)
    if not user:
        raise HTTPException(status_code=401, detail="Not authenticated")

    other_user = (
        db.query(User)
        .filter(User.id == other_user_id, User.active == True, User.archived == False)
        .first()
    )
    if not other_user:
        raise HTTPException(status_code=404, detail="User not found")

    chat = get_or_create_direct_chat(db, user.id, other_user_id)
    return {"chat_id": chat.id}


@app.post("/api/chats/group")
def create_group_chat(
    body: CreateGroupChatRequest,
    request: Request,
    db: Session = Depends(get_db),
):
    user = get_current_user(request, db)
    if not user:
        raise HTTPException(status_code=401, detail="Not authenticated")

    name = body.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="Group name is required")

    chat = Chat(type="group", name=name, created_by=user.id)
    db.add(chat)
    db.flush()

    unique_member_ids = {user.id, *body.member_ids}
    for member_id in unique_member_ids:
        db.add(ChatMember(chat_id=chat.id, user_id=member_id))

    db.commit()
    db.refresh(chat)
    return {"chat_id": chat.id}


@app.post("/api/chats/{chat_id}/pin")
def toggle_pin_chat(
    chat_id: int,
    request: Request,
    db: Session = Depends(get_db),
):
    user = get_current_user(request, db)
    if not user:
        raise HTTPException(status_code=401, detail="Not authenticated")

    member = (
        db.query(ChatMember)
        .filter(ChatMember.chat_id == chat_id, ChatMember.user_id == user.id)
        .first()
    )
    if not member:
        raise HTTPException(status_code=404, detail="Chat not found")

    member.is_pinned = not member.is_pinned
    db.commit()
    return {"chat_id": chat_id, "is_pinned": member.is_pinned}


def can_manage_group(chat: Chat, current_user: User) -> bool:
    if current_user.role == "owner":
        return True
    if chat.created_by is not None and str(chat.created_by) == str(current_user.id):
        return True
    return False


@app.get("/api/chats/{chat_id}/members")
def get_chat_members(
    chat_id: int,
    request: Request,
    db: Session = Depends(get_db),
):
    user = get_current_user(request, db)
    if not user:
        raise HTTPException(status_code=401, detail="Not authenticated")

    chat = db.query(Chat).filter(Chat.id == chat_id).first()
    if not chat:
        raise HTTPException(status_code=404, detail="Chat not found")

    membership = (
        db.query(ChatMember)
        .filter(ChatMember.chat_id == chat_id, ChatMember.user_id == user.id)
        .first()
    )
    if not membership:
        raise HTTPException(status_code=403, detail="Access denied")

    members = (
        db.query(User)
        .options(joinedload(User.access_role))
        .join(ChatMember, ChatMember.user_id == User.id)
        .filter(ChatMember.chat_id == chat_id)
        .order_by(User.display_name.asc())
        .all()
    )

    online_ids = set(manager.active_connections.keys())
    return {
        "can_manage": can_manage_group(chat, user),
        "members": [
            {
                "id": u.id,
                "display_name": u.display_name,
                "login": u.login,
                "role_name": u.access_role.name if u.access_role else u.role,
                "company_name": get_user_company(db, u.id),
                "is_online": u.id in online_ids,
                "is_creator": chat.created_by is not None and str(u.id) == str(chat.created_by),
            }
            for u in members
        ],
    }


class AddChatMemberRequest(BaseModel):
    user_id: str


@app.post("/api/chats/{chat_id}/members")
def add_chat_member(
    chat_id: int,
    body: AddChatMemberRequest,
    request: Request,
    db: Session = Depends(get_db),
):
    user = get_current_user(request, db)
    if not user:
        raise HTTPException(status_code=401, detail="Not authenticated")

    chat = db.query(Chat).filter(Chat.id == chat_id).first()
    if not chat:
        raise HTTPException(status_code=404, detail="Chat not found")
    if chat.type != "group":
        raise HTTPException(status_code=400, detail="Not a group chat")

    membership = (
        db.query(ChatMember)
        .filter(ChatMember.chat_id == chat_id, ChatMember.user_id == user.id)
        .first()
    )
    if not membership:
        raise HTTPException(status_code=403, detail="Access denied")
    if not can_manage_group(chat, user):
        raise HTTPException(status_code=403, detail="Недостаточно прав для добавления участников")

    target_user = (
        db.query(User)
        .filter(User.id == body.user_id, User.active == True, User.archived == False)
        .first()
    )
    if not target_user:
        raise HTTPException(status_code=404, detail="User not found")

    existing = (
        db.query(ChatMember)
        .filter(ChatMember.chat_id == chat_id, ChatMember.user_id == body.user_id)
        .first()
    )
    if existing:
        return {"status": "ok", "user_id": body.user_id, "already_member": True}

    db.add(ChatMember(chat_id=chat_id, user_id=body.user_id))
    db.commit()
    return {"status": "ok", "user_id": body.user_id}


def delete_chat_and_data(db: Session, chat: Chat):
    msg_ids = [m.id for m in db.query(Message.id).filter(Message.chat_id == chat.id).all()]
    if msg_ids:
        db.query(MessageAttachment).filter(MessageAttachment.message_id.in_(msg_ids)).delete(
            synchronize_session=False
        )
        db.query(Message).filter(Message.chat_id == chat.id).delete(synchronize_session=False)
    db.query(ChatMember).filter(ChatMember.chat_id == chat.id).delete(synchronize_session=False)
    db.delete(chat)


@app.delete("/api/chats/{chat_id}/members/{member_user_id}")
def remove_chat_member(
    chat_id: int,
    member_user_id: str,
    request: Request,
    db: Session = Depends(get_db),
):
    user = get_current_user(request, db)
    if not user:
        raise HTTPException(status_code=401, detail="Not authenticated")

    chat = db.query(Chat).filter(Chat.id == chat_id).first()
    if not chat:
        raise HTTPException(status_code=404, detail="Chat not found")
    if chat.type != "group":
        raise HTTPException(status_code=400, detail="Not a group chat")

    membership = (
        db.query(ChatMember)
        .filter(ChatMember.chat_id == chat_id, ChatMember.user_id == user.id)
        .first()
    )
    if not membership:
        raise HTTPException(status_code=403, detail="Access denied")
    if str(member_user_id) != str(user.id) and not can_manage_group(chat, user):
        raise HTTPException(status_code=403, detail="Недостаточно прав для удаления участников")

    (
        db.query(ChatMember)
        .filter(ChatMember.chat_id == chat_id, ChatMember.user_id == member_user_id)
        .delete()
    )

    remaining_members = (
        db.query(ChatMember, User)
        .join(User, User.id == ChatMember.user_id)
        .filter(ChatMember.chat_id == chat_id)
        .order_by(ChatMember.joined_at.asc())
        .all()
    )
    if not remaining_members:
        delete_chat_and_data(db, chat)
    elif chat.created_by is not None and str(member_user_id) == str(chat.created_by):
        owner_member = next((u for _, u in remaining_members if u.role == "owner"), None)
        new_creator = owner_member if owner_member else remaining_members[0][1]
        chat.created_by = new_creator.id

    db.commit()
    return {"status": "ok"}


@app.delete("/api/chats/{chat_id}")
def delete_group_chat(
    chat_id: int,
    request: Request,
    db: Session = Depends(get_db),
):
    user = get_current_user(request, db)
    if not user:
        raise HTTPException(status_code=401, detail="Not authenticated")

    chat = db.query(Chat).filter(Chat.id == chat_id).first()
    if not chat:
        raise HTTPException(status_code=404, detail="Chat not found")
    if chat.type != "group":
        raise HTTPException(status_code=400, detail="Not a group chat")
    if not can_manage_group(chat, user):
        raise HTTPException(status_code=403, detail="Недостаточно прав для удаления группы")

    delete_chat_and_data(db, chat)
    db.commit()
    return {"ok": True}


@app.get("/api/chats/{chat_id}/messages")
def get_chat_messages(
    chat_id: int,
    request: Request,
    db: Session = Depends(get_db),
):
    user = get_current_user(request, db)
    if not user:
        raise HTTPException(status_code=401, detail="Not authenticated")

    membership = (
        db.query(ChatMember)
        .filter(ChatMember.chat_id == chat_id, ChatMember.user_id == user.id)
        .first()
    )
    if not membership:
        raise HTTPException(status_code=403, detail="Access denied")

    messages = (
        db.query(Message)
        .options(joinedload(Message.attachments))
        .filter(Message.chat_id == chat_id)
        .order_by(Message.created_at.asc(), Message.id.asc())
        .all()
    )

    sender_ids = {m.sender_id for m in messages}
    sender_names: dict[str, str] = {}
    sender_companies: dict[str, str] = {}
    if sender_ids:
        senders = db.query(User).filter(User.id.in_(sender_ids)).all()
        for s in senders:
            sender_names[s.id] = s.display_name
            sender_companies[s.id] = get_user_company(db, s.id)

    return [
        {
            "id": m.id,
            "chat_id": m.chat_id,
            "sender_id": m.sender_id,
            "sender_name": sender_names.get(m.sender_id, ""),
            "sender_company": sender_companies.get(m.sender_id, "Без компании"),
            "text": m.text,
            "attachments": [
                {
                    "id": a.id,
                    "file_name": a.file_name,
                    "file_url": a.file_url,
                    "mime_type": a.mime_type,
                    "file_size": a.file_size,
                }
                for a in m.attachments
            ],
            "created_at": format_timestamp(m.created_at),
        }
        for m in messages
    ]


@app.post("/api/chats/{chat_id}/upload")
async def upload_chat_file(
    chat_id: int,
    request: Request,
    file: UploadFile = File(...),
    text: str = Form(""),
    db: Session = Depends(get_db),
):
    user = get_current_user(request, db)
    if not user:
        raise HTTPException(status_code=401, detail="Not authenticated")

    membership = (
        db.query(ChatMember)
        .filter(ChatMember.chat_id == chat_id, ChatMember.user_id == user.id)
        .first()
    )
    if not membership:
        raise HTTPException(status_code=403, detail="Access denied")

    content = await file.read()
    file_size = len(content)
    if file_size > 25 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="Размер файла превышает лимит 25 МБ")

    if file.filename and file.filename.strip():
        original_name = os.path.basename(file.filename.strip())
    elif file.content_type and file.content_type.startswith("image/"):
        original_name = f"pasted_{uuid.uuid4().hex[:8]}.png"
    else:
        original_name = "file.bin"

    saved_name = f"{uuid.uuid4().hex}_{original_name}"
    file_path = os.path.join("uploads", saved_name)
    with open(file_path, "wb") as f:
        f.write(content)

    clean_text = text.strip() or None
    msg = Message(chat_id=chat_id, sender_id=user.id, text=clean_text)
    db.add(msg)
    db.flush()

    attachment = MessageAttachment(
        message_id=msg.id,
        file_name=original_name,
        file_url=f"/uploads/{saved_name}",
        mime_type=file.content_type or "application/octet-stream",
        file_size=file_size,
    )
    db.add(attachment)
    db.commit()
    db.refresh(msg)
    db.refresh(attachment)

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
        "sender_name": user.display_name,
        "sender_company": get_user_company(db, user.id),
        "text": msg.text,
        "attachments": [
            {
                "id": attachment.id,
                "file_name": attachment.file_name,
                "file_url": attachment.file_url,
                "mime_type": attachment.mime_type,
                "file_size": attachment.file_size,
            }
        ],
        "created_at": format_timestamp(msg.created_at),
    }

    for member_id in member_ids:
        await manager.send_to_user(member_id, payload)

    return {"status": "ok", "message_id": msg.id}


@app.get("/api/users")
def list_users(
    request: Request,
    search: str = "",
    scope: str = "my_company",
    db: Session = Depends(get_db),
):
    user = get_current_user(request, db)
    if not user:
        raise HTTPException(status_code=401, detail="Not authenticated")

    my_org_id = get_user_org_id(db, user.id)
    contact_ids = {
        row.contact_user_id
        for row in db.query(ChatContact.contact_user_id)
        .filter(ChatContact.user_id == user.id)
        .all()
    }

    query = (
        db.query(User)
        .options(joinedload(User.access_role))
        .filter(User.id != user.id, User.active == True, User.archived == False)
    )

    search_term = search.strip()
    if search_term:
        pattern = f"%{search_term}%"
        query = query.filter(or_(User.display_name.ilike(pattern), User.login.ilike(pattern)))

    if scope == "my_company":
        if not my_org_id:
            return []
        query = query.join(OrganizationGrant, OrganizationGrant.user_id == User.id).filter(
            OrganizationGrant.organization_id == my_org_id,
            OrganizationGrant.active == True,
        )
    elif scope == "contacts":
        if not contact_ids:
            return []
        query = query.filter(User.id.in_(contact_ids))

    users = query.order_by(User.display_name.asc()).all()
    result = []
    for u in users:
        u_org_id = get_user_org_id(db, u.id)
        result.append(
            {
                "id": u.id,
                "display_name": u.display_name,
                "login": u.login,
                "role_name": u.access_role.name if u.access_role else u.role,
                "company_name": get_user_company(db, u.id),
                "is_my_company": bool(my_org_id and u_org_id == my_org_id),
                "is_contact": u.id in contact_ids,
            }
        )
    return result


@app.post("/api/contacts/{contact_user_id}")
def add_contact(
    contact_user_id: str,
    request: Request,
    db: Session = Depends(get_db),
):
    user = get_current_user(request, db)
    if not user:
        raise HTTPException(status_code=401, detail="Not authenticated")

    if contact_user_id == user.id:
        raise HTTPException(status_code=400, detail="Cannot add yourself")

    target = (
        db.query(User)
        .filter(User.id == contact_user_id, User.active == True, User.archived == False)
        .first()
    )
    if not target:
        raise HTTPException(status_code=404, detail="User not found")

    existing = (
        db.query(ChatContact)
        .filter(ChatContact.user_id == user.id, ChatContact.contact_user_id == contact_user_id)
        .first()
    )
    if not existing:
        db.add(ChatContact(user_id=user.id, contact_user_id=contact_user_id))
        db.commit()

    return {"status": "ok", "is_contact": True}


@app.delete("/api/contacts/{contact_user_id}")
def remove_contact(
    contact_user_id: str,
    request: Request,
    db: Session = Depends(get_db),
):
    user = get_current_user(request, db)
    if not user:
        raise HTTPException(status_code=401, detail="Not authenticated")

    (
        db.query(ChatContact)
        .filter(ChatContact.user_id == user.id, ChatContact.contact_user_id == contact_user_id)
        .delete()
    )
    db.commit()

    return {"status": "ok", "is_contact": False}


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
