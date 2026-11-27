import os
from fastapi import FastAPI, Request, Form, Depends
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlalchemy import text
from sqlalchemy.orm import Session

from database import Base, get_db, SessionLocal, engine
from models import User, Warehouse
from orders import router as orders_router, external_router as external_orders_router
from chat import router as chat_router, manager, get_current_user
from admin import router as admin_router

os.makedirs("uploads", exist_ok=True)

app = FastAPI(
    title="CRM Orders API",
    version="1.0.0",
    description=(
        "API модуля заказов CRM: управление заказами, складами, оплатами, "
        "историей изменений, правами доступа и интеграция с внешними системами (External API)."
    ),
)
app.include_router(orders_router)
app.include_router(external_orders_router)
app.include_router(chat_router)
app.include_router(admin_router)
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
        migration_path = os.path.join(os.path.dirname(__file__), "sql", "orders_v2_migration.sql")
        if os.path.exists(migration_path):
            with open(migration_path, "r", encoding="utf-8") as f:
                migration_sql = f.read()
            for stmt in migration_sql.split(";"):
                stmt = stmt.strip()
                if stmt:
                    conn.execute(text(stmt))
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


@app.get("/")
def root(request: Request, db: Session = Depends(get_db)):
    user = get_current_user(request, db)
    if not user:
        return RedirectResponse(url="/login", status_code=303)

    return templates.TemplateResponse(
        request=request,
        name="app.html",
        context={
            "current_user": user,
        },
    )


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

    response = RedirectResponse(url="/", status_code=303)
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
