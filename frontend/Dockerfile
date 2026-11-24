# Hovnani Assistant frontend: Vite build served by nginx, which also proxies /api/ to the backend container.
# Works for linux/amd64 and linux/arm64 (the build stage runs on the builder's platform; its output is static).

# ---------- build ----------
FROM --platform=$BUILDPLATFORM node:22-alpine AS build
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY . .
# Public, build-time values only (never secrets). The real API on the same origin; the chat mock stays out.
ARG VITE_API_BASE_URL=/api
ARG VITE_USE_MOCK_CHAT=false
ENV VITE_API_BASE_URL=$VITE_API_BASE_URL VITE_USE_MOCK_CHAT=$VITE_USE_MOCK_CHAT
RUN npm run build

# ---------- serve ----------
FROM nginx:alpine
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /app/dist /usr/share/nginx/html
EXPOSE 80
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD wget -q -O /dev/null http://127.0.0.1/ || exit 1
