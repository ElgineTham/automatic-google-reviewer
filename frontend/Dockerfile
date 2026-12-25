FROM node:24-slim AS build
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci
COPY . .
RUN npm run build

FROM caddy:2-alpine
COPY --chmod=644 Caddyfile /etc/caddy/Caddyfile
COPY --from=build /app/dist /srv
USER 1000
EXPOSE 8080
