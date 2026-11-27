import os
import secrets
from datetime import date, datetime, timedelta, timezone
from typing import Annotated, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.security import APIKeyHeader
from pydantic import BaseModel, BeforeValidator, ConfigDict, Field
from sqlalchemy import and_, bindparam, func, literal_column, or_, text
from sqlalchemy.orm import Session, joinedload, object_session

from database import get_db
from models import Order, OrderItem, OrderPayment, Organization, User, Warehouse

router = APIRouter(prefix="/api", tags=["orders"])
external_router = APIRouter(prefix="/api/v1/external", tags=["External API"])

api_key_header = APIKeyHeader(name="X-API-Key", auto_error=False)

VALID_STATUSES = {"received", "prepared", "shipped", "revision", "delivered", "paid"}
VALID_PAYMENT_TYPES = {"prepay", "postpay", "mixed"}
VALID_PAYMENT_TERM_TYPES = {"working", "calendar"}
VALID_PAYMENT_TRIGGER_STATUSES = {"shipped", "delivered"}
OWNER_ROLES = {"owner", "admin", "director", "head", "руководитель"}


def _coerce_optional_str(value: object) -> Optional[str]:
    if value is None:
        return None
    text_value = str(value).strip()
    return text_value or None


OptionalIdStr = Annotated[Optional[str], BeforeValidator(_coerce_optional_str)]


def require_api_key(api_key: Optional[str] = Depends(api_key_header)) -> str:
    expected_key = os.getenv("CRM_API_KEY", "dev-crm-api-key")
    if not api_key or not secrets.compare_digest(api_key, expected_key):
        raise HTTPException(status_code=401, detail="Invalid or missing API key")
    return api_key


def require_current_user(request: Request, db: Session = Depends(get_db)) -> User:
    user_id = request.cookies.get("user_id")
    if not user_id:
        raise HTTPException(status_code=401, detail="Not authenticated")
    user = (
        db.query(User)
        .filter(User.id == user_id, User.active == True, User.archived == False)
        .first()
    )
    if not user:
        raise HTTPException(status_code=401, detail="Not authenticated")
    return user


def _is_owner_or_head(user: User) -> bool:
    return (user.role or "").strip().lower() in OWNER_ROLES


def _as_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    if isinstance(dt, str):
        dt = datetime.fromisoformat(dt.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _format_dt(dt: Optional[datetime]) -> Optional[str]:
    if dt is None:
        return None
    if isinstance(dt, str):
        dt = datetime.fromisoformat(dt.replace("Z", "+00:00"))
    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc)
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _count_working_days(start: date, end: date) -> int:
    """Count working days (Mon-Fri) strictly after `start` up to and including `end`."""
    if end == start:
        return 0
    step = 1 if end > start else -1
    cur = start
    count = 0
    while cur != end:
        cur += timedelta(days=step)
        if cur.weekday() < 5:
            count += step
    return count


def calculate_payment_deadline(
    delivered_at: Optional[datetime],
    payment_term_days: int,
    payment_term_type: str,
    is_fully_paid: bool,
) -> dict:
    trigger_dt = _as_utc(delivered_at)
    if not trigger_dt or not payment_term_days or payment_term_days <= 0:
        return {
            "payment_due_date": None,
            "days_left": None,
            "is_overdue": False,
        }

    trigger_date = trigger_dt.date()
    if payment_term_type == "calendar":
        due_date = trigger_date + timedelta(days=payment_term_days)
    else:
        due_date = trigger_date
        added = 0
        while added < payment_term_days:
            due_date += timedelta(days=1)
            if due_date.weekday() < 5:
                added += 1

    today = datetime.now(timezone.utc).date()
    if payment_term_type == "calendar":
        days_left = (due_date - today).days
    else:
        days_left = _count_working_days(today, due_date)

    return {
        "payment_due_date": due_date.isoformat(),
        "days_left": days_left,
        "is_overdue": bool(days_left < 0 and not is_fully_paid),
    }


def _get_orders_v2_map(db: Session, order_ids: list[int]) -> dict[int, dict]:
    if not order_ids:
        return {}
    stmt = text(
        "SELECT o.id, o.assignee_id, o.shipped_at, o.payment_trigger_status, "
        "u.display_name AS assignee_name "
        "FROM orders o "
        "LEFT JOIN users u ON u.id = o.assignee_id "
        "WHERE o.id IN :ids"
    ).bindparams(bindparam("ids", expanding=True))
    rows = db.execute(stmt, {"ids": order_ids}).mappings().all()
    return {row["id"]: dict(row) for row in rows}


def _get_order_v2_fields(db: Session, order_id: int) -> dict:
    return _get_orders_v2_map(db, [order_id]).get(
        order_id,
        {
            "id": order_id,
            "assignee_id": None,
            "assignee_name": None,
            "shipped_at": None,
            "payment_trigger_status": "delivered",
        },
    )


