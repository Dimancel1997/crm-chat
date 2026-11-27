from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session, joinedload

from database import get_db
from models import Order, OrganizationGrant, User, Warehouse
from orders import _compute_payment_metrics

router = APIRouter()
templates = Jinja2Templates(directory="templates")


def _get_authenticated_user(request: Request, db: Session) -> Optional[User]:
    user_id = request.cookies.get("user_id")
    if not user_id:
        return None
    return (
        db.query(User)
        .filter(User.id == user_id, User.active == True, User.archived == False)
        .first()
    )


def require_owner(request: Request, db: Session = Depends(get_db)) -> User:
    user = _get_authenticated_user(request, db)
    if not user:
        raise HTTPException(status_code=401, detail="Not authenticated")
    if user.role != "owner":
        raise HTTPException(status_code=403, detail="Forbidden")
    return user


class WarehouseCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=200)
    address: Optional[str] = Field(default=None, max_length=500)


@router.get("/admin")
def admin_page(request: Request, embed: Optional[str] = None, db: Session = Depends(get_db)):
    user = _get_authenticated_user(request, db)
    if not user:
        return RedirectResponse(url="/login", status_code=303)
    if user.role != "owner":
        raise HTTPException(status_code=403, detail="Forbidden")

    return templates.TemplateResponse(
        request=request,
        name="admin.html",
        context={
            "current_user": user,
            "embed": embed == "1",
        },
    )


@router.get("/api/admin/stats")
def get_admin_stats(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_owner),
):
    orders = db.query(Order).options(joinedload(Order.payments)).all()

    in_work_count = 0
    total_amount = 0.0
    paid_amount = 0.0
    remaining_amount = 0.0
    overdue_count = 0

    for order in orders:
        if order.status != "paid":
            in_work_count += 1
        metrics = _compute_payment_metrics(order)
        total_amount += float(order.total_amount or 0.0)
        paid_amount += metrics["paid_amount"]
        remaining_amount += metrics["remaining_amount"]
        if metrics["is_overdue"]:
            overdue_count += 1

    return {
        "in_work_count": in_work_count,
        "total_amount": round(total_amount, 2),
        "paid_amount": round(paid_amount, 2),
        "remaining_amount": round(remaining_amount, 2),
        "overdue_count": overdue_count,
    }


@router.get("/api/admin/warehouses")
def list_admin_warehouses(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_owner),
):
    warehouses = db.query(Warehouse).order_by(Warehouse.id).all()
    return [
        {
            "id": w.id,
            "name": w.name,
            "address": w.address,
        }
        for w in warehouses
    ]


@router.post("/api/admin/warehouses", status_code=201)
def create_admin_warehouse(
    payload: WarehouseCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_owner),
):
    name = payload.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="Название склада не может быть пустым")

    existing = db.query(Warehouse).filter(Warehouse.name == name).first()
    if existing:
        raise HTTPException(status_code=400, detail="Склад с таким названием уже существует")

    address = payload.address.strip() if payload.address else None
    warehouse = Warehouse(name=name, address=address or None)
    db.add(warehouse)
    db.commit()
    db.refresh(warehouse)
    return {
        "id": warehouse.id,
        "name": warehouse.name,
        "address": warehouse.address,
    }


@router.delete("/api/admin/warehouses/{warehouse_id}")
def delete_admin_warehouse(
    warehouse_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_owner),
):
    warehouse = db.query(Warehouse).filter(Warehouse.id == warehouse_id).first()
    if not warehouse:
        raise HTTPException(status_code=404, detail="Склад не найден")

    linked_orders = db.query(Order).filter(Order.warehouse_id == warehouse_id).count()
    if linked_orders > 0:
        raise HTTPException(
            status_code=400,
            detail="Нельзя удалить склад, к которому привязаны заказы",
        )

    db.delete(warehouse)
    db.commit()
    return {"ok": True}


@router.get("/api/admin/users")
def list_admin_users(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_owner),
):
    users = (
        db.query(User)
        .options(joinedload(User.access_role))
        .order_by(User.display_name)
        .all()
    )
    grants = (
        db.query(OrganizationGrant)
        .options(joinedload(OrganizationGrant.organization))
        .filter(OrganizationGrant.active == True)
        .all()
    )

    orgs_by_user: dict[str, list[str]] = {}
    for grant in grants:
        if grant.organization:
            orgs_by_user.setdefault(grant.user_id, []).append(grant.organization.name)

    return [
        {
            "id": u.id,
            "display_name": u.display_name,
            "login": u.login,
            "organization": ", ".join(orgs_by_user.get(u.id, [])) or "—",
            "role": u.role,
            "role_name": u.access_role.name if u.access_role else u.role,
            "active": u.active,
            "archived": u.archived,
        }
        for u in users
    ]
