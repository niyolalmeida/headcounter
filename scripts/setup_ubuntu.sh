#!/usr/bin/env bash
# One-time setup of a venue machine running Ubuntu 22.04 or 24.04, without Docker.
# Run from the repository folder:   sudo bash scripts/setup_ubuntu.sh
#
# Installs PostgreSQL 16, Redis, Python, creates the database,
# copies the app to /opt/headcounter and installs the systemd services that
# start everything at boot and restart it after crashes or power cuts.
# NVIDIA drivers and CUDA are NOT installed here (see README).
set -euo pipefail

if [[ $EUID -ne 0 ]]; then echo "run with sudo"; exit 1; fi
SRC="$(cd "$(dirname "$0")/.." && pwd)"
APP=/opt/headcounter
DATA=/var/lib/headcounter

echo "==> Installing system packages"
apt-get update
apt-get install -y postgresql-common ca-certificates curl
/usr/share/postgresql-common/pgdg/apt.postgresql.org.sh -y
apt-get install -y postgresql-16 redis-server \
  python3 python3-venv python3-dev build-essential ffmpeg rsync

echo "==> Redis: save to disk every second"
if ! grep -q "headcounter" /etc/redis/redis.conf; then
  { echo ""; echo "# headcounter"; cat "$SRC/deploy/redis.conf"; } >> /etc/redis/redis.conf
fi
systemctl enable --now redis-server
systemctl restart redis-server

echo "==> App user and folders"
id headcounter &>/dev/null || useradd --system --create-home --shell /usr/sbin/nologin headcounter
# Allow GPU access
usermod -aG video headcounter || true
mkdir -p "$APP" "$DATA/photos" "$DATA/events" "$DATA/exports" /var/backups/headcounter
rsync -a --exclude .git --exclude .venv --exclude data "$SRC/" "$APP/"
chown -R headcounter:headcounter "$APP" "$DATA" /var/backups/headcounter

echo "==> Configuration"
if [[ ! -f "$APP/.env" ]]; then
  PW="$(openssl rand -hex 16)"
  # Dashboard login stays admin / admin from .env.example. The database
  # password is still random. An existing .env is not rewritten.
  sed -e "s|change-me|$PW|g" \
      -e "s|@db:5432|@localhost:5432|" -e "s|redis://redis:|redis://localhost:|" \
      -e "s|PHOTO_ROOT=/data/photos|PHOTO_ROOT=$DATA/photos|" \
      -e "s|FOTOOWL_EXPORT_DIR=/data/exports/fotoowl|FOTOOWL_EXPORT_DIR=$DATA/exports/fotoowl|" \
      -e "s|OSNET_WEIGHTS=/models/|OSNET_WEIGHTS=$APP/models/|" \
      -e "s|MODELS_DIR=/models|MODELS_DIR=$APP/models|" \
      "$APP/.env.example" > "$APP/.env"
  echo "CAMERAS_FILE=$APP/config/cameras.yaml" >> "$APP/.env"
  chmod 600 "$APP/.env"; chown headcounter:headcounter "$APP/.env"
  echo "    Dashboard login: admin / admin   (first start stores it; sign in at http://<this-computer>:8000/login)"
fi
# Start with no cameras: add them on the dashboard's Cameras page.
if [[ ! -f "$APP/config/cameras.yaml" ]]; then
  printf '# Managed from the dashboard Cameras page.\ncameras: []\n' > "$APP/config/cameras.yaml"
fi
# Camera links include their passwords; the dashboard saves this file.
chown headcounter:headcounter "$APP/config" "$APP/config/cameras.yaml"
chmod 700 "$APP/config"; chmod 600 "$APP/config/cameras.yaml"
set -a; source "$APP/.env"; set +a

echo "==> PostgreSQL database"
systemctl enable --now postgresql
sudo -u postgres psql -v ON_ERROR_STOP=1 <<SQL
DO \$\$ BEGIN
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = '$POSTGRES_USER') THEN
    CREATE ROLE $POSTGRES_USER LOGIN PASSWORD '$POSTGRES_PASSWORD';
  END IF;
END \$\$;
SQL
sudo -u postgres psql -tc "SELECT 1 FROM pg_database WHERE datname='$POSTGRES_DB'" | grep -q 1 \
  || sudo -u postgres createdb -O "$POSTGRES_USER" "$POSTGRES_DB"
sudo -u postgres psql -d "$POSTGRES_DB" -f "$APP/db/init/001_schema.sql" >/dev/null
sudo -u postgres psql -d "$POSTGRES_DB" -c "GRANT ALL ON ALL TABLES IN SCHEMA public TO $POSTGRES_USER; GRANT ALL ON ALL SEQUENCES IN SCHEMA public TO $POSTGRES_USER; ALTER SCHEMA public OWNER TO $POSTGRES_USER;" >/dev/null
for t in $(sudo -u postgres psql -d "$POSTGRES_DB" -Atc "SELECT tablename FROM pg_tables WHERE schemaname='public'"); do
  sudo -u postgres psql -d "$POSTGRES_DB" -c "ALTER TABLE $t OWNER TO $POSTGRES_USER" >/dev/null
done

echo "==> Python environment (this can take a while)"
sudo -u headcounter python3 -m venv "$APP/.venv"
sudo -u headcounter "$APP/.venv/bin/pip" install --upgrade pip wheel
if command -v nvidia-smi &>/dev/null; then
  sudo -u headcounter "$APP/.venv/bin/pip" install torch torchvision --index-url https://download.pytorch.org/whl/cu124
else
  echo "    No NVIDIA GPU found: installing CPU PyTorch (slow; set DEVICE=cpu in .env)"
  sudo -u headcounter "$APP/.venv/bin/pip" install torch torchvision --index-url https://download.pytorch.org/whl/cpu
fi
sudo -u headcounter "$APP/.venv/bin/pip" install -r "$APP/requirements-ml.txt"

echo "==> Downloading pretrained models"
sudo -u headcounter bash -c "cd $APP && set -a && source .env && set +a && .venv/bin/python scripts/download_models.py" || \
  echo "    Model download failed; it will be retried when the processor starts."

echo "==> Services"
cp "$APP"/deploy/systemd/*.service "$APP"/deploy/systemd/*.timer /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now headcounter-dashboard.service
systemctl enable --now headcounter-retention.timer headcounter-backup.timer
systemctl enable headcounter-processor.service

cat <<MSG

Setup done.
 1. Start counting:   sudo systemctl start headcounter-processor
 2. Dashboard:        http://<this-machine-ip>:8000  ->  Cameras  ->  + Add camera
 3. Set EVENT_SLUG / EVENT_NAME in $APP/.env for each event.
 Forgot the password: sudo -u headcounter $APP/.venv/bin/python -m headcounter.admin reset-password --env $APP/.env
                      (or add --default to set it back to admin)
                      then: sudo systemctl restart headcounter-processor headcounter-dashboard
                      (sign in on the login page; the command updates the stored password)
 Logs:                journalctl -u headcounter-processor -f
MSG
