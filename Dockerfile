FROM node:26-alpine@sha256:5f34ae846dc28d3666d2929d94301a3cf79ca946c36f467525ee869dfb171e33 AS ui
WORKDIR /ui
COPY web/package*.json ./
RUN npm ci --no-audit --no-fund
COPY web/ ./
RUN npm run build

FROM python:3.15-slim@sha256:0f67aa500f18586fe4e9bb124c4431661e28e5254fddab76027fc8b8fc751b8a
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 INSIGHTARR_CONFIG=/config
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && mkdir /config && chown 10001:10001 /config
COPY app/ ./app/
RUN chmod -R a+rX /srv/app
COPY --from=ui /ui/dist ./static/
COPY --chmod=0644 LICENSE THIRD_PARTY_NOTICES.md ./static/
USER 10001:10001
EXPOSE 18374
HEALTHCHECK --interval=30s --timeout=4s --start-period=10s CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:18374/healthz',timeout=3)"
CMD ["uvicorn","app.main:app","--host","0.0.0.0","--port","18374","--no-access-log","--no-proxy-headers"]
