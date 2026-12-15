FROM node:22-bookworm-slim AS frontend
WORKDIR /build
ENV PUPPETEER_SKIP_DOWNLOAD=true
COPY package.json package-lock.json ./
RUN npm ci
COPY index.html vite.config.js ./
COPY src ./src
COPY public ./public
ARG VITE_GOOGLE_CLIENT_ID
ENV VITE_GOOGLE_CLIENT_ID=$VITE_GOOGLE_CLIENT_ID
RUN npm run build

FROM python:3.11-slim-bookworm
WORKDIR /app
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PYTHON_DOTENV_DISABLED=1 PYTHONPATH=/app/automation
RUN groupadd --gid 10001 animepulse && useradd --uid 10001 --gid 10001 --no-create-home animepulse
COPY automation/requirements.txt /tmp/animepulse-requirements.txt
RUN pip install --no-cache-dir -r /tmp/animepulse-requirements.txt
COPY automation/ ./automation/
COPY ops/container_database.py ./ops/container_database.py
COPY ops/alembic.ini ./ops/alembic.ini
COPY ops/migrations/ ./ops/migrations/
COPY --from=frontend /build/dist ./dist
COPY --from=frontend /build/public ./public
RUN mkdir -p public/uploads && chown animepulse:animepulse public/uploads
USER animepulse
EXPOSE 3001
CMD ["uvicorn", "api_server:app", "--host", "0.0.0.0", "--port", "3001"]
