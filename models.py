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


class Message(Base):
    __tablename__ = "messages"

    id = Column(Integer, primary_key=True, index=True)
    sender_id = Column(String(36), ForeignKey("users.id"), nullable=False)
    receiver_id = Column(String(36), ForeignKey("users.id"), nullable=False)
    text = Column(Text, nullable=False)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False)