def _update_order_v2_fields(
    db: Session,
    order_id: int,
    assignee_id: Optional[str],
    shipped_at: Optional[datetime],
    payment_trigger_status: str,
) -> None:
    db.execute(
        text(
            "UPDATE orders "
            "SET assignee_id = :assignee_id, "
            "shipped_at = :shipped_at, "
            "payment_trigger_status = :payment_trigger_status "
            "WHERE id = :id"
        ),
        {
            "id": order_id,
            "assignee_id": assignee_id,
            "shipped_at": shipped_at,
            "payment_trigger_status": payment_trigger_status,
        },
    )


def _record_order_history(
    db: Session,
    order_id: int,
    user_id: Optional[str],
    action: str,
    details: Optional[str] = None,
) -> None:
    db.execute(
        text(
            "INSERT INTO order_history (order_id, user_id, action, details) "
            "VALUES (:order_id, :user_id, :action, :details)"
        ),
        {
            "order_id": order_id,
            "user_id": user_id,
            "action": action,
            "details": details,
        },
    )


def _check_order_access(
    db: Session,
    order: Order,
    current_user: User,
    v2_fields: Optional[dict] = None,
) -> dict:
    fields = v2_fields if v2_fields is not None else _get_order_v2_fields(db, order.id)
    if _is_owner_or_head(current_user):
        return fields
    assignee_id = fields.get("assignee_id")
    if assignee_id == current_user.id or (assignee_id is None and order.manager_id == current_user.id):
        return fields
    raise HTTPException(status_code=403, detail="Forbidden")


def _compute_payment_metrics(order: Order, v2_fields: Optional[dict] = None) -> dict:
    if v2_fields is None:
        sess = object_session(order)
        if sess is not None:
            v2_fields = _get_order_v2_fields(sess, order.id)
        else:
            v2_fields = {}

    total = float(order.total_amount or 0.0)
    paid_amount = round(sum(float(p.amount or 0.0) for p in order.payments), 2)
    remaining_amount = round(max(0.0, total - paid_amount), 2)
    if total > 0:
        payment_progress = round(min(100.0, (paid_amount / total) * 100.0), 1)
    else:
        payment_progress = 0.0

    is_fully_paid = order.status == "paid" or (total > 0 and paid_amount >= total)
    trigger_status = (v2_fields or {}).get("payment_trigger_status") or "delivered"
    trigger_dt = (v2_fields or {}).get("shipped_at") if trigger_status == "shipped" else order.delivered_at

    deadline = calculate_payment_deadline(
        delivered_at=trigger_dt,
        payment_term_days=order.payment_term_days or 0,
        payment_term_type=order.payment_term_type or "working",
        is_fully_paid=is_fully_paid,
    )

    return {
        "paid_amount": paid_amount,
        "remaining_amount": remaining_amount,
        "payment_progress": payment_progress,
        **deadline,
    }


def _serialize_order_summary(order: Order, v2_fields: Optional[dict] = None) -> dict:
    if v2_fields is None:
        sess = object_session(order)
        v2_fields = _get_order_v2_fields(sess, order.id) if sess is not None else {}

    metrics = _compute_payment_metrics(order, v2_fields=v2_fields)
    return {
        "id": order.id,
        "order_number": order.order_number,
        "client_name": order.client_name,
        "client_inn": order.client_inn,
        "warehouse_id": order.warehouse_id,
        "warehouse_name": order.warehouse.name if order.warehouse else None,
        "manager_id": order.manager_id,
        "assignee_id": v2_fields.get("assignee_id"),
        "assignee_name": v2_fields.get("assignee_name"),
        "status": order.status,
        "total_amount": float(order.total_amount or 0.0),
        "payment_type": order.payment_type,
        "payment_term_days": order.payment_term_days,
        "payment_term_type": order.payment_term_type,
        "payment_trigger_status": v2_fields.get("payment_trigger_status") or "delivered",
        "shipped_at": _format_dt(v2_fields.get("shipped_at")),
        "delivered_at": _format_dt(order.delivered_at),
        "created_at": _format_dt(order.created_at),
        "items_count": len(order.items),
        **metrics,
    }


def _serialize_order_detail(order: Order, v2_fields: Optional[dict] = None) -> dict:
    data = _serialize_order_summary(order, v2_fields=v2_fields)
    data["items"] = [
        {
            "id": item.id,
            "order_id": item.order_id,
            "name": item.name,
            "quantity": item.quantity,
            "unit_price": float(item.unit_price),
        }
        for item in order.items
    ]
    data["payments"] = [
        {
            "id": payment.id,
            "order_id": payment.order_id,
            "amount": float(payment.amount),
            "stage": payment.stage,
            "paid_at": _format_dt(payment.paid_at),
            "comment": payment.comment,
        }
        for payment in sorted(order.payments, key=lambda p: p.paid_at)
    ]
    return data


