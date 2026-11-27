import os
import uuid
from fastapi import APIRouter, Request, Form, Depends, HTTPException, UploadFile, File
from sqlalchemy.orm import Session

from chat.router import format_timestamp, get_current_user, get_user_company
from chat.ws import manager
from database import get_db
from models import ChatMember, Message, MessageAttachment

router = APIRouter()


@router.post("/api/chats/{chat_id}/upload")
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
