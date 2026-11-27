from datetime import date, datetime, timedelta, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, or_
from sqlalchemy.orm import Session, joinedload

from database import get_db
from models import Order, OrderItem, OrderPayment, User, Warehouse

router = APIRouter(prefix="/api", tags=["orders"])

VALID_STATUSES = {"received", "prepared", "shipped", "revision", "delivered", "paid"}
VALID_PAYMENT_TYPES = {"prepay", "postpay", "mixed"}
VALID_PAYMENT_TERM_TYPES = {"working", "calendar"}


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


def _as_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _format_dt(dt: Optional[datetime]) -> Optional[str]:
    if dt is None:
        return None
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
    if not delivered_at or not payment_term_days or payment_term_days <= 0:
        return {
            "payment_due_date": None,
            "days_left": None,
            "is_overdue": False,
        }

    delivered_date = delivered_at.date()
    if payment_term_type == "calendar":
        due_date = delivered_date + timedelta(days=payment_term_days)
    else:
        due_date = delivered_date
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


def _compute_payment_metrics(order: Order) -> dict:
    total = float(order.total_amount or 0.0)
    paid_amount = round(sum(float(p.amount or 0.0) for p in order.payments), 2)
    remaining_amount = round(max(0.0, total - paid_amount), 2)
    if total > 0:
        payment_progress = round(min(100.0, (paid_amount / total) * 100.0), 1)
    else:
        payment_progress = 0.0

    is_fully_paid = order.status == "paid" or (total > 0 and paid_amount >= total)
    deadline = calculate_payment_deadline(
        delivered_at=order.delivered_at,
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


def _serialize_order_summary(order: Order) -> dict:
    metrics = _compute_payment_metrics(order)
    return {
        "id": order.id,
        "order_number": order.order_number,
        "client_name": order.client_name,
        "client_inn": order.client_inn,
        "warehouse_id": order.warehouse_id,
        "warehouse_name": order.warehouse.name if order.warehouse else None,
        "manager_id": order.manager_id,
        "status": order.status,
        "total_amount": float(order.total_amount or 0.0),
        "payment_type": order.payment_type,
        "payment_term_days": order.payment_term_days,
        "payment_term_type": order.payment_term_type,
        "delivered_at": _format_dt(order.delivered_at),
        "created_at": _format_dt(order.created_at),
        "items_count": len(order.items),
        **metrics,
    }


def _serialize_order_detail(order: Order) -> dict:
    data = _serialize_order_summary(order)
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
    status: str = "received"
    payment_type: str = "postpay"
    payment_term_days: int = Field(default=0, ge=0)
    payment_term_type: str = "working"
    delivered_at: Optional[datetime] = None
    items: list[OrderItemCreate] = Field(default_factory=list)


class OrderUpdate(BaseModel):
    status: Optional[str] = None
    warehouse_id: Optional[int] = None
    payment_type: Optional[str] = None
    payment_term_days: Optional[int] = Field(default=None, ge=0)
    payment_term_type: Optional[str] = None
    delivered_at: Optional[datetime] = None


class OrderPaymentCreate(BaseModel):
    amount: float
    stage: str
    comment: Optional[str] = None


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
    search: Optional[str] = None,
    include_archived: bool = False,
    db: Session = Depends(get_db),
    _: User = Depends(require_current_user),
):
    query = (
        db.query(Order)
        .options(
            joinedload(Order.warehouse),
            joinedload(Order.items),
            joinedload(Order.payments),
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
    return [_serialize_order_summary(order) for order in orders]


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

    warehouse = db.query(Warehouse).filter(Warehouse.id == payload.warehouse_id).first()
    if not warehouse:
        raise HTTPException(status_code=404, detail="Warehouse not found")

    total_amount = round(
        sum(item.quantity * float(item.unit_price) for item in payload.items),
        2,
    )

    max_id = db.query(func.max(Order.id)).scalar() or 0
    order_number = f"ORD-{max_id + 1:04d}"
    while db.query(Order.id).filter(Order.order_number == order_number).first():
        max_id += 1
        order_number = f"ORD-{max_id + 1:04d}"

    delivered_at = payload.delivered_at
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
    return _serialize_order_detail(order)


@router.get("/orders/{order_id}")
def get_order(
    order_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(require_current_user),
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
    return _serialize_order_detail(order)


@router.patch("/orders/{order_id}")
def update_order(
    order_id: int,
    payload: OrderUpdate,
    db: Session = Depends(get_db),
    _: User = Depends(require_current_user),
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

    if payload.status is not None:
        if payload.status not in VALID_STATUSES:
            raise HTTPException(status_code=400, detail="Invalid order status")
        if payload.status == "delivered":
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

    if payload.delivered_at is not None:
        order.delivered_at = payload.delivered_at
    elif order.status == "delivered" and order.delivered_at is None:
        order.delivered_at = datetime.now(timezone.utc)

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
    return _serialize_order_detail(order)


@router.post("/orders/{order_id}/payments", status_code=201)
def add_order_payment(
    order_id: int,
    payload: OrderPaymentCreate,
    db: Session = Depends(get_db),
    _: User = Depends(require_current_user),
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

    paid_amount = round(existing_paid + amount, 2)
    if order.status == "delivered" and total_amount > 0 and paid_amount >= round(total_amount, 2):
        order.status = "paid"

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
    return _serialize_order_detail(order)


@router.delete("/orders/{order_id}")
def delete_order(
    order_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(require_current_user),
):
    order = db.query(Order).filter(Order.id == order_id).first()
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")
    db.delete(order)
    db.commit()
    return {"ok": True, "id": order_id}