class WarehouseCreate(BaseModel):
    name: str
    address: Optional[str] = None


class OrderItemCreate(BaseModel):
    name: str
    quantity: int = Field(default=1, ge=1)
    unit_price: float = Field(ge=0)


class OrderCreate(BaseModel):
    client_name: str
    client_inn: Optional[str] = None
    warehouse_id: int
    manager_id: Optional[str] = None
    assignee_id: OptionalIdStr = None
    status: str = "received"
    payment_type: str = "postpay"
    payment_term_days: int = Field(default=0, ge=0)
    payment_term_type: str = "working"
    payment_trigger_status: str = "delivered"
    shipped_at: Optional[datetime] = None
    delivered_at: Optional[datetime] = None
    items: list[OrderItemCreate] = Field(default_factory=list)


class OrderUpdate(BaseModel):
    status: Optional[str] = None
    warehouse_id: Optional[int] = None
    assignee_id: OptionalIdStr = None
    payment_type: Optional[str] = None
    payment_term_days: Optional[int] = Field(default=None, ge=0)
    payment_term_type: Optional[str] = None
    payment_trigger_status: Optional[str] = None
    shipped_at: Optional[datetime] = None
    delivered_at: Optional[datetime] = None


class OrderPaymentCreate(BaseModel):
    amount: float
    stage: str
    comment: Optional[str] = None


class ExternalOrderItemCreate(BaseModel):
    name: str = Field(..., min_length=1, description="Наименование товара или услуги")
    quantity: int = Field(default=1, ge=1, description="Количество единиц")
    unit_price: float = Field(..., ge=0, description="Цена за единицу")


class ExternalOrderCreate(BaseModel):
    client_name: Optional[str] = Field(
        default=None,
        description="Название клиента или компании (обязательно, если не указан client_id)",
    )
    client_id: Optional[str] = Field(
        default=None,
        description="Идентификатор клиента/организации во внешней системе или CRM",
    )
    warehouse_id: Optional[int] = Field(
        default=None,
        description="ID склада отгрузки. Если не передан, выбирается первый доступный склад",
    )
    assignee_id: OptionalIdStr = Field(
        default=None,
        description="ID ответственного сотрудника (пользователя CRM)",
    )
    comment: Optional[str] = Field(
        default=None,
        description="Комментарий к заказу из внешней системы",
    )
    payment_type: str = Field(
        default="postpay",
        description="Условия оплаты: prepay (предоплата), postpay (постоплата), mixed (смешанная)",
    )
    payment_term_days: int = Field(
        default=0,
        ge=0,
        description="Срок оплаты в днях",
    )
    payment_term_type: str = Field(
        default="working",
        description="Тип дней срока оплаты: working (рабочие) или calendar (календарные)",
    )
    payment_trigger_status: str = Field(
        default="delivered",
        description="От какого статуса считать срок оплаты: shipped (отправлен) или delivered (доставлен)",
    )
    items: list[ExternalOrderItemCreate] = Field(
        ...,
        min_length=1,
        description="Список позиций заказа",
    )

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "client_name": "ООО Ромашка",
                "warehouse_id": 1,
                "assignee_id": "9a7a4d8d-db92-4def-b77f-88923c654044",
                "comment": "Срочная отгрузка со склада",
                "payment_type": "postpay",
                "payment_term_days": 14,
                "payment_term_type": "working",
                "payment_trigger_status": "delivered",
                "items": [
                    {"name": "Фильтр масляный", "quantity": 10, "unit_price": 1250.0},
                    {"name": "Колодки тормозные", "quantity": 4, "unit_price": 3400.0},
                ],
            }
        }
    )


class ExternalOrderCreateResponse(BaseModel):
    id: int = Field(..., description="Внутренний ID созданного заказа")
    order_number: str = Field(..., description="Уникальный номер заказа")
    status: str = Field(..., description="Текущий статус заказа")
    assignee_id: Optional[str] = Field(default=None, description="ID ответственного сотрудника")
    total_amount: float = Field(..., description="Общая сумма заказа")

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "id": 42,
                "order_number": "ORD-0042",
                "status": "received",
                "assignee_id": "9a7a4d8d-db92-4def-b77f-88923c654044",
                "total_amount": 26100.0,
            }
        }
    )


