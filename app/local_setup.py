"""Create and run a completely local Ticket Seats installation."""

import argparse
import getpass
import os
import secrets
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
ROLES = ("COMPRADOR", "ORGANIZADOR", "VALIDADOR", "ADMIN")


def configure_local(data_dir):
    directory = data_dir.resolve()
    directory.mkdir(parents=True, exist_ok=True)
    secret_file = directory / "session.key"
    if not secret_file.exists():
        secret_file.write_text(secrets.token_urlsafe(48), encoding="utf-8")
    # Always use an independent SQLite database, even if the current terminal
    # has DATABASE_URL or other variables belonging to the hosted service.
    os.environ["DATABASE_URL"] = "sqlite:///" + (directory / "ticket-seats.db").as_posix()
    os.environ["JWT_SECRET"] = secret_file.read_text(encoding="utf-8").strip()
    os.environ["DEMO_MODE"] = "true"
    os.environ["KAFKA_BOOTSTRAP_SERVERS"] = ""
    os.environ["SERVICE_DOMAIN"] = "all"
    os.environ["MIGRATION_MODE"] = "false"
    os.environ["RUN_MAINTENANCE"] = "true"
    os.environ["PUBLIC_URL"] = "http://127.0.0.1:8000"
    for name in ("ADMIN_EMAIL", "ADMIN_PASSWORD", "SMTP_HOST", "SMTP_USER", "SMTP_PASSWORD", "SMTP_FROM"):
        os.environ.pop(name, None)
    return directory


def prompt_user(roles=None):
    from .auth import Registration, validate_email

    print("\nDatos del nuevo usuario local")
    email = input("Correo: ").strip()
    validate_email(email)
    first_name = input("Nombres: ").strip()
    last_name = input("Apellidos: ").strip()
    document_type = input("Tipo de documento [CC]: ").strip().upper() or "CC"
    document_number = input("Número de documento: ").strip()
    phone = input("Teléfono: ").strip()
    if roles is None:
        print("Roles disponibles: " + ", ".join(ROLES))
        raw = input("Roles separados por coma [COMPRADOR]: ").strip().upper() or "COMPRADOR"
        roles = sorted(set(value.strip() for value in raw.split(",")))
        if any(role not in ROLES for role in roles):
            raise ValueError("Uno o más roles son inválidos.")
    password = getpass.getpass("Contraseña (mínimo 8 caracteres): ")
    if password != getpass.getpass("Repite la contraseña: "):
        raise ValueError("Las contraseñas no coinciden.")
    return Registration(email=email, first_name=first_name, last_name=last_name,
                        document_type=document_type, document_number=document_number,
                        phone=phone, password=password), roles


def create_local_user(roles=None):
    from .auth import insert_user
    from .db import transaction
    from .messaging import emit

    data, selected_roles = prompt_user(roles)
    with transaction() as connection:
        user_id = insert_user(connection, data, selected_roles, "ACTIVO")
        emit(connection, "usuarios", "UsuarioLocalCreado", user_id, roles=selected_roles)
    print(f"Usuario local creado: {data.email} ({', '.join(selected_roles)}).")


def main():
    parser = argparse.ArgumentParser(description="Ticket Seats: usuarios y servidor 100 % locales")
    parser.add_argument("--data-dir", type=Path, default=ROOT / "data" / "local",
                        help="Directorio de datos SQLite y clave de sesión")
    subparsers = parser.add_subparsers(dest="command", required=True)
    subparsers.add_parser("init", help="Preparar la base local y crear el primer administrador")
    subparsers.add_parser("create-user", help="Crear un usuario activo con tus propios roles")
    subparsers.add_parser("list-users", help="Consultar usuarios locales y roles")
    serve = subparsers.add_parser("serve", help="Iniciar el servidor en 127.0.0.1")
    serve.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    directory = configure_local(args.data_dir)

    from fastapi import HTTPException
    from pydantic import ValidationError
    from sqlalchemy.exc import IntegrityError
    from . import auth, catalog
    from .db import initialize, many, one, transaction

    initialize()
    with transaction() as connection:
        auth.bootstrap_users(connection)
        catalog.bootstrap_catalog(connection)
        administrator = one(connection, """
            SELECT u.id FROM users u JOIN user_roles r ON r.user_id=u.id
            WHERE r.role='ADMIN' AND u.status='ACTIVO' LIMIT 1
        """)
    print(f"Base de datos local: {directory / 'ticket-seats.db'}")
    try:
        if args.command == "init":
            if administrator:
                print("La instalación ya tiene un administrador activo. Usa create-user para agregar usuarios.")
            else:
                create_local_user(["ADMIN"])
        elif args.command == "create-user":
            create_local_user()
        elif args.command == "list-users":
            with transaction() as connection:
                for user in many(connection, "SELECT * FROM users ORDER BY created_at"):
                    profile = auth.public_user(connection, user)
                    print(f"{profile['email']} | {profile['status']} | {', '.join(profile['roles'])}")
        elif args.command == "serve":
            if not administrator:
                parser.error("Primero ejecuta: python -m app.local_setup init")
            import uvicorn
            os.environ["PUBLIC_URL"] = f"http://127.0.0.1:{args.port}"
            uvicorn.run("app.main:app", host="127.0.0.1", port=args.port)
    except (ValueError, HTTPException, ValidationError, IntegrityError) as error:
        if isinstance(error, IntegrityError):
            parser.exit(1, "El correo o documento ya está registrado. Usa otros datos.\n")
        parser.exit(1, f"{getattr(error, 'detail', str(error))}\n")


if __name__ == "__main__":
    main()
