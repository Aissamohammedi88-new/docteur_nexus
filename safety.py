"""Garde-fous : rien de destructeur ne peut passer sans confirmation humaine.

Le docteur-ia est un agent d'administration de TON poste (Linux Mint).
Il n'a aucun outil d'attaque : uniquement des opérations de surveillance,
de mesure et de nettoyage raisonné. Toute commande passant par l'outil
shell est comparée à une liste blanche ; toute commande contenant un
motif de la liste noire est refusée, sans exception, même sur demande
du modèle ou d'un workflow.
"""
import re
import shlex
import shutil

# ---------------------------------------------------------------- liste noire
DENYLIST = [
    r"\brm\s+(-[a-zA-Z]*\s+)*-r[a-zA-Z]*\s+/(?!home)",        # rm -r /… hors /home
    r"\brm\s+-rf\s+~",
    r"\brm\s+-rf\s+\$HOME",
    r"\bmkfs(\.\w+)?\b",
    r"\bdd\s+[^;]*\bof=/dev/(sd|nvme|vd|hd)",
    r":\(\)\s*\{\s*:\|:\s*&\s*\}\s*;",                        # fork bomb
    r"\bshutdown\b|\breboot\b|\bhalt\b|\bpoweroff\b",
    r"\bchmod\s+-R\s+777\s+/\b",
    r"\bchown\s+-R\s+.*\s+/\b",
    r">\s*/dev/(sd|nvme|hd|vd)",
    r"\bmv\s+.*\s+/dev/(sd|nvme|hd|vd)",
    r"\bcurl\b[^|]*\|\s*(sudo\s+)?(ba)?sh\b",                 # curl | sh
    r"\bwget\b[^|]*\|\s*(sudo\s+)?(ba)?sh\b",
    r"\bapt\s+remove\s+.*systemd\b",
    r"\badduser\b.*sudo|\busermod\s+-aG\s+sudo",
    r"\bpasswd\b",
    r"\bkill\s+-9\s+1\b|\bkillall\s+-9\b.*systemd",
    r"\btruncate\s+-s\s*0\s+/etc/",
    r"\bvirsh\b|\bxen\b|\bcrond?ontab\s+-r\b",
    r"\bnmap\b|\bhydra\b|\bjohn\b|\bhashcat\b",               # pas d'outils d'attaque
    r"\bmsfconsole\b|\bmetasploit\b|\bnikto\b|\bsqlmap\b",
]
_DENY_RES = [re.compile(p) for p in DENYLIST]

# ------------------------------------------------------------- liste blanche
# Commandes autorisées via l'outil shell_sans_crainte (lecture / mesure).
WHITELIST_BINAIRES = [
    "ls", "df", "du", "free", "ps", "uptime", "cat", "head", "tail", "stat",
    "find", "grep", "sort", "wc", "lsof", "systemctl", "journalctl", "whoami",
    "uname", "hostname", "date", "mount", "swapon", "lsblk", "file", "id",
    "pgrep", "vmstat", "iostat", "fc-list", "echo", "printf", "which", "du",
]
_RE_INSECURE_CHARS = re.compile(r"[;&|`$><\\]|^\s*sudo\b")


class Verdict:
    OK = "ok"
    REFUSE = "refuse"


def verifier_shell(commande: str) -> tuple:
    """Verdict (statut, raison) pour une commande shell proposée.

    Règles : les caractères d'enchaînement (`;`, `|`, `&`, `>`, `` ` ``, `$`)
    sont interdits (pas de commande composée), `sudo` direct interdit dans
    l'outil shell (l'escalade passe par des outils dédiés), et chaque binaire
    doit être dans la liste blanche. En dernier lieu, la liste noire tranche.
    """
    cmd = commande.strip()
    if not cmd:
        return Verdict.REFUSE, "commande vide"
    if _RE_INSECURE_CHARS.search(cmd):
        return Verdict.REFUSE, "caractère interdit ou sudo direct dans l'outil shell"
    try:
        parts = shlex.split(cmd)
    except ValueError:
        return Verdict.REFUSE, "impossible de découper la commande"
    if not parts:
        return Verdict.REFUSE, "commande vide"
    binaire = parts[0]
    if shutil.which(binaire) is None:
        return Verdict.REFUSE, f"binaire inconnu : {binaire}"
    if binaire not in WHITELIST_BINAIRES:
        return Verdict.REFUSE, f"binaire non autorisé : {binaire} (liste blanche)"
    for rx in _DENY_RES:
        if rx.search(cmd):
            return Verdict.REFUSE, f"motif de la liste noire : {rx.pattern}"
    return Verdict.OK, ""


def verifier_workflow(wf: dict, outils_connus: dict) -> list:
    """Valide la structure d'un workflow. Renvoie la liste des erreurs ([] = ok)."""
    erreurs = []
    if not isinstance(wf, dict):
        return ["le workflow doit être un dictionnaire YAML"]
    if not isinstance(wf.get("name"), str) or not wf["name"].strip():
        erreurs.append("champ 'name' manquant ou vide")
    if not isinstance(wf.get("steps"), list) or not wf["steps"]:
        erreurs.append("champ 'steps' manquant, vide ou pas une liste")
        return erreurs
    if wf.get("on_error") not in (None, "continue", "stop"):
        erreurs.append("on_error doit valoir 'continue' ou 'stop'")
    for i, etape in enumerate(wf["steps"], 1):
        if not isinstance(etape, dict) or "tool" not in etape:
            erreurs.append(f"étape {i} : objet attendu avec un champ 'tool'")
            continue
        outil = etape["tool"]
        if outil not in outils_connus:
            erreurs.append(f"étape {i} : outil inconnu '{outil}' "
                           f"(outils connus : {', '.join(sorted(outils_connus))})")
            continue
        args = etape.get("args", {}) or {}
        schema = outils_connus[outil]["args"]
        for cle, valeur in args.items():
            if cle not in schema:
                erreurs.append(f"étape {i} : argument inconnu '{cle}' pour {outil} "
                               f"(attendus : {', '.join(schema) or 'aucun'})")
            elif not _type_ok(valeur, schema[cle]):
                erreurs.append(f"étape {i} : argument '{cle}' de {outil} doit être "
                               f"{schema[cle].__name__}, reçu {type(valeur).__name__}")
    return erreurs


def _type_ok(valeur, type_attendu) -> bool:
    if type_attendu is list:
        return isinstance(valeur, list)
    if type_attendu is bool:
        return isinstance(valeur, bool)
    if type_attendu is int:
        return isinstance(valeur, int) and not isinstance(valeur, bool)
    if type_attendu is str:
        return isinstance(valeur, str)
    return True
