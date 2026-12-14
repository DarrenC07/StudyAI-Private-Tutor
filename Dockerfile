# One container serves both the API and the built web app.
# Works on Render, Fly.io, Railway, Hugging Face Spaces (Docker) or any VPS.

FROM node:22-slim AS web
WORKDIR /web
COPY src/frontend/package.json src/frontend/package-lock.json ./
RUN npm ci
COPY src/frontend/ ./
RUN npm run build

FROM python:3.12-slim
WORKDIR /app
COPY src/backend/requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY src/backend/app ./app
COPY --from=web /web/dist ./static
ENV DATA_DIR=/data PORT=8000
VOLUME ["/data"]
EXPOSE 8000
# --proxy-headers: behind the host's HTTPS proxy, sign-in cookies are marked Secure
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT} --proxy-headers --forwarded-allow-ips='*'"]
