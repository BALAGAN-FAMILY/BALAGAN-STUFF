FROM postgres:16-alpine

RUN addgroup -S -g 10001 balaganshik \
    && adduser -S -D -H -u 10001 -G balaganshik balaganshik \
    && mkdir -p /var/lib/postgresql/data \
    && chown -R balaganshik:balaganshik /var/lib/postgresql
USER balaganshik