class ExternalOrderStatusResponse(BaseModel):
    order_number: str = Field(..., description="Уникальный номер заказа")
    status: str = Field(..., description="Текущий статус заказа")
    assignee_id: Optional[str] = Field(default=None, description="ID ответственного сотрудника")
    assignee_name: Optional[str] = Field(default=None, description="Имя ответственного сотрудника")
    total_amount: float = Field(..., description="Общая сумма заказа")
    paid_amount: float = Field(..., description="Оплаченная сумма")
    remaining_amount: float = Field(..., description="Остаток к оплате")
    payment_trigger_status: str = Field(
        default="delivered",
        description="От какого статуса считается срок оплаты (shipped или delivered)",
    )
    shipped_at: Optional[str] = Field(default=None, description="Дата отправки (ISO 8601)")
    delivered_at: Optional[str] = Field(default=None, description="Дата доставки (ISO 8601)")
    payment_due_date: Optional[str] = Field(default=None, description="Дедлайн оплаты (YYYY-MM-DD)")
    days_left: Optional[int] = Field(default=None, description="Остаток дней до дедлайна оплаты")
    is_overdue: bool = Field(default=False, description="Просрочена ли оплата")

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "order_number": "ORD-0042",
                "status": "delivered",
                "assignee_id": "9a7a4d8d-db92-4def-b77f-88923c654044",
                "assignee_name": "ТЕСТ Менеджер",
                "total_amount": 26100.0,
                "paid_amount": 13050.0,
                "remaining_amount": 13050.0,
                "payment_trigger_status": "delivered",
                "shipped_at": "2026-11-20T10:00:00Z",
                "delivered_at": "2026-11-22T14:30:00Z",
                "payment_due_date": "2026-12-10",
                "days_left": 9,
                "is_overdue": False,
            }
        }
    )


class ExternalManagerResponse(BaseModel):
    id: str = Field(..., description="Уникальный ID сотрудника (используется как assignee_id)")
    name: str = Field(..., description="Отображаемое имя сотрудника")
    email: Optional[str] = Field(default=None, description="Email сотрудника")
    role: str = Field(..., description="Роль сотрудника в CRM")

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "id": "9a7a4d8d-db92-4def-b77f-88923c654044",
                "name": "ТЕСТ Менеджер",
                "email": "manager@example.com",
                "role": "manager",
            }
        }
    )


def _generate_order_number(db: Session) -> str:
    max_id = db.query(func.max(Order.id)).scalar() or 0
    order_number = f"ORD-{max_id + 1:04d}"
    while db.query(Order.id).filter(Order.order_number == order_number).first():
        max_id += 1
        order_number = f"ORD-{max_id + 1:04d}"
    return order_number


def _resolve_user(db: Session, user_id: str) -> User:
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="Assignee user not found")
    return user


@router.get("/warehouses")
def list_warehouses(
    db: Session = Depends(get_db),
    _: User = Depends(require_current_user),
):
    warehouses = db.query(Warehouse).order_by(Warehouse.id.asc()).all()
    return [
        {"id": w.id, "name": w.name, "address": w.address}
        for w in warehouses
    ]


@router.post("/warehouses", status_code=201)
def create_warehouse(
    payload: WarehouseCreate,
    db: Session = Depends(get_db),
    _: User = Depends(require_current_user),
):
    name = payload.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="Warehouse name is required")
    existing = db.query(Warehouse).filter(Warehouse.name == name).first()
    if existing:
        raise HTTPException(status_code=400, detail="Warehouse with this name already exists")

    warehouse = Warehouse(name=name, address=payload.address.strip() if payload.address else None)
    db.add(warehouse)
    db.commit()
    db.refresh(warehouse)
    return {"id": warehouse.id, "name": warehouse.name, "address": warehouse.address}


@router.get("/orders")
def list_orders(
    status: Optional[str] = None,
    warehouse_id: Optional[int] = None,
    assignee_id: Optional[str] = None,
    search: Optional[str] = None,
    include_archived: bool = False,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_current_user),
):
    query = (
        db.query(Order)
        .options(
            joinedload(Order.warehouse),
            joinedload(Order.items),
            joinedload(Order.payments),
        )
    )

    if _is_owner_or_head(current_user):
        if assignee_id and assignee_id.strip():
            query = query.filter(literal_column("orders.assignee_id") == assignee_id.strip())
    else:
        query = query.filter(
            or_(
                literal_column("orders.assignee_id") == current_user.id,
                and_(
                    literal_column("orders.assignee_id").is_(None),
                    Order.manager_id == current_user.id,
                ),
            )
        )

    if status:
        query = query.filter(Order.status == status)
    if warehouse_id is not None:
        query = query.filter(Order.warehouse_id == warehouse_id)
    if search:
        term = f"%{search.strip()}%"
        query = query.filter(
            or_(
                Order.order_number.ilike(term),
                Order.client_name.ilike(term),
            )
        )

    if not include_archived:
        query = query.filter(Order.status != "paid")

    orders = query.order_by(Order.created_at.desc()).all()
    v2_map = _get_orders_v2_map(db, [o.id for o in orders])
    return [_serialize_order_summary(order, v2_fields=v2_map.get(order.id)) for order in orders]


