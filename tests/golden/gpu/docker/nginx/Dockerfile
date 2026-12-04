FROM jonasal/nginx-certbot:6.2.0-nginx1.31.9-alpine
RUN apk add --no-cache libcap logrotate && setcap cap_setgid=ep /bin/busybox
RUN addgroup -g 10001 -S riskapp && adduser -s /bin/sh -G riskapp -S -u 10001 riskapp
RUN mkdir -p /etc/letsencrypt /etc/local_ca /etc/nginx/routes-enabled \
    /var/cache/nginx /var/lib/letsencrypt /var/log/letsencrypt /var/log/nginx /var/www/letsencrypt && \
    chown -R riskapp:riskapp /etc/letsencrypt /etc/local_ca /etc/nginx \
    /var/cache/nginx /var/lib/letsencrypt /var/log/letsencrypt /var/log/nginx /var/www/letsencrypt
RUN sed -i 's/^exec "\$@"/crond\nexec "$@"/' /docker-entrypoint.sh && \
    mv /etc/crontabs/root /etc/crontabs/riskapp && \
    chown root:root /etc/crontabs/riskapp && chmod 644 /etc/crontabs/riskapp
COPY logrotate /etc/logrotate.d/nginx
RUN chown root:root /etc/logrotate.d/nginx && chmod 644 /etc/logrotate.d/nginx && \
    sed -i 's|/usr/sbin/logrotate /etc/logrotate.conf|/usr/sbin/logrotate -s /home/riskapp/logrotate.status /etc/logrotate.conf|' /etc/periodic/daily/logrotate
COPY --chown=riskapp:riskapp nginx.conf /etc/nginx/nginx.conf
COPY --chown=riskapp:riskapp nginx.conf.template /etc/nginx/templates/nginx.conf.template
COPY --chown=riskapp:riskapp routes/ /etc/nginx/routes-enabled/
USER riskapp:riskapp
