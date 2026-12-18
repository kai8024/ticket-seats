# Ticket Seats

Plataforma colombiana de boletería para descubrir eventos, reservar entradas, comprar boletas digitales y controlar el acceso. Proyecto basado en el documento académico de Ticket Seats.

**Demo en línea:** [ticket-seats-2dtl.onrender.com](https://ticket-seats-2dtl.onrender.com) · [API interactiva](https://ticket-seats-2dtl.onrender.com/docs)

![Catálogo de Ticket Seats ejecutado en local](docs/images/catalogo.png)

## Alcance

Los dominios de la aplicación corresponden a usuarios y reservas, eventos e inventario, órdenes/pagos/boletas, mensajería, notificaciones y reportes/auditoría.

La edición gratuita despliega una instancia web de FastAPI con PostgreSQL y una interfaz web responsive. El pago de demostración permite probar el ciclo de compra completo sin solicitar dinero ni datos financieros.

## Ejecutar en local

Para una instalación **completamente independiente de la nube**, usa el asistente en [CREAR_USUARIOS_LOCAL.txt](CREAR_USUARIOS_LOCAL.txt). Crea tu administrador, agrega usuarios con tus roles y ejecuta el servidor sobre SQLite local.

Requiere Python 3.13 o superior. Desde la raíz del repositorio, en PowerShell:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
$env:JWT_SECRET = [guid]::NewGuid().ToString('N') + [guid]::NewGuid().ToString('N')
$env:ADMIN_PASSWORD = Read-Host 'Contraseña del administrador'
.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload
```

Abre **http://localhost:8000**. La documentación interactiva de la API está en **http://localhost:8000/docs**.

Por defecto se crea una base SQLite local y seis eventos ficticios en Bogotá, Medellín, Cali y Barranquilla. Al registrar una cuenta en la demostración aparece el token de verificación en el formulario. La cuenta inicial de administración es `admin@ticketseats.local` con la contraseña elegida mediante la variable de entorno. El administrador puede asignar los roles de comprador, organizador y validador a los usuarios registrados.

### Perfil distribuido con Docker

Con Docker Desktop iniciado, configura contraseñas privadas antes de levantar los contenedores.

```powershell
$env:POSTGRES_PASSWORD = [guid]::NewGuid().ToString('N')
$env:JWT_SECRET = [guid]::NewGuid().ToString('N') + [guid]::NewGuid().ToString('N')
$env:ADMIN_PASSWORD = Read-Host 'Contraseña del administrador'
docker compose up --build
```

Abre **http://localhost:8080**. Este perfil utiliza seis procesos HTTP, Nginx como gateway, Kafka, un consumidor de eventos y PostgreSQL con particiones por ciudad. Conserva las variables de entorno para reiniciar el mismo entorno.

### Pruebas

```powershell
.\.venv\Scripts\python.exe -m pytest -q
node --check web/app.js
```

Las pruebas recorren registro, autenticación, reserva, compra, emisión QR, reintentos idempotentes, validación única, notificaciones, concurrencia y devolución de cupos de una reserva vencida o un pago rechazado.

Para verificar el flujo en un entorno Docker de demostración activo (crea un usuario y una compra ficticia):

```powershell
Get-Content -Raw tests/smoke_distributed.py | docker compose exec -T users python -
```

## Despliegue en Render

El archivo [render.yaml](render.yaml) define un servicio web gratuito y una base PostgreSQL gratuita. Render genera los secretos de sesión y la contraseña inicial de administrador. Se puede consultar esta última de forma privada en las variables del servicio en el Dashboard de Render. La base gratuita tiene una duración limitada de 30 días.

El despliegue inicial fue verificado el 18 de diciembre de 2026. El servicio y la API responden correctamente. La base gratuita inicial vence el 17 de enero de 2027.

[Desplegar Blueprint en Render](https://dashboard.render.com/blueprint/new?repo=https://github.com/kai8024/ticket-seats)

La edición alojada agrupa las seis API en un proceso y utiliza la outbox transaccional con consumidor local. El perfil Docker ofrece la separación de procesos y Kafka.

## Documentación

- [Arquitectura y decisiones](docs/arquitectura.md)
- [API, flujos y configuración](docs/api.md)
- [Correspondencia con el documento académico](docs/alcance.md)
- [Roles y creación de usuarios](docs/usuarios.md)
- [Guía descargable de usuarios locales](CREAR_USUARIOS_LOCAL.txt)
- [Créditos de las imágenes](docs/creditos.md)