@router.post("/orders", status_code=201)
def create_order(
    payload: OrderCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_current_user),
):
    if payload.status not in VALID_STATUSES:
        raise HTTPException(status_code=400, detail="Invalid order status")
    if payload.payment_type not in VALID_PAYMENT_TYPES:
        raise HTTPException(status_code=400, detail="Invalid payment type")
    if payload.payment_term_type not in VALID_PAYMENT_TERM_TYPES:
        raise HTTPException(status_code=400, detail="Invalid payment term type")
    if payload.payment_trigger_status not in VALID_PAYMENT_TRIGGER_STATUSES:
        raise HTTPException(status_code=400, detail="Invalid payment trigger status")

    warehouse = db.query(Warehouse).filter(Warehouse.id == payload.warehouse_id).first()
    if not warehouse:
        raise HTTPException(status_code=404, detail="Warehouse not found")

    assignee_id = payload.assignee_id
    if assignee_id is not None:
        _resolve_user(db, assignee_id)

    total_amount = round(
        sum(item.quantity * float(item.unit_price) for item in payload.items),
        2,
    )

    order_number = _generate_order_number(db)

    shipped_at = _as_utc(payload.shipped_at)
    if payload.status == "shipped" and shipped_at is None:
        shipped_at = datetime.now(timezone.utc)

    delivered_at = _as_utc(payload.delivered_at)
    if payload.status == "delivered" and delivered_at is None:
        delivered_at = datetime.now(timezone.utc)

    order = Order(
        order_number=order_number,
        client_name=payload.client_name.strip(),
        client_inn=payload.client_inn.strip() if payload.client_inn else None,
        warehouse_id=payload.warehouse_id,
        manager_id=payload.manager_id or current_user.id,
        status=payload.status,
        total_amount=total_amount,
        payment_type=payload.payment_type,
        payment_term_days=payload.payment_term_days,
        payment_term_type=payload.payment_term_type,
        delivered_at=delivered_at,
    )
    db.add(order)
    db.flush()

    for item in payload.items:
        db.add(
            OrderItem(
                order_id=order.id,
                name=item.name.strip(),
                quantity=item.quantity,
                unit_price=float(item.unit_price),
            )
        )

    _update_order_v2_fields(
        db,
        order_id=order.id,
        assignee_id=assignee_id,
        shipped_at=shipped_at,
        payment_trigger_status=payload.payment_trigger_status,
    )
    _record_order_history(
        db,
        order_id=order.id,
        user_id=current_user.id,
        action="created",
        details=f"Создан заказ {order_number} на сумму {total_amount:.2f} ₽",
    )

    db.commit()
    order = (
        db.query(Order)
        .options(
            joinedload(Order.warehouse),
            joinedload(Order.items),
            joinedload(Order.payments),
        )
        .filter(Order.id == order.id)
        .first()
    )
    v2_fields = _get_order_v2_fields(db, order.id)
    return _serialize_order_detail(order, v2_fields=v2_fields)


@router.get("/orders/{order_id}")
def get_order(
    order_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_current_user),
):
    order = (
        db.query(Order)
        .options(
            joinedload(Order.warehouse),
            joinedload(Order.items),
            joinedload(Order.payments),
        )
        .filter(Order.id == order_id)
        .first()
    )
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")
    v2_fields = _check_order_access(db, order, current_user)
    return _serialize_order_detail(order, v2_fields=v2_fields)


