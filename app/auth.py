import hashlib
import os
import re
import secrets
import smtplib
from email.message import EmailMessage
from typing import Literal

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import VerificationError
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field
from sqlalchemy.exc import IntegrityError

from .config import ADMIN_EMAIL, ADMIN_PASSWORD, DEMO_MODE, JWT_SECRET, PUBLIC_URL
from .db import execute, many, now, one, read, transaction, uid
from .messaging import emit

router = APIRouter(prefix="/api/auth", tags=["Usuarios"])
admin_router = APIRouter(prefix="/api/admin", tags=["Administración"])
hasher = PasswordHasher(time_cost=2, memory_cost=19456, parallelism=1)
DUMMY_HASH = hasher.hash(secrets.token_urlsafe(24))
security = HTTPBearer(auto_error=False)
Role = Literal["COMPRADOR", "ORGANIZADOR", "ADMIN", "VALIDADOR"]


class Registration(BaseModel):
    document_type: Literal["CC", "CE", "TI", "PASAPORTE"] = "CC"
    document_number: str = Field(min_length=3, max_length=30)
    first_name: str = Field(min_length=1, max_length=80)
    last_name: str = Field(min_length=1, max_length=80)
    email: str = Field(min_length=5, max_length=254)
    phone: str = Field(min_length=5, max_length=30)
    password: str = Field(min_length=8, max_length=128)


class Credentials(BaseModel):
    email: str = Field(max_length=254)
    password: str = Field(max_length=128)


class TokenInput(BaseModel):
    token: str = Field(min_length=10, max_length=512)


class ResetInput(TokenInput):
    password: str = Field(min_length=8, max_length=128)


class EmailInput(BaseModel):
    email: str = Field(max_length=254)


class Profile(BaseModel):
    first_name: str = Field(min_length=1, max_length=80)
    last_name: str = Field(min_length=1, max_length=80)
    phone: str = Field(min_length=5, max_length=30)


class RolesInput(BaseModel):
    roles: list[Role] = Field(min_length=1, max_length=4)


class AdminRegistration(Registration):
    roles: list[Role] = Field(min_length=1, max_length=4)


class StatusInput(BaseModel):
    status: Literal["ACTIVO", "BLOQUEADO", "INACTIVO"]


def clean_email(value):
    return value.strip().lower()


def validate_email(value):
    if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", clean_email(value)):
        raise HTTPException(422, "Correo inválido.")


def digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


def new_token(connection, user_id, kind, lifetime):
    token = secrets.token_urlsafe(32)
    execute(connection, "INSERT INTO tokens (token_hash,user_id,kind,expires_at) VALUES (:hash,:user,:kind,:expires)",
            hash=digest(token), user=user_id, kind=kind, expires=now() + lifetime)
    return token


def send_token(email, token, kind):
    if not os.getenv("SMTP_HOST"):
        if DEMO_MODE:
            return {"demo_token": token}
        raise HTTPException(503, "El correo aún no está configurado.")
    message = EmailMessage()
    message["From"] = os.getenv("SMTP_FROM", os.getenv("SMTP_USER", "ticketseats@localhost"))
    message["To"] = email
    message["Subject"] = "Ticket Seats | Verificación" if kind == "VERIFY" else "Ticket Seats | Recuperar contraseña"
    view = "verify" if kind == "VERIFY" else "reset"
    message.set_content(f"Usa este enlace para continuar: {PUBLIC_URL}/?{view}={token}")
    try:
        with smtplib.SMTP(os.environ["SMTP_HOST"], int(os.getenv("SMTP_PORT", "587")), timeout=10) as smtp:
            smtp.starttls()
            if os.getenv("SMTP_USER"):
                smtp.login(os.environ["SMTP_USER"], os.getenv("SMTP_PASSWORD", ""))
            smtp.send_message(message)
    except (OSError, smtplib.SMTPException):
        raise HTTPException(503, "No fue posible enviar el correo. Solicita otro enlace.")
    return {}


def public_user(connection, user):
    result = {key: user[key] for key in ("id", "first_name", "last_name", "email", "phone", "status")}
    result["roles"] = [row["role"] for row in many(connection, "SELECT role FROM user_roles WHERE user_id=:id ORDER BY role", id=user["id"])]
    return result


