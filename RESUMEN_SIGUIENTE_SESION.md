# Uruk — versión 2.0

Cuentas con usuario único y nombre repetible, autoría por ID, cookies de sesión, salas guardadas, listas calendarizadas por sala, recurrencia por varios días, aceptación/rechazo/pendiente por ocurrencia e historial mensual. Interfaz mobile-first. Eventos y elementos antiguos preservados; autores antiguos sin cuenta verificada.

Desarrollo en rama feat/uruk-accounts-calendar; no migrar una base real ni desplegar sin verificar respaldo/copia. Comando de verificación: python -m backend.verify_uruk_migration --source backend/data/listas.sqlite3. API y UI test con bases temporales, ver README. Las salas anteriores mantienen sus códigos; registrarse y volver a ingresar una vez.

Pendientes: integración de identidad Google y Google Calendar (cuentas independientes del proveedor, campo externo reservado; faltan OAuth, vinculación y tiempos/zona horaria), recuperación de cuenta, edición/borrado, sincronización eficiente.