@router.patch("/orders/{order_id}")
def update_order(
    order_id: int,
    payload: OrderUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_current_user),
):
    order = (
        db.query(Order)
        .options(
            joinedload(Order.warehouse),
            joinedload(Order.items),
            joinedload(Order.payments),
        )
        .filter(Order.id == order_id)
        .first()
    )
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")

    v2_fields = _check_order_access(db, order, current_user)

    old_status = order.status
    old_assignee_id = v2_fields.get("assignee_id")
    old_assignee_name = v2_fields.get("assignee_name")
    old_payment_type = order.payment_type
    old_term_days = order.payment_term_days
    old_term_type = order.payment_term_type
    old_trigger_status = v2_fields.get("payment_trigger_status") or "delivered"
    old_shipped_at = _as_utc(v2_fields.get("shipped_at"))
    old_delivered_at = _as_utc(order.delivered_at)

    new_assignee_id = old_assignee_id
    new_assignee_name = old_assignee_name
    new_shipped_at = old_shipped_at
    new_trigger_status = old_trigger_status

    if "assignee_id" in payload.model_fields_set:
        if payload.assignee_id is None:
            new_assignee_id = None
            new_assignee_name = None
        else:
            assignee_user = _resolve_user(db, payload.assignee_id)
            new_assignee_id = assignee_user.id
            new_assignee_name = assignee_user.display_name

    if payload.status is not None:
        if payload.status not in VALID_STATUSES:
            raise HTTPException(status_code=400, detail="Invalid order status")
        if payload.status == "shipped":
            if payload.shipped_at is None and new_shipped_at is None:
                new_shipped_at = datetime.now(timezone.utc)
            order.status = "shipped"
        elif payload.status == "delivered":
            if payload.delivered_at is None and order.delivered_at is None:
                order.delivered_at = datetime.now(timezone.utc)
            total_amount = round(float(order.total_amount or 0.0), 2)
            paid_amount = round(sum(float(p.amount or 0.0) for p in order.payments), 2)
            if total_amount > 0 and paid_amount >= total_amount:
                order.status = "paid"
            else:
                order.status = "delivered"
        else:
            order.status = payload.status

    if payload.warehouse_id is not None:
        warehouse = db.query(Warehouse).filter(Warehouse.id == payload.warehouse_id).first()
        if not warehouse:
            raise HTTPException(status_code=404, detail="Warehouse not found")
        order.warehouse_id = payload.warehouse_id

    if payload.payment_type is not None:
        if payload.payment_type not in VALID_PAYMENT_TYPES:
            raise HTTPException(status_code=400, detail="Invalid payment type")
        order.payment_type = payload.payment_type

    if payload.payment_term_days is not None:
        order.payment_term_days = payload.payment_term_days

    if payload.payment_term_type is not None:
        if payload.payment_term_type not in VALID_PAYMENT_TERM_TYPES:
            raise HTTPException(status_code=400, detail="Invalid payment term type")
        order.payment_term_type = payload.payment_term_type

    if payload.payment_trigger_status is not None:
        if payload.payment_trigger_status not in VALID_PAYMENT_TRIGGER_STATUSES:
            raise HTTPException(status_code=400, detail="Invalid payment trigger status")
        new_trigger_status = payload.payment_trigger_status

    if payload.shipped_at is not None:
        new_shipped_at = _as_utc(payload.shipped_at)
    elif "shipped_at" in payload.model_fields_set and payload.status is None:
        new_shipped_at = None
        if order.status == "shipped":
            new_shipped_at = datetime.now(timezone.utc)
    elif order.status == "shipped" and new_shipped_at is None:
        new_shipped_at = datetime.now(timezone.utc)

    if payload.delivered_at is not None:
        order.delivered_at = _as_utc(payload.delivered_at)
    elif "delivered_at" in payload.model_fields_set and payload.status is None:
        order.delivered_at = None
        if order.status == "delivered":
            order.delivered_at = datetime.now(timezone.utc)
    elif order.status == "delivered" and order.delivered_at is None:
        order.delivered_at = datetime.now(timezone.utc)

    _update_order_v2_fields(
        db,
        order_id=order.id,
        assignee_id=new_assignee_id,
        shipped_at=new_shipped_at,
        payment_trigger_status=new_trigger_status,
    )

    if order.status != old_status:
        _record_order_history(
            db,
            order_id=order.id,
            user_id=current_user.id,
            action="status_changed",
            details=f"Статус изменён: {old_status} -> {order.status}",
        )

    if new_assignee_id != old_assignee_id:
        old_label = old_assignee_name or old_assignee_id or "Не назначен"
        new_label = new_assignee_name or new_assignee_id or "Не назначен"
        _record_order_history(
            db,
            order_id=order.id,
            user_id=current_user.id,
            action="assignee_changed",
            details=f"Ответственный изменён: {old_label} -> {new_label}",
        )

    terms_changes = []
    if order.payment_type != old_payment_type:
        terms_changes.append(f"тип оплаты: {old_payment_type} -> {order.payment_type}")
    if order.payment_term_days != old_term_days:
        terms_changes.append(f"срок оплаты (дн.): {old_term_days} -> {order.payment_term_days}")
    if order.payment_term_type != old_term_type:
        terms_changes.append(f"тип дней: {old_term_type} -> {order.payment_term_type}")
    if new_trigger_status != old_trigger_status:
        terms_changes.append(f"триггер таймера: {old_trigger_status} -> {new_trigger_status}")
    if _format_dt(new_shipped_at) != _format_dt(old_shipped_at):
        terms_changes.append(
            f"дата отправки: {_format_dt(old_shipped_at) or '—'} -> {_format_dt(new_shipped_at) or '—'}"
        )
    if _format_dt(order.delivered_at) != _format_dt(old_delivered_at):
        terms_changes.append(
            f"дата доставки: {_format_dt(old_delivered_at) or '—'} -> {_format_dt(order.delivered_at) or '—'}"
        )
    if terms_changes:
        _record_order_history(
            db,
            order_id=order.id,
            user_id=current_user.id,
            action="terms_updated",
            details="Обновлены условия/таймер: " + "; ".join(terms_changes),
        )

    db.commit()
    db.refresh(order)
    order = (
        db.query(Order)
        .options(
            joinedload(Order.warehouse),
            joinedload(Order.items),
            joinedload(Order.payments),
        )
        .filter(Order.id == order.id)
        .first()
    )
    updated_v2 = _get_order_v2_fields(db, order.id)
    return _serialize_order_detail(order, v2_fields=updated_v2)


