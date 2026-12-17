#!/bin/sh
# Ночной бэкап базы «Протокола». Копия делается штатным backup API SQLite — безопасно
# для работающего сервера. Хранятся последние 7 копий. Запускается из cron пользователя mark.
set -eu
DB=/home/mark/protokol/data/protokol.db
DIR=/home/mark/protokol/backups
mkdir -p "$DIR"
OUT="$DIR/protokol-$(date +%Y%m%d-%H%M).db"
nice -n 19 python3 - "$DB" "$OUT" <<'PY'
import sqlite3, sys
src = sqlite3.connect(sys.argv[1])
dst = sqlite3.connect(sys.argv[2])
src.backup(dst)
dst.close(); src.close()
PY
gzip -f "$OUT"
ls -1t "$DIR"/protokol-*.db.gz | tail -n +8 | xargs -r rm -f
