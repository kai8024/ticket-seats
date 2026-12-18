# Correspondencia con el documento de Ticket Seats

El documento académico define seis microservicios y los casos de uso RF-UR, RF-EI, RF-CPB, RF-MSG, RF-NOT y RF-AUD. La implementación cubre el recorrido funcional de demostración y conserva estos dominios en módulos y procesos.

| Requisitos | Estado de la implementación |
| --- | --- |
| RF-UR: identidad, sesiones y roles | Registro, verificación, autenticación Argon2, JWT, tokens hash, bloqueo temporal, recuperación con SMTP, roles y auditoría |
| RF-UR: reservas | Retención de entradas, vencimiento, consulta, cancelación, confirmación transaccional, idempotencia y correlación |
| RF-EI: catálogo e inventario | Ciudades, escenarios, localidades generales y numeradas, ventanas, publicación, cancelación, reprogramación, bloqueos y movimientos mediante eventos |
| RF-EI: distribución | PostgreSQL particionado por ciudad en ambos perfiles desplegados con PostgreSQL. SQLite usa las mismas claves e índices |
| RF-CPB: proceso comercial | Orden ligada a reserva, importe pactado en COP, pago simulado, confirmación, compensación de pago rechazado, boletas QR, validación única y reembolso simulado tras evento cancelado |
| RF-MSG | Outbox, secuencia, correlación, Kafka opcional local, reintentos y proyecciones idempotentes |
| RF-NOT | Notificaciones dentro de la aplicación, actualización de estado, preferencias y deduplicación |
| RF-AUD | Historial de eventos por correlación o agregado, indicadores de ventas, pagos, reservas e inventario y exportación CSV |

## Pendiente para un entorno comercial

- Bases físicamente independientes por microservicio y por ciudad, saga distribuida y reconciliación entre servicios.
- Integración de una pasarela de pagos real con webhook firmado, conciliación y reembolsos reales. La demostración no cobra dinero.
- Entrega de notificaciones comerciales mediante proveedores externos, intentos de entrega y plantillas administrables.
- Configuración SMTP, secretos de producción y políticas de retención.
- Configuración de condiciones comerciales adicionales, descuentos e impuestos según el modelo de negocio.
- Despliegue Kubernetes, observabilidad, controles de abuso, pruebas de carga y auditoría independiente de seguridad.

Las pruebas automatizadas utilizan SQLite. También se comprobó el perfil Docker con los seis servicios HTTP, el gateway Nginx, PostgreSQL, sus particiones y Kafka. El script `tests/smoke_distributed.py` recorre registro, compra, generación QR, validación única, notificaciones y auditoría a través del gateway.
