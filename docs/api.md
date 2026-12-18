# API y recorridos

La API usa JSON y autenticación Bearer con JWT. Consulta `/docs` para los esquemas de solicitud y respuesta. Los identificadores son UUID y las marcas temporales de las respuestas están expresadas en segundos Unix. Los precios se guardan como pesos colombianos enteros.

| Dominio | Operaciones principales |
| --- | --- |
| Identidad | POST /api/auth/register, /verify, /login, /refresh, /logout, /forgot, /reset; GET/PUT /api/auth/me |
| Administración | GET/POST /api/admin/users; GET /api/admin/access; PUT /api/admin/users/{id}/roles y /status |
| Catálogo | GET /api/cities, /venues, /events, /events/{id} |
| Gestión de eventos | GET/POST /api/manage/events; POST /api/manage/events/{id}/publish, /cancel y /reschedule |
| Portadas de eventos | GET /api/events/{id}/image; GET/PUT /api/manage/events/{id}/image |
| Reservas | GET/POST /api/reservations; GET /api/reservations/{id}; POST /api/reservations/{id}/cancel |
| Órdenes y pagos | GET/POST /api/orders; GET /api/orders/{id}; POST /api/orders/{id}/pay, /cancel y /refund |
| Boletas | GET /api/tickets, /api/tickets/{id}/qr y /api/validation/events; POST /api/validate |
| Comunicaciones | GET /api/notifications; POST /api/notifications/{id}/read; GET/PUT /api/preferences |
| Operaciones | GET /api/reports, /api/reports/export, /api/audit, /api/messaging; POST /api/messaging/{id}/retry |

## Compra

1. Registra una cuenta y verifica el correo. Inicia sesión.
2. Consulta el detalle del evento y selecciona las entradas disponibles.
3. Envía la selección a `POST /api/reservations` con una clave única de idempotencia.
4. Envía el identificador de reserva a `POST /api/orders`. La orden conserva los precios de la selección.
5. Envía el método y una clave de idempotencia a `POST /api/orders/{id}/pay`. En la demostración el campo `outcome` permite verificar éxito o rechazo sin dinero real.
6. Tras una compra confirmada, consulta `GET /api/tickets`; cada QR se entrega desde la ruta autenticada.
7. El administrador o un validador autorizado puede escanear el código mediante un lector que escriba texto y consultar el resultado en `POST /api/validate`.

## Configuración

| Variable | Descripción |
| --- | --- |
| DATABASE_URL | URI PostgreSQL o SQLite local |
| JWT_SECRET | Secreto aleatorio para firmar sesiones |
| ADMIN_EMAIL, ADMIN_PASSWORD | Datos de la cuenta inicial, opcional en modo local |
| DEMO_MODE | Habilita datos ficticios, verificaciones locales y pagos de demostración |
| RESERVATION_MINUTES | Duración de la reserva, 10 por defecto |
| PUBLIC_URL | URL pública enviada en enlaces de correo |
| SMTP_HOST, SMTP_PORT, SMTP_USER, SMTP_PASSWORD, SMTP_FROM | Servidor SMTP para verificación y recuperación |
| KAFKA_BOOTSTRAP_SERVERS | Broker opcional para publicar eventos |
| SERVICE_DOMAIN | Dominio API del proceso o all |
| RUN_MAINTENANCE | Ejecutar vencimiento de reservas y publicación outbox |
| MIGRATION_MODE | Pausar temporalmente las solicitudes de negocio y los procesos de escritura durante una migración |

El modo fuera de demostración requiere SMTP para el registro. La pasarela comercial y sus credenciales quedan pendientes de integración; el endpoint de pago retorna 503 si la demostración está deshabilitada.

## Imágenes de eventos

La creación de eventos acepta el campo opcional `image_data` con una imagen JPG, PNG o WebP codificada como data URL. Se valida el archivo, se optimiza como JPEG y se almacena directamente en la base de datos. La actualización usa el endpoint de portada de gestión con el mismo campo. El catálogo entrega la versión de la portada para cargarla desde la ruta pública. Las portadas de eventos en borrador requieren autorización del propietario o administrador.
