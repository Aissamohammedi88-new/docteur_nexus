"""Configuration : chemins et seuils, surchargés par variables d'environnement.

DD_HOME        — dossier de données (~/.docteur-ia par défaut ; override pour les tests)
DD_SEUIL       — seuil d'occupation du disque (%) qui déclenche l'action automatique
DD_INTERVALLE  — intervalle du daemon en secondes
DD_MODEL       — nom du modèle HF du cerveau (défaut : microsoft/phi-4-mini-instruct,
                 ramené automatiquement à un modèle léger si la RAM ne suffit pas)
DD_DTYPE       — précision PyTorch : auto | float16 | bfloat16 | float32
DD_BENCH_MB    — taille du test de vitesse en Mo
"""
import os

from . import __version__

DD_HOME = os.environ.get(
    "DD_HOME", os.path.join(os.path.expanduser("~"), ".docteur-ia")
)
os.makedirs(DD_HOME, exist_ok=True)

DD_ETAT = os.path.join(DD_HOME, "etat.conf")          # chiffres mémorisés clé=valeur
DD_LOG = os.path.join(DD_HOME, "daemon.log")          # journal du daemon
DD_STATUS = os.path.join(DD_HOME, "status.json")      # état temps réel lisible
DD_RUNS = os.path.join(DD_HOME, "runs")               # rapports de workflows (JSON)
DD_WORKFLOWS = os.path.join(DD_HOME, "workflows")     # workflows de l'utilisateur
os.makedirs(DD_RUNS, exist_ok=True)
os.makedirs(DD_WORKFLOWS, exist_ok=True)

DD_SEUIL = int(os.environ.get("DD_SEUIL", "85"))      # % occupation → action
DD_INTERVALLE = int(os.environ.get("DD_INTERVALLE", "300"))  # s entre 2 cycles
DD_BENCH_MB = int(os.environ.get("DD_BENCH_MB", "64"))
DD_MAX_NEW_TOKENS = int(os.environ.get("DD_MAX_NEW_TOKENS", "160"))

# Modèle du cerveau. Le défaut est le plus petit des « Phi 4 » ; sur une machine
# modeste, DD_MODEL peut pointer vers microsoft/phi-1_5 (1,3 B, tourne avec 4 Go).
DD_MODEL = os.environ.get("DD_MODEL", "microsoft/phi-4-mini-instruct")
DD_DTYPE = os.environ.get("DD_DTYPE", "auto")

# Modèles de repli, du plus fidèle au plus léger, essayés dans cet ordre si le
# modèle demandé ne tient pas dans la RAM disponible :
MODELES_REPLI = ["microsoft/phi-4-mini-instruct", "microsoft/phi-1_5"]

SEUIL_URGENCE = 95  # % — au-delà, le daemon agit sans attendre le cycle suivant

TARGETS_SURS = ["journal", "apt", "vieuxlogs"]  # seuls cibles du nettoyage AUTO
# jamais touchés en auto : corbeille, timeshift, caches utilisateur (confirmation humaine)

STICKY_DIRS = ["/tmp", "/var/tmp", "/dev/shm"]


def occupation_pct() -> int:
    """Occupation de la racine en %."""
    import shutil
    total, _, libre = shutil.disk_usage("/")
    return int(round((total - libre) / total * 100))


def etat_set(cle: str, valeur: str) -> None:
    """Mémorise une valeur dans etat.conf (clé=valeur, dernière ligne gagne)."""
    lignes = []
    try:
        with open(DD_ETAT) as f:
            lignes = [
                l for l in f.read().splitlines()
                if l and not l.startswith(f"{cle}=")
            ]
    except FileNotFoundError:
        pass
    lignes.append(f"{cle}={valeur}")
    with open(DD_ETAT, "w") as f:
        f.write("\n".join(lignes) + "\n")


def etat_get(cle: str):
    try:
        with open(DD_ETAT) as f:
            resultat = None
            for ligne in f.read().splitlines():
                if ligne.startswith(f"{cle}="):
                    resultat = ligne.split("=", 1)[1]
            return resultat
    except FileNotFoundError:
        return None
