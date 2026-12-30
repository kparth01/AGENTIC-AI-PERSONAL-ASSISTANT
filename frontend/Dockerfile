# Web UI: build with Vite, serve the static files with nginx
FROM node:22-alpine AS build
# Backend URL baked into the bundle, e.g. https://assistant-api.up.railway.app
ARG VITE_API_URL
ENV VITE_API_URL=${VITE_API_URL}
WORKDIR /ui
COPY package*.json ./
RUN npm ci
COPY . .
RUN npm run build

FROM nginx:1.29-alpine
COPY --from=build /ui/dist /usr/share/nginx/html
# The official image runs envsubst on templates at start, so nginx listens on Railway's $PORT.
COPY nginx.conf.template /etc/nginx/templates/default.conf.template
ENV PORT=80
EXPOSE 80
