FROM postgres:17-alpine
RUN adduser -D -H -u 10001 app && mkdir /backups /status /atlas_versions && chown app /backups /status /atlas_versions
COPY deploy/backup.sh /usr/local/bin/backup
RUN chmod 755 /usr/local/bin/backup
USER app
ENTRYPOINT ["backup"]
CMD ["daily"]
