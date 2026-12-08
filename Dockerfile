# Multi-stage Docker build: Angular SPA + FastAPI / LangGraph / rdflib backend
FROM node:22-alpine AS frontend-build
WORKDIR /app/frontend
COPY frontend/package*.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim AS runtime
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt uvicorn

COPY backend/ ./backend/
COPY api/ ./api/
COPY --from=frontend-build /app/frontend/dist/frontend/browser ./frontend/dist/frontend/browser

EXPOSE 8000
CMD ["uvicorn", "backend.app.main:app", "--host", "0.0.0.0", "--port", "8000"]
