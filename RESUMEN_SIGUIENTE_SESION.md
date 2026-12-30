# Uruk — versión 2.2.1

Cuentas con usuario único y nombre repetible, autoría por ID, cookies de sesión, salas guardadas, tableros calendarizados con eventos directamente (las listas anteriores se conservan internamente), recurrencia por varios días, aceptación/rechazo/pendiente por ocurrencia e historial mensual. Interfaz mobile-first; invitaciones mediante código o enlace, con entrada automática tras autenticación. Beta con permisos de creación de salas por usuario y panel de administración. Eventos y elementos antiguos preservados en su tablero correspondiente; autores antiguos sin cuenta verificada.

Migración aditiva v6 con permisos de creación y administración por ID; v5 desde v4 (cada lista calendarizada existente recibe un tablero propio); no migrar una base real ni desplegar sin verificar respaldo/copia. Comando de verificación: python -m backend.verify_uruk_migration --source backend/data/listas.sqlite3. API y UI test con bases temporales, ver README. Las salas anteriores mantienen sus códigos y las cuentas existentes siguen válidas.

Pendientes: integración de identidad Google y Google Calendar (cuentas independientes del proveedor, campo externo reservado; faltan OAuth, vinculación y tiempos/zona horaria), recuperación de cuenta, edición/borrado, sincronización eficiente.
