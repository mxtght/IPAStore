#!/usr/bin/env bash
# bootstrap-dev.sh : prépare une VM Debian/Ubuntu vierge pour héberger UNIQUEMENT le conteneur dev.
# À exécuter UNE FOIS en root sur la VM.
#
# Strictement identique à bootstrap-prod.sh, à la seule différence près que tout
# pointe sur la branche/env "dev" : sert UNIQUEMENT à valider le mécanisme du
# nouveau bootstrap-prod sur une VM vierge tant que la prod n'a pas migré.
#
# La configuration BDD (host/user/mdp/nom de base) est saisie depuis l'UI admin
# à la première connexion via /setup/database — ce script ne crée plus de BDD
# ni d'utilisateur MySQL. L'admin doit préparer son schéma de son côté.

set -euo pipefail

if [[ $EUID -ne 0 ]]; then
  echo "Ce script doit être lancé en root." >&2
  exit 1
fi

: "${BASE_URL:?Exporter BASE_URL (ex: http://192.168.1.100)}"

echo "[bootstrap] Installation des paquets..."
apt-get update
apt-get install -y ca-certificates curl gnupg rsync git

if ! command -v docker >/dev/null 2>&1; then
  echo "[bootstrap] Installation de Docker..."
  # Le repo Docker differe selon l'OS (linux/debian vs linux/ubuntu).
  # On detecte via /etc/os-release (ID=debian|ubuntu), fallback debian.
  DOCKER_OS="$(. /etc/os-release && echo "$ID")"
  [[ "$DOCKER_OS" == "ubuntu" || "$DOCKER_OS" == "debian" ]] || DOCKER_OS="debian"
  install -m 0755 -d /etc/apt/keyrings
  curl -fsSL "https://download.docker.com/linux/${DOCKER_OS}/gpg" \
    | gpg --dearmor -o /etc/apt/keyrings/docker.gpg
  chmod a+r /etc/apt/keyrings/docker.gpg
  echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.gpg] \
https://download.docker.com/linux/${DOCKER_OS} $(. /etc/os-release && echo "$VERSION_CODENAME") stable" \
    > /etc/apt/sources.list.d/docker.list
  apt-get update
  apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
  systemctl enable --now docker
fi

echo "[bootstrap] Création des répertoires..."
mkdir -p /srv/store-dev/{ipas,icons,screenshots}
mkdir -p /etc/ipastore
mkdir -p /var/lib/ipastore-sync
# Le conteneur monte /srv/store-dev sur /srv/store et y cree news/, ipas/,
# icons/... en uid 1000. Sans chown explicite ici, les dirs restent root:root
# et le mkdir du conteneur echoue (PermissionError sur /srv/store/news).
chown -R 1000:1000 /srv/store-dev
# Le conteneur tourne en uid 1000 (user 'ipastore' interne) : il doit pouvoir
# lire /etc/ipastore (secret_key, db.json, flags) et y ecrire (db.json, flags
# de build). On chown explicitement en 1000:1000 au lieu de s'appuyer sur
# l'uid du login user (sur Ubuntu 22.04 vierge par ex., le user 'sideserver'
# a uid 1000 mais le dossier reste root:root sinon, et le conteneur ne peut
# pas l'ouvrir -> PermissionError sur secret_key.* au boot).
chown 1000:1000 /etc/ipastore
chmod 750 /etc/ipastore

echo "[bootstrap] Écriture du fichier d'environnement..."
# IPASTORE_DB_URL n'est plus défini ici : la connexion BDD est saisie via
# l'UI (/setup/database) et persistée dans /etc/ipastore/db.json.
cat > /etc/ipastore/dev.env <<EOF
IPASTORE_STORE_DIR=/srv/store
IPASTORE_SECRET_FILE=/etc/ipastore/secret_key.dev
IPASTORE_BASE_URL=${BASE_URL}
IPASTORE_ENV=dev
IPASTORE_GITHUB_REPO=mxtght/IPAStore
EOF
chmod 640 /etc/ipastore/dev.env

echo "[bootstrap] Génération de la clé de session si absente..."
# Le conteneur tourne en uid 1000 (user 'ipastore') — la clé doit lui appartenir.
f=/etc/ipastore/secret_key.dev
if [[ ! -f "$f" ]]; then
  head -c 64 /dev/urandom > "$f"
fi
chown 1000:1000 "$f"
chmod 600 "$f"

echo "[bootstrap] Fichier version (placeholder)..."
f="/etc/ipastore/dev.version"
[[ -f "$f" ]] || : > "$f"
chmod 644 "$f"

echo "[bootstrap] Installation des unités systemd (path + service templatisés)..."
SRC_DIR="$(cd "$(dirname "$0")" && pwd)/systemd"
if [[ -d "$SRC_DIR" ]]; then
  install -m 644 "$SRC_DIR/ipastore-update@.path"            /etc/systemd/system/ipastore-update@.path
  install -m 644 "$SRC_DIR/ipastore-update@.service"         /etc/systemd/system/ipastore-update@.service
  install -m 644 "$SRC_DIR/ipastore-scinsta-build@.path"     /etc/systemd/system/ipastore-scinsta-build@.path
  install -m 644 "$SRC_DIR/ipastore-scinsta-build@.service"  /etc/systemd/system/ipastore-scinsta-build@.service
  install -m 644 "$SRC_DIR/ipastore-scinsta-cancel@.path"    /etc/systemd/system/ipastore-scinsta-cancel@.path
  install -m 644 "$SRC_DIR/ipastore-scinsta-cancel@.service" /etc/systemd/system/ipastore-scinsta-cancel@.service
  systemctl daemon-reload
  systemctl enable --now \
    ipastore-update@dev.path \
    ipastore-scinsta-build@dev.path \
    ipastore-scinsta-cancel@dev.path
  echo "  units activées :"
  echo "    ipastore-update@dev.path"
  echo "    ipastore-scinsta-build@dev.path"
  echo "    ipastore-scinsta-cancel@dev.path"
else
  echo "  /!\\ $SRC_DIR absent — unités systemd non installées."
  echo "      (normal si tu lances bootstrap-dev.sh depuis un clone sparse qui exclut deploy/)"
fi

echo "[bootstrap] Terminé."
echo
echo "Étapes suivantes :"
echo "  1. git clone -b dev https://github.com/mxtght/IPAStore.git /opt/sideserver-dev"
echo "  2. Créer /opt/sideserver-dev/.env (CONTAINER_NAME, HOST_PORT=8080, ENV_FILE=/etc/ipastore/dev.env, STORE_PATH=/srv/store-dev)"
echo "  3. cd /opt/sideserver-dev && docker compose up -d --build"
echo
echo "Le script ./website-management.sh (dans le clone) gère l'environnement dev."
echo "Utilise ./website-management.sh sans argument pour le menu interactif."
