#!/bin/sh
# Backs up the database and the published data versions, and proves each backup by restoring it.
#   daily            make one every 24 hours (what the backup container does)
#   now              make one now
#   list             show the backups
#   restore NAME     put a backup in use. The replaced database is kept under another name
set -eu
umask 077
PGPASSWORD=$(tr -d '\r\n' </run/secrets/admin_password)
export PGPASSWORD PGHOST=db PGUSER=postgres PGCONNECT_TIMEOUT=10
KEEP=${BACKUP_KEEP:-30}
ask() { psql -XAtq -v ON_ERROR_STOP=1 -d "$1" -c "$2"; }

say_status() { # ok, problem, size
    printf '{"finished_at": "%s", "ok": %s, "problem": "%s", "size_bytes": %s}\n' \
        "$(date -u +%Y-%m-%dT%H:%M:%S+00:00)" "$1" "$2" "$3" >/status/new.json
    chmod 644 /status/new.json
    mv /status/new.json /status/backup.json
}

load() { # folder, database: restore into a new, empty database
    (cd "$1" && sha256sum -cs SHA256SUMS) || { echo "The backup's files are damaged or incomplete." >&2; return 1; }
    ask postgres "CREATE DATABASE $2 OWNER swaraj" &&
        ask postgres "REVOKE ALL ON DATABASE $2 FROM PUBLIC" &&
        pg_restore --exit-on-error --no-owner --role=swaraj -d "$2" "$1/database.dump" || return 1
    # Every published data version must be here and unchanged
    ask "$2" "SELECT sha256 || '  ' || file_name FROM atlas_versions" >/tmp/versions || return 1
    [ ! -s /tmp/versions ] || (cd "$1/atlas_versions" && sha256sum -cs /tmp/versions) ||
        { echo "A published data version is missing from the backup." >&2; return 1; }
}

drop_test() { ask postgres "DROP DATABASE IF EXISTS restore_test WITH (FORCE)"; }

make() {
    name=$(date -u +%Y%m%d-%H%M%S)
    new=/backups/.making-$name
    rm -rf /backups/.making-*
    mkdir -p "$new/atlas_versions"
    # The audit log only ever grows, so the restored copy must have at least this many entries
    entries=$(ask swaraj "SELECT COUNT(*) FROM audit_log") || return 1
    pg_dump -Fc -d swaraj -f "$new/database.dump" || return 1
    cp -R /atlas_versions/. "$new/atlas_versions/" || return 1
    (cd "$new" && find . -type f ! -name SHA256SUMS -exec sha256sum {} + >/tmp/sums && mv /tmp/sums SHA256SUMS) || return 1
    drop_test || return 1
    load "$new" restore_test || { drop_test; return 1; }
    restored=$(ask restore_test "SELECT COUNT(*) FROM audit_log") || restored=-1
    drop_test
    [ "$restored" -ge "$entries" ] || { echo "The restored copy is missing data." >&2; return 1; }
    mv "$new" "/backups/$name"
    # Old backups go only after a new one has passed its test
    ls -1 /backups | sort -r | tail -n +"$((KEEP + 1))" | while read -r old; do rm -rf "/backups/$old"; done
    say_status true "" "$(($(du -sk "/backups/$name" | cut -f1) * 1024))"
    echo "Backup $name made. Restoring it was tested and works."
}

now() {
    exec 9>/tmp/lock
    flock 9 # the daily backup and one started by hand take turns
    # `if` would switch off `set -e` inside make, which is why each step there returns by itself
    if make; then flock -u 9; return 0; fi
    rm -rf /backups/.making-*
    say_status false "see the log of the backup container" 0
    flock -u 9
    echo "The backup failed." >&2
    return 1
}

restore() {
    [ -d "/backups/$1" ] && [ -n "$1" ] || { echo "There is no backup named '$1'. Run: list" >&2; exit 1; }
    if [ "$(ask postgres "SELECT COUNT(*) FROM pg_stat_activity WHERE datname = 'swaraj'")" != 0 ]; then
        echo "The app is still running. Stop it first: docker compose stop app" >&2
        exit 1
    fi
    printf 'This replaces the data in use with backup %s. Type RESTORE to continue: ' "$1"
    read -r answer
    [ "$answer" = RESTORE ] || { echo "Cancelled. Nothing was changed."; exit 1; }
    ask postgres "DROP DATABASE IF EXISTS swaraj_new WITH (FORCE)"
    load "/backups/$1" swaraj_new || { ask postgres "DROP DATABASE IF EXISTS swaraj_new WITH (FORCE)"; exit 1; }
    # A published version's file never changes, so files that are already here stay as they are
    find "/backups/$1/atlas_versions" -type f | while read -r file; do
        [ -e "/atlas_versions/${file##*/}" ] || { cp "$file" /atlas_versions/ && chmod 644 "/atlas_versions/${file##*/}"; }
    done
    old=swaraj_before_$(date -u +%Y%m%d_%H%M%S)
    psql -XAtq -v ON_ERROR_STOP=1 -d postgres -1 \
        -c "ALTER DATABASE swaraj RENAME TO $old" -c "ALTER DATABASE swaraj_new RENAME TO swaraj"
    echo "Done. Start the app: docker compose start app"
    echo "The replaced data is kept as database $old until someone deletes it."
}

case ${1:-} in
now) now ;;
list) ls -1 /backups | sort -r ;;
restore) restore "${2:-}" ;;
daily)
    trap 'exit 0' TERM INT
    while :; do
        newest=$(ls -1t /backups | head -n 1)
        # Fresh start, or the newest is a day old. After a failure, try again in 10 minutes
        if [ -z "$newest" ] || [ -n "$(find "/backups/$newest" -maxdepth 0 -mmin +1435)" ]; then now || :; fi
        sleep 600 & wait $!
    done ;;
*) echo "Use: daily, now, list or restore NAME" >&2; exit 1 ;;
esac
