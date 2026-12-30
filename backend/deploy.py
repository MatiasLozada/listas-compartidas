"""Deployment factory for a shared single-instance server with persistent storage."""
import os
from pathlib import Path

from backend.main import create_app


def create_production_app():
    volume = os.environ.get('RAILWAY_VOLUME_MOUNT_PATH') or os.environ.get('LISTAS_VOLUME_PATH')
    if not volume or not Path(volume).is_dir():
        raise RuntimeError('Configure a persistent volume before starting the deployed app.')
    db = Path(os.environ.get('LISTAS_DB', str(Path(volume) / 'listas.sqlite3'))).resolve()
    if not db.is_relative_to(Path(volume).resolve()):
        raise RuntimeError('LISTAS_DB must reside inside the persistent volume.')
    # A static build is served by the API, on the same HTTPS origin.
    os.environ['LISTAS_FRONTEND_DIR'] = str(Path(__file__).resolve().parents[1] / 'frontend' / 'dist')
    app = create_app(db, require_auth=True, secure_cookie=True, beta_mode=True)
    @app.middleware('http')
    async def headers(request, call_next):
        response = await call_next(request)
        response.headers['X-Content-Type-Options'] = 'nosniff'
        response.headers['Referrer-Policy'] = 'no-referrer'
        response.headers['X-Frame-Options'] = 'DENY'
        response.headers['Content-Security-Policy'] = "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
        if request.url.path.startswith('/api/'):
            response.headers['Cache-Control'] = 'no-store'
        elif 'text/html' in response.headers.get('Content-Type', ''):
            # Always revalidate the app shell so reloads receive the latest
            # fingerprinted JS after a deployment instead of stale UI.
            response.headers['Cache-Control'] = 'no-cache, must-revalidate'
        return response
    return app
