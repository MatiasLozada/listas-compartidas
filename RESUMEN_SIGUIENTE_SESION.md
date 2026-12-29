# En común — estado al 29/12/2026

Versión 1.2: autoría en elementos y eventos, marcado/desmarcado por persona, nombres requeridos en UI, historial, botón copiar invitación. Base de usuario v3, migrada con verificación de respaldo y filas completas. Mantenerla intacta y no subirla a GitHub. Los autores antiguos permanecen desconocidos.

25 pruebas backend, 10 UI en Edge, prueba HTTP del servidor de despliegue aprobadas. Docker no disponible localmente; Dockerfile preparado y todavía no verificado construyendo imagen ni desplegando a Railway.

Para arrancar local: python -m uvicorn backend.main:create_app --factory --host 127.0.0.1 --port 8000; en frontend npm run dev. Ver README. Probar con Chrome en teléfono cuando se publique. No asumir que ya se ha publicado.

Siguiente etapa: hosting gratuito con volumen persistente y clave privada de creación; decidir cómo gestionar acceso y edición/eliminación. No importar la base real al hosting hasta autorización explícita.