def insert_user(connection, data, roles, status):
    user_id = uid()
    execute(connection, """
        INSERT INTO users (id,document_type,document_number,first_name,last_name,email,phone,password_hash,status,created_at)
        VALUES (:id,:document_type,:document_number,:first_name,:last_name,:email,:phone,:password_hash,:status,:created)
    """, id=user_id, document_type=data.document_type, document_number=data.document_number.strip(),
        first_name=data.first_name.strip(), last_name=data.last_name.strip(), email=clean_email(data.email),
        phone=data.phone.strip(), password_hash=hasher.hash(data.password), status=status, created=now())
    for role in roles:
        execute(connection, "INSERT INTO user_roles VALUES (:id,:role)", id=user_id, role=role)
    return user_id


def issue_session(connection, user):
    access = jwt.encode({"sub": user["id"], "iat": now(), "exp": now() + 900, "type": "access"},
                        JWT_SECRET, algorithm="HS256")
    return {"access_token": access, "refresh_token": new_token(connection, user["id"], "REFRESH", 7 * 86400),
            "token_type": "bearer", "user": public_user(connection, user)}


def current_user(credentials: HTTPAuthorizationCredentials | None = Depends(security)):
    if not credentials:
        raise HTTPException(401, "Inicia sesión para continuar.")
    try:
        claims = jwt.decode(credentials.credentials, JWT_SECRET, algorithms=["HS256"],
                            options={"require": ["sub", "iat", "exp"]})
        if claims.get("type") != "access":
            raise jwt.InvalidTokenError()
    except jwt.InvalidTokenError:
        raise HTTPException(401, "La sesión ha vencido.")
    with read() as connection:
        user = one(connection, "SELECT * FROM users WHERE id=:id", id=claims["sub"])
        if not user or user["status"] != "ACTIVO":
            raise HTTPException(401, "La cuenta no está activa.")
        return public_user(connection, user)


def require(*roles):
    def dependency(user=Depends(current_user)):
        if not any(role in user["roles"] for role in roles):
            raise HTTPException(403, "No tienes permiso para esta operación.")
        return user
    return dependency


def owns(user, user_id):
    if user["id"] != user_id and "ADMIN" not in user["roles"]:
        raise HTTPException(403, "No tienes acceso a este recurso.")


@router.post("/register", status_code=201)
def register(data: Registration):
    email = clean_email(data.email)
    validate_email(email)
    if not DEMO_MODE and not os.getenv("SMTP_HOST"):
        raise HTTPException(503, "El registro requiere configurar el correo.")
    try:
        with transaction() as connection:
            user_id = insert_user(connection, data, ["COMPRADOR"], "PENDIENTE_VERIFICACION")
            token = new_token(connection, user_id, "VERIFY", 86400)
            emit(connection, "usuarios", "UsuarioRegistrado", user_id)
    except IntegrityError:
        raise HTTPException(409, "El correo o documento ya está registrado.")
    return {"message": "Cuenta creada. Verifica tu correo.", **send_token(email, token, "VERIFY")}


@router.post("/verify")
def verify(data: TokenInput):
    with transaction() as connection:
        token = one(connection, "SELECT * FROM tokens WHERE token_hash=:hash AND kind='VERIFY'", hash=digest(data.token))
        if not token or token["used_at"] or token["expires_at"] <= now():
            raise HTTPException(400, "El enlace es inválido o ha vencido.")
        updated = execute(connection, "UPDATE users SET status='ACTIVO' WHERE id=:id AND status='PENDIENTE_VERIFICACION'", id=token["user_id"])
        if updated.rowcount != 1:
            raise HTTPException(409, "La cuenta ya fue verificada o no está disponible.")
        execute(connection, "UPDATE tokens SET used_at=:date WHERE token_hash=:hash", date=now(), hash=digest(data.token))
        emit(connection, "usuarios", "CorreoVerificado", token["user_id"])
    return {"message": "Correo verificado. Ya puedes iniciar sesión."}


