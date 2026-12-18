# Usuarios y roles

Ticket Seats utiliza cuatro roles de aplicación, que pueden combinarse en una misma cuenta.

| Rol | Funcionalidades |
| --- | --- |
| COMPRADOR (cliente) | Explorar eventos, reservar entradas, pagar en la pasarela de demostración, consultar compras, QR y notificaciones |
| ORGANIZADOR | Crear y publicar eventos propios, subir imágenes, definir localidades, bloquear y liberar entradas, reprogramar, cancelar y consultar reportes |
| VALIDADOR | Seleccionar el evento, ingresar un código QR, verificar la autenticidad y registrar el ingreso único |
| ADMIN | Crear usuarios activos, asignar roles, cambiar estados, administrar ciudades y escenarios, gestionar eventos, consultar reportes, auditoría, accesos y mensajería |

Los permisos de cada operación también se validan en la API mediante la sesión y los roles persistidos en la base de datos.

## Instalación independiente

Consulta [CREAR_USUARIOS_LOCAL.txt](../CREAR_USUARIOS_LOCAL.txt) para iniciar una instalación local con SQLite y crear cuentas desde la terminal o desde el panel administrativo. El asistente utiliza una clave de sesión local y una base de datos independiente, aun si la terminal tiene variables de conexión a la nube.

Los usuarios locales eligen sus credenciales. Las credenciales reales de la demostración alojada se entregan de forma privada al propietario del proyecto y deben conservarse fuera del repositorio público.

La demostración alojada cuenta con un evento de ejemplo denominado **Demostración de roles Ticket Seats**, administrado por el organizador de prueba. El comprador de ejemplo dispone de boletas para comprobar la validación de ingreso.

## Recorrido de demostración

1. Inicia sesión como administrador y crea o consulta los usuarios.
2. Inicia sesión como organizador, crea un evento con una fecha futura y publícalo.
3. Inicia sesión como comprador, reserva una entrada y confirma el pago de demostración.
4. Copia el código de la boleta desde **Mis boletas**.
5. Inicia sesión como validador, selecciona el evento correspondiente e introduce el código.
6. Comprueba el historial de auditoría y las ventas con el administrador.

El botón **Crear evento** aparece al inicio del menú para administradores y organizadores. En el formulario puedes seleccionar una portada predeterminada o cargar tu propia imagen JPG, PNG o WebP de hasta 5 MB. La vista previa permite comprobarla antes de guardar. Desde **Panel > Eventos > Detalles** puedes cambiar la imagen de un evento existente.
