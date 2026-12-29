FROM node:22-bookworm-slim AS frontend-build
WORKDIR /app/frontend
COPY frontend/package*.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/index.html frontend/vite.config.js ./
COPY frontend/src ./src
RUN npm run build

FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /app
COPY backend/requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY backend/__init__.py backend/main.py backend/store.py backend/migrations.py backend/identity.py backend/creation_permissions.py backend/calendar_lists.py backend/deploy.py ./backend/
COPY --from=frontend-build /app/frontend/dist ./frontend/dist
CMD ["sh", "-c", "exec python -m uvicorn backend.deploy:create_production_app --factory --host 0.0.0.0 --port ${PORT:-8080}"]
