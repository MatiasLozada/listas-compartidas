# Uruk · en común

Aplicación web en español para organizar compras, pendientes y rutinas con familiares y amigos. Inspirada en las antiguas tablillas de arcilla de Uruk. React + Vite, Python + FastAPI y SQLite. Diseño pensado primero para teléfonos; funciona también en escritorio.

## Funciones (2.7)

- Registro e inicio de sesión con un usuario único (sin distinguir mayúsculas) y nombre visible que puede repetirse. Contraseñas derivadas con PBKDF2-SHA256, sal individual, tokens de sesión aleatorios almacenados por hash; cookies HttpOnly/SameSite Strict y Secure en HTTPS. Límite de intentos de login y registro.
- Crear salas con código de invitación, ingresar con la cuenta y recuperar las salas guardadas en **Mis salas**. Se puede copiar o compartir un enlace de invitación: quien lo abre ingresa automáticamente a la sala tras registrarse o iniciar sesión. Compartir el código o enlace solo con personas de confianza; todos los miembros pueden leer y modificar esa sala.
- En la beta, una cuenta solicita permiso general de creación de salas desde **Mis salas**. El administrador aprueba, rechaza o revoca el permiso desde su panel. Una aprobación permite crear nuevas salas sin repetir la solicitud; la revocación impide nuevas creaciones, pero conserva las salas y pertenencias. Entrar e invitar a una sala existente no requiere permiso de creación. No se comparte ninguna clave privada con usuarios.
- El creador de la sala puede renombrar su sala y sus tableros; el administrador puede hacerlo solo en salas de las que es miembro. Se conservan códigos, miembros, elementos y eventos. Salas antiguas sin propietario registrado no se asignan automáticamente.
- Tableros simples o con varias listas ordinarias: Pendientes, Hechos e historial por persona, con autor identificado por su usuario. Cada elemento admite cantidad y unidad (Un, Kg, Gr), con 1 Un por defecto. Los pesos admiten decimales.
- Las tareas ordinarias pueden editarse (nombre, cantidad y unidad) y eliminarse previa confirmación. Todos los miembros pueden hacerlo; la eliminación oculta la tarea conservando su trazabilidad en la base.
- Vista de tablero o de lista en escritorio; búsqueda y ordenamiento. El historial se abre junto al elemento en lista y en un tercer panel en tablero. En el celular se puede deslizar a la derecha para marcar hecho y a la izquierda para volver a pendientes, además de usar el checkbox.
- Eventos anteriores (puntuales, diarios, semanales) conservados dentro del tablero especial **Eventos anteriores**, cuando existen, sin alterar sus marcas.
- **Tableros calendarizados**: crear el tablero con este tipo y programar directamente una actividad una sola vez, diariamente o en varios días de la semana; fechas inicial y final opcional para recurrentes. Marcar cada ocurrencia aceptada, rechazada o pendiente y consultar su historial.
- Resumen mensual de planificados, aceptados, rechazados y pendientes; en Hechos, filtrar aceptados/rechazados. Si un evento se repite lunes y miércoles, basta una definición de la actividad. Un mismo cambio repetido es idempotente.

Los nombres de las marcas de versiones anteriores se conservan, pero se indican como anteriores y no verificados. No se asignan retroactivamente a cuentas. La identidad local se conserva con un identificador numérico y un username inmutable. No se implementó recuperación de contraseña ni vinculación con Google todavía; conservar la contraseña. La futura integración puede añadir identidad externa, identificadores de eventos, horas y zonas horarias sin reemplazar las cuentas o recurrencias existentes.

## Desarrollo local

Python 3.10+ y Node.js 22 con npm. Desde la raíz:

    python -m pip install -r backend/requirements.txt
    python -m uvicorn backend.main:create_app --factory --host 127.0.0.1 --port 8000

En otra terminal:

    cd frontend
    npm ci
    npm run dev

Abrir http://127.0.0.1:5173. Vite redirige /api a FastAPI. Salud: http://127.0.0.1:8000/api/v1/health; OpenAPI: http://127.0.0.1:8000/docs.

Compilar con npm run build dentro de frontend. LISTAS_DB permite seleccionar otra base. La base predeterminada es backend/data/listas.sqlite3. Los datos, respaldos, credenciales, dependencias y resultados de pruebas no se versionan. En desarrollo local sin administración configurada, la creación puede quedar abierta para pruebas. En producción, configurar LISTAS_ADMIN_USERNAME con el usuario existente del propietario antes de activar la beta; su identidad de administrador se guarda por ID, no se concede al registrarse con un nombre parecido. No incluir un usuario concreto ni claves en código público.

## Datos y migraciones

