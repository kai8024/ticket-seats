# Ticket Seats

Plataforma colombiana de boletería para descubrir eventos, reservar entradas, comprar boletas digitales y controlar el acceso. Proyecto basado en el documento académico de Ticket Seats.

**Demo en línea:** [ticket-seats-2dtl.onrender.com](https://ticket-seats-2dtl.onrender.com) · [API interactiva](https://ticket-seats-2dtl.onrender.com/docs)

![Catálogo de Ticket Seats ejecutado en local](docs/images/catalogo.png)

## Alcance

Los dominios de la aplicación corresponden a usuarios y reservas, eventos e inventario, órdenes/pagos/boletas, mensajería, notificaciones y reportes/auditoría.

La edición gratuita despliega una instancia web de FastAPI en Render, PostgreSQL en Neon y una interfaz web responsive. El pago de demostración permite probar el ciclo de compra completo sin solicitar dinero ni datos financieros.

Los organizadores y administradores pueden acceder directamente a **Crear evento** desde el menú, cargar una imagen propia con vista previa y actualizar la portada de sus eventos. Las imágenes se conservan en la base de datos local o en PostgreSQL, según el perfil de ejecución.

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

El archivo [render.yaml](render.yaml) define un servicio web gratuito. La aplicación se conecta a una base PostgreSQL en Neon mediante el secreto `DATABASE_URL` configurado en las variables de entorno de Render. Render genera los secretos de sesión y la contraseña inicial de administrador. Estos valores se consultan de forma privada en el Dashboard del servicio.

La base original de Render se migró a Neon conservando sus 1.482 filas en 22 tablas. La edición alojada ya utiliza el plan gratuito de Neon, que no tiene el vencimiento de 30 días de Render Postgres. Su disponibilidad depende de las cuotas de ambos proveedores.

Para crear tu propia instalación en la nube, crea un proyecto PostgreSQL gratuito en Neon, obtén su cadena de conexión con SSL y configura `DATABASE_URL` cuando apliques el Blueprint. La aplicación crea las tablas al iniciar. Conserva los secretos fuera de Git.

En una instalación local, ejecuta los comandos de [CREAR_USUARIOS_LOCAL.txt](CREAR_USUARIOS_LOCAL.txt). El asistente selecciona una base SQLite local de manera explícita.

[Desplegar Blueprint en Render](https://dashboard.render.com/blueprint/new?repo=https://github.com/kai8024/ticket-seats)

La edición alojada agrupa las seis API en un proceso y utiliza la outbox transaccional con consumidor local. El perfil Docker ofrece la separación de procesos y Kafka.

## Documentación

- [Arquitectura y decisiones](docs/arquitectura.md)
- [API, flujos y configuración](docs/api.md)
- [Correspondencia con el documento académico](docs/alcance.md)
- [Roles y creación de usuarios](docs/usuarios.md)
- [Guía descargable de usuarios locales](CREAR_USUARIOS_LOCAL.txt)
- [Créditos de las imágenes](docs/creditos.md)
