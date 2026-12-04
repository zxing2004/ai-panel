"""认证与权限。

权限模型（两级，够用且不易出错）：
  admin  —— 全部能力
  viewer —— 只读：浏览服务商店与已装服务、查看机器性能、跳转使用服务
           禁止安装/卸载/启停/调优/自检修复/Docker 变更/查看任务日志
"""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Cookie, Depends, HTTPException, Response, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..core.config import settings
from ..core.database import get_db
from ..core.security import create_access_token, decode_token, hash_password, verify_password
from ..models.user import ROLE_ADMIN, ROLE_VIEWER, User

router = APIRouter(prefix="/api/auth", tags=["auth"])
COOKIE_NAME = "aipanel_token"


class LoginIn(BaseModel):
    username: str
    password: str


class PasswordChangeIn(BaseModel):
    old_password: str
    new_password: str


class UserCreateIn(BaseModel):
    username: str = Field(min_length=2, max_length=64)
    password: str = Field(min_length=8, max_length=128)
    role: str = Field(default=ROLE_VIEWER, pattern="^(admin|viewer)$")


def ensure_admin(db: Session) -> None:
    """首次启动创建管理员与只读账号。"""
    if not db.query(User).filter(User.username == settings.admin_user).first():
        db.add(User(username=settings.admin_user,
                    password_hash=hash_password(settings.admin_password),
                    role=ROLE_ADMIN))
    if settings.viewer_user and not db.query(User).filter(
            User.username == settings.viewer_user).first():
        db.add(User(username=settings.viewer_user,
                    password_hash=hash_password(settings.viewer_password),
                    role=ROLE_VIEWER))
    db.commit()


def current_user(
    token: Optional[str] = Cookie(default=None, alias=COOKIE_NAME),
    db: Session = Depends(get_db),
) -> User:
    if not token:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "未登录")
    username = decode_token(token)
    if not username:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "凭证无效或已过期")
    user = db.query(User).filter(User.username == username).first()
    if not user:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "用户不存在")
    return user


def require_admin(user: User = Depends(current_user)) -> User:
    """写操作统一守卫。只读账号访问返回 403 而非 401，避免被误判为掉登录。"""
    if not user.is_admin:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "只读账号无此权限。该操作需要管理员身份。",
        )
    return user


@router.post("/login")
def login(body: LoginIn, response: Response, db: Session = Depends(get_db)):
    user = db.query(User).filter(User.username == body.username).first()
    if not user or not verify_password(body.password, user.password_hash):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "用户名或密码错误")
    token = create_access_token(user.username)
    response.set_cookie(
        COOKIE_NAME, token, httponly=True, samesite="lax",
        max_age=settings.access_token_expire_minutes * 60,
    )
    return {"ok": True, "username": user.username, "role": user.role}


@router.post("/logout")
def logout(response: Response):
    response.delete_cookie(COOKIE_NAME)
    return {"ok": True}


@router.get("/me")
def me(user: User = Depends(current_user)):
    return {"username": user.username, "role": user.role, "is_admin": user.is_admin}


@router.post("/password")
def change_password(body: PasswordChangeIn, user: User = Depends(current_user),
                    db: Session = Depends(get_db)):
    if not verify_password(body.old_password, user.password_hash):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "原密码错误")
    if len(body.new_password) < 8:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "新密码至少 8 位")
    user.password_hash = hash_password(body.new_password)
    db.commit()
    return {"ok": True}


# —— 账号管理（仅管理员）——

@router.get("/users")
def list_users(db: Session = Depends(get_db), _: User = Depends(require_admin)):
    return {"items": [u.to_dict() for u in db.query(User).order_by(User.id).all()]}


@router.post("/users")
def create_user(body: UserCreateIn, db: Session = Depends(get_db),
                _: User = Depends(require_admin)):
    if db.query(User).filter(User.username == body.username).first():
        raise HTTPException(409, "用户名已存在")
    db.add(User(username=body.username,
                password_hash=hash_password(body.password),
                role=body.role))
    db.commit()
    return {"ok": True, "username": body.username, "role": body.role}


@router.delete("/users/{username}")
def delete_user(username: str, db: Session = Depends(get_db),
                admin: User = Depends(require_admin)):
    if username == admin.username:
        raise HTTPException(400, "不能删除当前登录账号")
    u = db.query(User).filter(User.username == username).first()
    if not u:
        raise HTTPException(404, "用户不存在")
    if u.role == ROLE_ADMIN and db.query(User).filter(User.role == ROLE_ADMIN).count() <= 1:
        raise HTTPException(400, "至少需要保留一个管理员")
    db.delete(u)
    db.commit()
    return {"ok": True}
