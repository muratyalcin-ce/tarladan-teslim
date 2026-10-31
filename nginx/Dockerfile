FROM nginx:1.30.6-alpine

COPY nginx/conf.d/default.conf /etc/nginx/conf.d/default.conf
COPY app/static/ /usr/share/nginx/html/static/

HEALTHCHECK --interval=30s --timeout=3s --start-period=5s --retries=3 \
    CMD wget -q -O /dev/null http://127.0.0.1/nginx-health || exit 1