@router.post("/login")
def login(data: Credentials, request: Request):
    email = clean_email(data.email)
    result = None
    with transaction() as connection:
        user = one(connection, "SELECT * FROM users WHERE email=:email", email=email)
        if user and user["status"] == "BLOQUEADO" and user["blocked_until"] and user["blocked_until"] <= now():
            execute(connection, "UPDATE users SET status='ACTIVO',failed_attempts=0,blocked_until=NULL WHERE id=:id", id=user["id"])
            user["status"], user["failed_attempts"] = "ACTIVO", 0
        try:
            valid = hasher.verify(user["password_hash"] if user else DUMMY_HASH, data.password)
        except VerificationError:
            valid = False
        if user and valid and user["status"] == "ACTIVO":
            execute(connection, "UPDATE users SET failed_attempts=0 WHERE id=:id", id=user["id"])
            result = issue_session(connection, user)
        elif user and user["status"] == "ACTIVO":
            attempts = user["failed_attempts"] + 1
            execute(connection, "UPDATE users SET failed_attempts=:attempts,status=:status,blocked_until=:until WHERE id=:id",
                    attempts=attempts, status="BLOQUEADO" if attempts >= 5 else "ACTIVO",
                    until=now() + 900 if attempts >= 5 else None, id=user["id"])
        execute(connection, "INSERT INTO access_log VALUES (:id,:user,:email,:result,:ip,:date)",
                id=uid(), user=user["id"] if user else None, email=email, result="EXITOSO" if result else "FALLIDO",
                ip=request.client.host if request.client else None, date=now())
    if not result:
        raise HTTPException(401, "Credenciales inválidas o cuenta no activa.")
    return result


@router.post("/refresh")
def refresh(data: TokenInput):
    with transaction() as connection:
        token = one(connection, "SELECT * FROM tokens WHERE token_hash=:hash AND kind='REFRESH'", hash=digest(data.token))
        if not token or token["used_at"] or token["expires_at"] <= now():
            raise HTTPException(401, "Sesión inválida.")
        user = one(connection, "SELECT * FROM users WHERE id=:id AND status='ACTIVO'", id=token["user_id"])
        if not user:
            raise HTTPException(401, "Cuenta inactiva.")
        execute(connection, "UPDATE tokens SET used_at=:date WHERE token_hash=:hash", date=now(), hash=digest(data.token))
        return issue_session(connection, user)


@router.post("/logout")
def logout(data: TokenInput):
    with transaction() as connection:
        execute(connection, "UPDATE tokens SET used_at=:date WHERE token_hash=:hash AND kind='REFRESH'", date=now(), hash=digest(data.token))
    return {"message": "Sesión cerrada."}


@router.post("/forgot")
def forgot(data: EmailInput):
    return request_token(data.email, "RESET", 1800)


@router.post("/resend")
def resend(data: EmailInput):
    return request_token(data.email, "VERIFY", 86400)


def request_token(email, kind, lifetime):
    email = clean_email(email)
    response = {"message": "Si la cuenta existe, recibirás un enlace."}
    with transaction() as connection:
        user = one(connection, "SELECT * FROM users WHERE email=:email", email=email)
        expected = "PENDIENTE_VERIFICACION" if kind == "VERIFY" else "ACTIVO"
        if not user or user["status"] != expected:
            return response
        execute(connection, "UPDATE tokens SET used_at=:date WHERE user_id=:id AND kind=:kind AND used_at IS NULL",
                id=user["id"], date=now(), kind=kind)
        token = new_token(connection, user["id"], kind, lifetime)
    # Recovery tokens must never be disclosed to an unauthenticated requester.
    if kind == "RESET" and not os.getenv("SMTP_HOST"):
        return response
    send_token(email, token, kind)
    return response


@router.post("/reset")
def reset(data: ResetInput):
    with transaction() as connection:
        token = one(connection, "SELECT * FROM tokens WHERE token_hash=:hash AND kind='RESET'", hash=digest(data.token))
        if not token or token["used_at"] or token["expires_at"] <= now():
            raise HTTPException(400, "Enlace inválido.")
        execute(connection, "UPDATE users SET password_hash=:password WHERE id=:id", password=hasher.hash(data.password), id=token["user_id"])
        execute(connection, "UPDATE tokens SET used_at=:date WHERE user_id=:id AND kind IN ('RESET','REFRESH') AND used_at IS NULL",
                date=now(), id=token["user_id"])
        emit(connection, "usuarios", "ContrasenaCambiada", token["user_id"])
    return {"message": "Contraseña actualizada."}


