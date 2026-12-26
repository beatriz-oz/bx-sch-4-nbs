#!/bin/bash
# Runs in the "backup" container: a compressed copy of the database at start, then every 24 hours.
# A copy only counts if mysqldump wrote its last line; if it fails, it tries again after RETRY_MINUTES.
# Copies older than KEEP_DAYS are deleted, but only after a good one. Restore one with:
#   gunzip -c backups/<file>.sql.gz | docker compose exec -T db mysql -uroot -p"$MYSQL_ROOT_PASSWORD" "$MYSQL_DATABASE"
# pipefail: without it, a failed mysqldump would go unnoticed behind gzip and leave an empty copy.
set -uo pipefail

copy_database() {
    # --single-transaction: a consistent copy without locking the tables while the site is in use.
    mysqldump -h db -uroot -p"$MYSQL_ROOT_PASSWORD" --single-transaction --routines --no-tablespaces "$MYSQL_DATABASE" |
        gzip > "$1" && gunzip -c "$1" | tail -n 1 | grep "^-- Dump completed" > /dev/null
}

while true; do
    file="/backups/${MYSQL_DATABASE}-$(date -u +%Y-%m-%d_%H%M).sql.gz"
    if copy_database "$file.tmp" && mv "$file.tmp" "$file"; then
        echo "backup: $file"
        find /backups -name '*.sql.gz' -mtime "+${KEEP_DAYS}" -delete
        sleep 86400
    else
        rm -f "$file.tmp"
        echo "backup FAILED: trying again in ${RETRY_MINUTES} minutes" >&2
        sleep "$((RETRY_MINUTES * 60))"
    fi
done
