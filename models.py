from datetime import datetime, timezone
from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import relationship
from database import Base


class AccessRole(Base):
    __tablename__ = "access_roles"

    id = Column(String(36), primary_key=True)
    name = Column(String(100), unique=True, nullable=False)


class User(Base):
    __tablename__ = "users"

    id = Column(String(36), primary_key=True)
    login = Column(String(120), unique=True, nullable=False)
    password_hash = Column(String(400), nullable=False)
    display_name = Column(String(200), nullable=False)
    role = Column(String(40), nullable=False)
    active = Column(Boolean, nullable=False)
    archived = Column(Boolean, nullable=False, default=False)
    role_id = Column(String(36), ForeignKey("access_roles.id"), nullable=True)

    access_role = relationship("AccessRole")


class Organization(Base):
    __tablename__ = "organizations"

    id = Column(String(36), primary_key=True)
    inn = Column(String(12), unique=True, nullable=False)
    name = Column(String(200), nullable=False)
    state = Column(String(20), nullable=False)


class OrganizationGrant(Base):
    __tablename__ = "organization_grants"

    organization_id = Column(String(36), ForeignKey("organizations.id"), primary_key=True)
    user_id = Column(String(36), ForeignKey("users.id"), primary_key=True)
    active = Column(Boolean, nullable=False)

    organization = relationship("Organization")
    user = relationship("User")


class Chat(Base):
    __tablename__ = "chats"

    id = Column(Integer, primary_key=True, index=True)
    type = Column(String(20), nullable=False, default="direct")
    name = Column(String(200), nullable=True)
    created_by = Column(String(36), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False)


class ChatMember(Base):
    __tablename__ = "chat_members"

    chat_id = Column(Integer, ForeignKey("chats.id", ondelete="CASCADE"), primary_key=True)
    user_id = Column(String(36), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    is_pinned = Column(Boolean, nullable=False, default=False)
    joined_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False)


class ChatContact(Base):
    __tablename__ = "chat_contacts"

    user_id = Column(String(36), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    contact_user_id = Column(String(36), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False)


class Message(Base):
    __tablename__ = "messages"

    id = Column(Integer, primary_key=True, index=True)
    chat_id = Column(Integer, ForeignKey("chats.id", ondelete="CASCADE"), nullable=True)
    sender_id = Column(String(36), ForeignKey("users.id"), nullable=False)
    receiver_id = Column(String(36), ForeignKey("users.id"), nullable=True)
    text = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False)

    attachments = relationship("MessageAttachment", cascade="all, delete-orphan")


class MessageAttachment(Base):
    __tablename__ = "message_attachments"

    id = Column(Integer, primary_key=True, index=True)
    message_id = Column(Integer, ForeignKey("messages.id", ondelete="CASCADE"), nullable=False)
    file_name = Column(String(255), nullable=False)
    file_url = Column(String(500), nullable=False)
    mime_type = Column(String(100), nullable=False)
    file_size = Column(Integer, nullable=False, default=0)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False)
