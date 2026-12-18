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

Un servicio web sirve tanto la interfaz como las API de los seis dominios. Una instancia PostgreSQL conserva los datos; SQLite se admite para desarrollo local. Las mutaciones comerciales se ejecutan transaccionalmente. Este perfil reduce el consumo de infraestructura y evita depender de instancias de pago.

El documento propone microservicios con bases independientes, Kafka y sharding físico por ciudad. La edición inicial conserva los límites de dominio en el código y usa una base transaccional común para el perfil gratuito. La distribución física independiente requiere infraestructura adicional y una saga con recuperación entre servicios. El adaptador de pago es de demostración y se prevén integraciones configurables con proveedores externos.