@router.get("/me")
def me(user=Depends(current_user)):
    return user


@router.put("/me")
def update_profile(data: Profile, user=Depends(current_user)):
    with transaction() as connection:
        execute(connection, "UPDATE users SET first_name=:first_name,last_name=:last_name,phone=:phone WHERE id=:id",
                id=user["id"], **data.model_dump())
        return public_user(connection, one(connection, "SELECT * FROM users WHERE id=:id", id=user["id"]))


@admin_router.get("/users")
def users(_user=Depends(require("ADMIN"))):
    with read() as connection:
        return [public_user(connection, user) for user in many(connection, "SELECT * FROM users ORDER BY created_at DESC LIMIT 500")]


@admin_router.post("/users", status_code=201)
def create_user(data: AdminRegistration, administrator=Depends(require("ADMIN"))):
    validate_email(data.email)
    try:
        with transaction() as connection:
            user_id = insert_user(connection, data, sorted(set(data.roles)), "ACTIVO")
            emit(connection, "usuarios", "UsuarioCreadoPorAdministrador", user_id,
                 administrator_id=administrator["id"], roles=data.roles)
            return public_user(connection, one(connection, "SELECT * FROM users WHERE id=:id", id=user_id))
    except IntegrityError:
        raise HTTPException(409, "El correo o documento ya está registrado.")


@admin_router.put("/users/{user_id}/roles")
def roles(user_id: str, data: RolesInput, user=Depends(require("ADMIN"))):
    if user_id == user["id"] and "ADMIN" not in data.roles:
        raise HTTPException(409, "Conserva tu rol de administrador.")
    with transaction() as connection:
        target = one(connection, "SELECT * FROM users WHERE id=:id", id=user_id)
        if not target:
            raise HTTPException(404, "Usuario no encontrado.")
        execute(connection, "DELETE FROM user_roles WHERE user_id=:id", id=user_id)
        for role in set(data.roles):
            execute(connection, "INSERT INTO user_roles VALUES (:id,:role)", id=user_id, role=role)
        emit(connection, "usuarios", "RolesActualizados", user_id, roles=data.roles)
        return public_user(connection, target)


@admin_router.put("/users/{user_id}/status")
def status(user_id: str, data: StatusInput, user=Depends(require("ADMIN"))):
    if user_id == user["id"]:
        raise HTTPException(409, "No puedes desactivar tu propia cuenta.")
    with transaction() as connection:
        target = one(connection, "SELECT * FROM users WHERE id=:id", id=user_id)
        if not target:
            raise HTTPException(404, "Usuario no encontrado.")
        if target["status"] in ("INACTIVO", "PENDIENTE_VERIFICACION"):
            raise HTTPException(409, "La transición no está permitida.")
        execute(connection, "UPDATE users SET status=:status,blocked_until=NULL,failed_attempts=0 WHERE id=:id",
                status=data.status, id=user_id)
        emit(connection, "usuarios", "EstadoUsuario", user_id, status=data.status)
    return {"status": data.status}


@admin_router.get("/access")
def access(_user=Depends(require("ADMIN")), user_id: str = "", result: str = ""):
    with read() as connection:
        return many(connection, "SELECT * FROM access_log WHERE (:user='' OR user_id=:user) AND (:result='' OR result=:result) ORDER BY created_at DESC LIMIT 500",
                    user=user_id, result=result)


def bootstrap_users(connection):
    accounts = []
    if DEMO_MODE:
        accounts = [
            ("organizador@demo.ticketseats.co", "Ticket Seats", "ORGANIZADOR", "demo-organizer", secrets.token_urlsafe(36)),
        ]
    if ADMIN_PASSWORD:
        accounts.append((ADMIN_EMAIL, "Administrador", "ADMIN", "admin-initial", ADMIN_PASSWORD))
    for email, name, role, document, password in accounts:
        if not one(connection, "SELECT id FROM users WHERE email=:email", email=email):
            insert_user(connection, Registration(document_number=document, first_name=name, last_name="Ticket Seats",
                email=email, phone="3000000000", password=password), [role], "ACTIVO")