@router.get("/orders/{order_id}/history")
def get_order_history(
    order_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_current_user),
):
    order = db.query(Order).filter(Order.id == order_id).first()
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")

    _check_order_access(db, order, current_user)

    rows = db.execute(
        text(
            "SELECT h.id, h.order_id, h.user_id, u.display_name AS user_name, "
            "h.action, h.details, h.created_at "
            "FROM order_history h "
            "LEFT JOIN users u ON u.id = h.user_id "
            "WHERE h.order_id = :order_id "
            "ORDER BY h.created_at ASC, h.id ASC"
        ),
        {"order_id": order_id},
    ).mappings().all()

    return [
        {
            "id": row["id"],
            "order_id": row["order_id"],
            "user_id": row["user_id"],
            "user_name": row["user_name"] or ("Внешняя система" if row["user_id"] is None else None),
            "action": row["action"],
            "details": row["details"],
            "created_at": _format_dt(row["created_at"]),
        }
        for row in rows
    ]


@router.post("/orders/{order_id}/payments", status_code=201)
def add_order_payment(
    order_id: int,
    payload: OrderPaymentCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_current_user),
):
    order = (
        db.query(Order)
        .options(
            joinedload(Order.warehouse),
            joinedload(Order.items),
            joinedload(Order.payments),
        )
        .filter(Order.id == order_id)
        .first()
    )
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")

    _check_order_access(db, order, current_user)

    amount = float(payload.amount)
    stage = payload.stage.strip()
    if amount <= 0:
        raise HTTPException(status_code=400, detail="Сумма оплаты должна быть больше 0")

    total_amount = float(order.total_amount or 0.0)
    existing_paid = sum(float(p.amount or 0.0) for p in order.payments)
    remaining_amount = round(max(0.0, total_amount - existing_paid), 2)

    if stage == "Предоплата 50%" and total_amount > 0:
        min_amount = round(total_amount * 0.5, 2)
        if amount < min_amount:
            raise HTTPException(
                status_code=400,
                detail=f"Для этапа «Предоплата 50%» сумма должна быть не меньше {min_amount} ₽",
            )
    elif stage == "Полная оплата 100%" and total_amount > 0:
        if amount < remaining_amount:
            raise HTTPException(
                status_code=400,
                detail=f"Для этапа «Полная оплата 100%» сумма должна быть не меньше остатка ({remaining_amount} ₽)",
            )

    payment = OrderPayment(
        order_id=order.id,
        amount=amount,
        stage=stage,
        comment=payload.comment.strip() if payload.comment else None,
    )
    db.add(payment)
    db.flush()

    _record_order_history(
        db,
        order_id=order.id,
        user_id=current_user.id,
        action="payment_added",
        details=f"Внесена оплата {amount:.2f} ₽ ({stage})",
    )

    paid_amount = round(existing_paid + amount, 2)
    if order.status == "delivered" and total_amount > 0 and paid_amount >= round(total_amount, 2):
        order.status = "paid"
        _record_order_history(
            db,
            order_id=order.id,
            user_id=current_user.id,
            action="status_changed",
            details="Статус изменён: delivered -> paid",
        )

    db.commit()
    order = (
        db.query(Order)
        .options(
            joinedload(Order.warehouse),
            joinedload(Order.items),
            joinedload(Order.payments),
        )
        .filter(Order.id == order.id)
        .first()
    )
    v2_fields = _get_order_v2_fields(db, order.id)
    return _serialize_order_detail(order, v2_fields=v2_fields)


@router.delete("/orders/{order_id}")
def delete_order(
    order_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_current_user),
):
    order = db.query(Order).filter(Order.id == order_id).first()
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")
    _check_order_access(db, order, current_user)
    db.delete(order)
    db.commit()
    return {"ok": True, "id": order_id}


