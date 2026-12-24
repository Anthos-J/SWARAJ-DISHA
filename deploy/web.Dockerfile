FROM node:24-alpine AS build
WORKDIR /build
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend .
ARG VITE_CARTO_API_KEY=
RUN npm run build

FROM caddy:2-alpine
# Copying drops the file's special right to open low ports, which this container does not need
RUN cp /usr/bin/caddy /usr/local/bin/caddy && adduser -D -H -u 10001 app && chown -R app /data /config
COPY deploy/Caddyfile /etc/caddy/Caddyfile
COPY --from=build /build/dist /srv
USER app
CMD ["/usr/local/bin/caddy", "run", "--config", "/etc/caddy/Caddyfile"]
