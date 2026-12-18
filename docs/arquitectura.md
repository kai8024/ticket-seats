# Arquitectura

## Objetivo

Preservar las reglas de negocio de Ticket Seats en una aplicación ejecutable, incluyendo el bloqueo temporal de entradas, idempotencia de operaciones, autenticación, trazabilidad y validación de boletas de un solo uso.

## Dominios

| Dominio | Responsabilidad |
| --- | --- |
| Usuarios y reservas | Identidad, roles, sesiones, bloqueos y retención temporal |
| Eventos e inventario | Catálogo, ciudades, escenarios, localidades y disponibilidad |
| Órdenes, pagos y boletas | Proceso comercial, precios pactados, códigos QR y validación |
| Mensajería | Eventos de negocio, outbox y procesamiento idempotente |
| Notificaciones | Preferencias, comunicaciones y seguimiento |
| Reportes y auditoría | Indicadores e historial por correlación |

## Perfil de despliegue gratuito

Un servicio web en Render sirve tanto la interfaz como las API de los seis dominios. Una instancia PostgreSQL en Neon conserva los datos, y SQLite se admite para desarrollo local. Las mutaciones comerciales se ejecutan transaccionalmente. La conexión a Neon usa el pool de conexiones con TLS y se suministra mediante `DATABASE_URL` en Render. Este perfil reduce el consumo de infraestructura.

## Perfil distribuido local

```mermaid
flowchart LR
  U[Cliente web] --> G[Nginx]
  G --> A[Usuarios y reservas]
  G --> B[Eventos e inventario]
  G --> C[Órdenes, pagos y boletas]
  G --> D[Mensajería]
  G --> E[Notificaciones]
  G --> F[Reportes y auditoría]
  A & B & C & D & E & F --> DB[(PostgreSQL)]
  D --> K[Kafka: ticket-seats.events]
  K --> W[Consumidor de proyecciones]
  W --> DB
  DB --> S1[Particiones Bogotá]
  DB --> S2[Particiones Medellín]
  DB --> S3[Particiones Cali]
  DB --> S4[Particiones Barranquilla]
```

Cada API se ejecuta como un proceso independiente a través de `SERVICE_DOMAIN`. El gateway enruta por ruta. PostgreSQL particiona `events` e `inventory` por `city_id`, con una partición predeterminada para otras ciudades. Las tablas de identidad garantizan identificadores globales y permiten localizar el contenido de cada partición.

La base transaccional compartida permite que las operaciones de reserva, confirmación y emisión sean atómicas en ambas modalidades. El sharding entre servidores PostgreSQL independientes y una saga entre bases de datos corresponden a una evolución futura.

## Consistencia

- Las transacciones de escritura adquieren un bloqueo de PostgreSQL a nivel de transacción. SQLite utiliza `BEGIN IMMEDIATE`.
- Una reserva registra la selección y los precios de las entradas, una clave de idempotencia y el plazo de vigencia. La liberación revisa el identificador de la reserva para preservar las entradas de otras operaciones.
- La confirmación de pago de demostración registra el pago, la venta, el cambio de estado de la reserva, la orden y las boletas dentro de la misma transacción.
- La outbox guarda cada evento de negocio en la transacción que lo produce. El publicador conserva los fallos y permite reintentos. Kafka usa la clave del agregado y entrega al menos una vez. Los consumidores registran la identidad del mensaje y su nombre para hacer idempotentes las proyecciones.
- La validación de una boleta modifica exclusivamente una entrada en estado EMITIDA. Todos los intentos se registran.

## Modelo de datos

```mermaid
erDiagram
    USERS ||--o{ USER_ROLES : tiene
    USERS ||--o{ RESERVATIONS : crea
    CITIES ||--o{ VENUES : contiene
    VENUES ||--o{ EVENTS : alberga
    EVENTS ||--o{ SECTIONS : define
    SECTIONS ||--o{ INVENTORY : genera
    RESERVATIONS ||--|{ RESERVATION_ITEMS : incluye
    INVENTORY ||--o{ RESERVATION_ITEMS : referencia
    RESERVATIONS ||--o| ORDERS : origina
    ORDERS ||--o| PAYMENTS : recibe
    ORDERS ||--o{ TICKETS : emite
    TICKETS ||--o{ VALIDATIONS : registra
    OUTBOX ||--o{ PROCESSED_MESSAGES : procesa
    USERS ||--o{ NOTIFICATIONS : recibe
```

El esquema ejecutable está en [app/schema.sql](../app/schema.sql).