El esquema v9 conserva las tareas eliminadas y sus autores para auditoría, y guarda títulos de futuros cambios de historial. El esquema v8 agrega cantidades y unidades a elementos e historial de forma aditiva; los existentes mantienen sus datos y pasan a 1 Un. El esquema v7 registra propietarios de salas nuevas sin atribuir propiedad a salas previas. El esquema v6 añade el administrador y las solicitudes/permisos de creación de salas de forma aditiva. El esquema v5 añade la relación tablero → lista calendarizada y conserva las cuentas, sesiones, salas, eventos, respuestas e historial del esquema v4. Las listas calendarizadas anteriores se conservan internamente sin modificar sus identificadores: la interfaz 2.2.1 muestra todos sus eventos juntos en el calendario del tablero, sin crear o elegir otra lista. Antes de migrar una base v3, v4, v5, v6, v7 o v8, verificar una copia consistente sin modificar el origen:

    python -m backend.verify_uruk_migration --source backend/data/listas.sqlite3

Store realiza una copia de seguridad previa y una migración transaccional; los IDs de autores anteriores quedan NULL. No ejecutar dos versiones del backend sobre la misma base. Los miembros que ya tienen cuenta conservan su usuario, contraseña, sesión y pertenencia. Los usuarios que vienen de una versión sin cuentas deben registrarse e ingresar una vez con el código de sala previo. No subir bases ni respaldos al repo. Las fechas son YYYY-MM-DD y la hora del cambio se almacena en UTC. La recurrencia calcula las ocurrencias del mes; no materializa eventos infinitos.

## API

Ruta base /api/v1. Las rutas de cuenta establecen cookie de sesión; recursos de salas requieren sesión, pertenencia y código X-Room-Code. Los autores se asignan del usuario autenticado en el servidor, no del cuerpo HTTP. Los usuarios que comparten nombre se diferencian por @usuario.

| Método | Ruta | Uso |
|---|---|---|
| POST | /auth/register | username, display_name, password |
| POST | /auth/login | username, password |
| GET | /auth/me, /auth/rooms | Cuenta y salas |
| POST | /auth/logout | Revocar sesión |
| GET | /auth/creation-permission | Permiso y estado de solicitud de la cuenta |
| POST | /auth/creation-request | Solicitar permiso general de creación |
| GET | /admin/creation-requests | Revisar solicitudes (administrador) |
| PUT | /admin/creation-requests/{user_id} | Aprobar, rechazar o revocar (administrador) |
| POST | /rooms, /rooms/join | Crear con permiso e ingresar por invitación |
| GET | /room/permissions | Permiso de edición de nombres |
| PUT | /room/name | Renombrar sala |
| PUT | /boards/{id}/name | Renombrar tablero |
| GET/POST | /boards | Tableros simple, multiple o calendarized |
| GET/POST | /boards/{id}/lists | Listas ordinarias |
| GET/POST | /lists/{id}/items | Elementos ordinarios: title, quantity (opcional, 1), unit (opcional, Un/Kg/Gr) |
| PATCH | /items/{id} | Cambiar quantity o unit; conserva identidad y completion |
| PUT | /items/{id}/completion | completed |
| GET | /items/{id}/history | Historial |
| GET/POST | /events | Eventos anteriores |
| PUT | /events/{id}/occurrences/{date} | completed |
| GET | /events/{id}/history | Historial |
| GET | /boards/{id}/calendar/month?year=2027&month=1 | Calendario y totales de todos los eventos del tablero |
| POST | /boards/{id}/calendar/events | Programar directamente en el tablero |
| GET/POST | /boards/{id}/calendar-lists | API de compatibilidad; no usado por la interfaz |
| GET/POST | /calendar-lists | Compatibilidad con Uruk 2.0; no usado por la interfaz |
| POST | /calendar-lists/{id}/events | title, start_date, end_date, recurrence, weekdays (lunes=0) |
| GET | /calendar-lists/{id}/month?year=2027&month=1 | Ocurrencias y contadores mensuales |
| PUT | /calendar-events/{id}/occurrences/{date} | status: pending/accepted/rejected |
| GET | /calendar-events/{id}/occurrences/{date}/history | Historial individual |

Pruebas automatizadas:

    python -W error::ResourceWarning -m unittest discover -s backend/tests -v
    cd frontend
    npm run test:ui

El runner UI usa sesiones de navegador independientes, un backend de loopback y archivos SQLite temporales; verifica casos de autenticación, dos personas con el mismo nombre, calendario, historial, migración, reconexión y ancho de teléfono. No modifica la base de uso. El botón Actualizar consulta los cambios de otras personas; no hay sincronización offline, edición o borrado de listas ni recuperación de cuenta aún.