@external_router.post(
    "/orders",
    status_code=201,
    summary="Создать заказ из внешней системы",
    response_model=ExternalOrderCreateResponse,
)
def create_external_order(
    payload: ExternalOrderCreate,
    db: Session = Depends(get_db),
    _: str = Depends(require_api_key),
):
    if payload.payment_type not in VALID_PAYMENT_TYPES:
        raise HTTPException(status_code=400, detail="Invalid payment type")
    if payload.payment_term_type not in VALID_PAYMENT_TERM_TYPES:
        raise HTTPException(status_code=400, detail="Invalid payment term type")
    if payload.payment_trigger_status not in VALID_PAYMENT_TRIGGER_STATUSES:
        raise HTTPException(status_code=400, detail="Invalid payment trigger status")

    resolved_client_name = payload.client_name.strip() if payload.client_name else ""
    resolved_client_inn = None
    if not resolved_client_name and payload.client_id:
        client_id_str = payload.client_id.strip()
        if client_id_str:
            org = db.query(Organization).filter(Organization.id == client_id_str).first()
            if org:
                resolved_client_name = org.name
                resolved_client_inn = org.inn
            else:
                resolved_client_name = client_id_str

    if not resolved_client_name:
        raise HTTPException(status_code=400, detail="client_name or client_id is required")

    if payload.warehouse_id is not None:
        warehouse = db.query(Warehouse).filter(Warehouse.id == payload.warehouse_id).first()
        if not warehouse:
            raise HTTPException(status_code=404, detail="Warehouse not found")
    else:
        warehouse = db.query(Warehouse).order_by(Warehouse.id.asc()).first()
        if not warehouse:
            raise HTTPException(status_code=404, detail="No warehouses available")

    assignee_id = payload.assignee_id
    if assignee_id is not None:
        _resolve_user(db, assignee_id)

    total_amount = round(
        sum(item.quantity * float(item.unit_price) for item in payload.items),
        2,
    )
    order_number = _generate_order_number(db)

    order = Order(
        order_number=order_number,
        client_name=resolved_client_name,
        client_inn=resolved_client_inn,
        warehouse_id=warehouse.id,
        status="received",
        total_amount=total_amount,
        payment_type=payload.payment_type,
        payment_term_days=payload.payment_term_days,
        payment_term_type=payload.payment_term_type,
    )
    db.add(order)
    db.flush()

    for item in payload.items:
        db.add(
            OrderItem(
                order_id=order.id,
                name=item.name.strip(),
                quantity=item.quantity,
                unit_price=float(item.unit_price),
            )
        )

    _update_order_v2_fields(
        db,
        order_id=order.id,
        assignee_id=assignee_id,
        shipped_at=None,
        payment_trigger_status=payload.payment_trigger_status,
    )
    _record_order_history(
        db,
        order_id=order.id,
        user_id=None,
        action="created",
        details=f"Создан заказ {order_number} из внешней системы на сумму {total_amount:.2f} ₽",
    )

    db.commit()
    db.refresh(order)
    return ExternalOrderCreateResponse(
        id=order.id,
        order_number=order.order_number,
        status=order.status,
        assignee_id=assignee_id,
        total_amount=float(order.total_amount or 0.0),
    )


@external_router.get(
    "/orders/{order_number}",
    summary="Получить статус заказа по номеру",
    response_model=ExternalOrderStatusResponse,
)
def get_external_order_status(
    order_number: str,
    db: Session = Depends(get_db),
    _: str = Depends(require_api_key),
):
    order = (
        db.query(Order)
        .options(joinedload(Order.payments))
        .filter(Order.order_number == order_number)
        .first()
    )
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")

    v2_fields = _get_order_v2_fields(db, order.id)
    metrics = _compute_payment_metrics(order, v2_fields=v2_fields)
    return ExternalOrderStatusResponse(
        order_number=order.order_number,
        status=order.status,
        assignee_id=v2_fields.get("assignee_id"),
        assignee_name=v2_fields.get("assignee_name"),
        total_amount=float(order.total_amount or 0.0),
        paid_amount=metrics["paid_amount"],
        remaining_amount=metrics["remaining_amount"],
        payment_trigger_status=v2_fields.get("payment_trigger_status") or "delivered",
        shipped_at=_format_dt(v2_fields.get("shipped_at")),
        delivered_at=_format_dt(order.delivered_at),
        payment_due_date=metrics["payment_due_date"],
        days_left=metrics["days_left"],
        is_overdue=metrics["is_overdue"],
    )


@external_router.get(
    "/managers",
    summary="Получить список менеджеров и их ID",
    response_model=list[ExternalManagerResponse],
)
def list_external_managers(
    db: Session = Depends(get_db),
    _: str = Depends(require_api_key),
):
    rows = db.execute(
        text(
            "SELECT id, display_name, email, role "
            "FROM users "
            "WHERE active = TRUE AND archived = FALSE "
            "ORDER BY display_name ASC"
        )
    ).mappings().all()

    return [
        ExternalManagerResponse(
            id=row["id"],
            name=row["display_name"],
            email=row["email"] or None,
            role=row["role"],
        )
        for row in rows
    ]
