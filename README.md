# En común · listas compartidas

Una aplicación web en español para organizar compras, pendientes y rutinas con familiares o amigos. React + Vite, Python + FastAPI y SQLite. Todos los participantes de una sala usan el mismo backend y sus datos persisten en una única base.

## Funciones actuales (1.2)

- Crear una sala y compartir el código; entrar indicando tu nombre.
- Tablero simple o tablero con múltiples listas. Los elementos ordinarios no necesitan fecha ni frecuencia.
- Pendientes y Hechos, con quién anotó, quién completó y la hora de cada cambio.
- Eventos separados: puntuales, diarios o semanales; estados independientes por ocurrencia.
- Historial de marcado y desmarcado, con autor y timestamp. Los registros antiguos conservan sus fechas y muestran «Persona desconocida».
- Actualizar para consultar cambios de otras personas; copiar el código de invitación.
- Interfaz adaptable a móvil y API JSON versionada, reutilizable para una futura app Android.

Los nombres son declarados por los usuarios, no cuentas verificadas. Cualquiera con el código de sala puede leer y escribir en esa sala. En despliegue, la creación de nuevas salas exige una clave privada adicional. No guardes información sensible. No hay edición/eliminación, recuperación de códigos, revocación individual, sincronización offline ni Google Calendar todavía.

## Desarrollo local

Python 3.10+ (probado con 3.14) y Node.js 22 con npm.

Desde la raíz:

    python -m pip install -r backend/requirements.txt
    python -m uvicorn backend.main:create_app --factory --host 127.0.0.1 --port 8000

En otra terminal:

    cd frontend
    npm ci
    npm run dev

Abrir http://127.0.0.1:5173. Vite reenvía /api al backend. Salud: http://127.0.0.1:8000/api/v1/health; OpenAPI: http://127.0.0.1:8000/docs.

Compilar con npm run build en frontend. npm run preview usa el mismo proxy local. LISTAS_DB permite seleccionar explícitamente otra base (por ejemplo, una base de pruebas). La base local predeterminada está en backend/data/listas.sqlite3; datos, copias de seguridad, cachés y dependencias no se versionan.

## Datos y migraciones

La versión 2 creó tablas de listas sin fecha, separó los eventos y conservó las tablas históricas anteriores. La versión 3 añade únicamente created_by, completed_by y actor a las tablas correspondientes. Los datos sin autor quedan NULL; no se reasignan a nadie. Los cambios idempotentes no alteran el autor ni el timestamp original. Marcar y desmarcar se registra con transacciones SQLite. Para migrar una base v2 existente, detener todos los servidores anteriores y ejecutar:

    python -m backend.upgrade_authorship --db backend/data/listas.sqlite3

La orden verifica una copia aislada sin modificar el origen. Solo cuando pasa y el backend está detenido, ejecutar con --apply; vuelve a tomar una copia consistente, migra y compara todas las filas/columnas previas. Los backups quedan en backend/data/backups. No borrar ni subir bases, informes ni respaldos a un repo o al contenedor.

Las fechas de ocurrencia son YYYY-MM-DD locales; las marcas usan timestamp UTC y se muestran en la zona del navegador. El PUT repetido con el mismo estado no duplica historial. Se permiten fechas válidas pasadas y futuras; recurrentes sin fin. Los intervalos consultados son de hasta 366 días. Si dos usuarios cambian estados opuestos, prevalece la última escritura.

## API

Ruta base /api/v1. Código de sala en X-Room-Code para recursos protegidos. POST /rooms recibe name y, solo si el servidor lo exige, create_key. GET /config informa si la clave se exige sin revelarla. POST /rooms/join recibe code. GET /room devuelve sala actual.

| Método | Ruta | Uso |
|---|---|---|
| GET/POST | /boards | Tableros; name, kind simple o multiple |
| GET/POST | /boards/{id}/lists | Listas |
| GET/POST | /lists/{id}/items | Elementos; title y actor opcional en POST |
| PUT | /items/{id}/completion | completed, actor |
| GET | /items/{id}/history | Historial |
| GET/POST | /events | Eventos, GET start/end; POST title, recurrence, start_date, actor |
| PUT | /events/{id}/occurrences/{date} | completed, actor |
| GET | /events/{id}/history | Historial |
| GET/POST | /lists/{id}/tasks | Compatibilidad con eventos de origen anterior |
| PUT/GET | /tasks/{id}/occurrences/{date}, /tasks/{id}/history | Compatibilidad |

La UI exige un nombre de hasta 80 caracteres. Los clientes API antiguos pueden omitir actor y se registra autor desconocido. Códigos de error: 401 código de sala inválido, 403 clave de creación inválida, 404 recurso inexistente/ajeno, 409 lista extra en tablero simple, 400 fecha/intervalo inválido, 422 validación.

25 pruebas backend aprobadas (HTTP real, aislamiento, ocurrencias, autoría de dos personas, idempotencia y migración v2/v3); 10 comprobaciones UI aprobadas en Edge sin ventana, con 320/390 px, dos clientes, reconexión y cero errores JS/captura. También se verificó la fábrica de despliegue vía loopback: HTML/JS/CSS, clave de creación, entrada, cabeceras, base no servida y persistencia. La base de uso local migró de v2 a v3 con respaldo consistente; se preservaron todas las filas, sin errores de integridad ni de claves foráneas.

