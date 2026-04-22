"""Configuration runtime chargée depuis les variables d'environnement.

Toutes les variables sont lues au démarrage du processus.
Les valeurs sensibles (DB_URL, SECRET_FILE) doivent être injectées
via /etc/ipastore/{prod,dev}.env monté en env_file dans docker-compose.
"""
from __future__ import annotations

import os
import secrets
from pathlib import Path


def _required(name: str) -> str:
    """Lit une variable d'environnement obligatoire. Lève RuntimeError si absente."""
    val = os.environ.get(name)
    if not val:
        raise RuntimeError(
            f"Variable d'environnement {name} requise. "
            f"Voir .env.example et /etc/ipastore/{{prod,dev}}.env."
        )
    return val


class Config:
    # ── Base de données ──────────────────────────────────────────────────────
    # La connection string n'est plus exigée au boot : elle est résolue
    # dynamiquement par app.db_config.resolve_db_url() (db.json → env var).
    # Le conteneur doit pouvoir démarrer même avant la config BDD pour afficher
    # la page /setup/database.

    # ── Système de fichiers du magasin ───────────────────────────────────────
    # STORE_DIR est monté depuis l'hôte (/srv/store-prod) via le volume
    # Docker, ce qui permet la persistance entre rebuilds.
    STORE_DIR = Path(os.environ.get("IPASTORE_STORE_DIR", "/srv/store"))
    IPAS_DIR = STORE_DIR / "ipas"
    ICONS_DIR = STORE_DIR / "icons"
    SCREENSHOTS_DIR = STORE_DIR / "screenshots"
    NEWS_DIR = STORE_DIR / "news"

    # ── Clé secrète de session ───────────────────────────────────────────────
    # Fichier binaire de 64 octets utilisé par itsdangerous pour signer les
    # cookies. Monté depuis /etc/ipastore/ pour survivre aux rebuilds.
    SECRET_KEY_FILE = Path(
        os.environ.get("IPASTORE_SECRET_FILE", "/etc/ipastore/secret_key")
    )

    # URL publique du serveur, utilisée pour construire les liens dans source.json.
    # Doit être définie dans /etc/ipastore/{prod,dev}.env via IPASTORE_BASE_URL.
    DEFAULT_BASE_URL = os.environ.get("IPASTORE_BASE_URL", "")

    # ── Sessions ─────────────────────────────────────────────────────────────
    SESSION_COOKIE = "ipastore_session"
    SESSION_MAX_AGE = 60 * 60 * 24 * 30  # 30 jours en secondes

    # ── Système de mise à jour ───────────────────────────────────────────────
    # Mono-env : ENV_NAME vaut toujours "prod" et sert uniquement de suffixe
    # pour les fichiers /etc/ipastore/*.{env,version} et les flags I/O
    # (update-requested-prod, scinsta-build-requested-prod, etc.). Ne pilote
    # plus aucun comportement : le module updates est toujours release-based.
    ENV_NAME = os.environ.get("IPASTORE_ENV", "prod")
    GITHUB_REPO = os.environ.get("IPASTORE_GITHUB_REPO", "mxtght/IPAStore")

    # /etc/ipastore est partagé entre l'hôte et les deux conteneurs via volume.
    # Le conteneur y lit le token GitHub et y écrit le flag de déclenchement MAJ.
    IPASTORE_ETC = Path(os.environ.get("IPASTORE_ETC_DIR", "/etc/ipastore"))

    # Fichier lu par read_current_version() : contient le tag de la dernière
    # release déployée (ex: "v1.0.0") ou une ref rolling (ex: "rolling-abc1234").
    VERSION_FILE = IPASTORE_ETC / f"{ENV_NAME}.version"

    # Fichier-drapeau écrit par request_update() et surveillé par le path unit
    # systemd ipastore-update@{env}.path sur l'hôte. Sa création déclenche le
    # service qui exécute website-management {env}-update puis supprime le fichier.
    UPDATE_FLAG_FILE = IPASTORE_ETC / f"update-requested-{ENV_NAME}"

    # Intervalle de la vérification automatique des MAJ en arrière-plan.
    UPDATE_CHECK_INTERVAL_SECONDS = 6 * 3600


def load_secret_key() -> bytes:
    """Charge ou génère la clé secrète de signature des sessions.

    Si le fichier n'existe pas (premier démarrage), génère 64 octets aléatoires
    et les persiste avec droits 600. Le fichier est monté depuis l'hôte donc
    survit aux rebuilds du conteneur.
    """
    path = Config.SECRET_KEY_FILE
    if path.exists():
        return path.read_bytes()
    path.parent.mkdir(parents=True, exist_ok=True)
    key = secrets.token_bytes(64)
    path.write_bytes(key)
    path.chmod(0o600)
    return key


def ensure_dirs() -> None:
    """Crée les sous-dossiers du store s'ils n'existent pas encore."""
    for d in (Config.IPAS_DIR, Config.ICONS_DIR, Config.SCREENSHOTS_DIR, Config.NEWS_DIR):
        d.mkdir(parents=True, exist_ok=True)
