"""Les mains du docteur : outils réels d'audit, de mesure et de nettoyage.

Chaque outil est déclaratif (nom, description, schéma d'arguments) pour que
le moteur de workflows puisse valider avant d'exécuter. Toute commande shell
utilisateur passe par safety.verifier_shell (liste blanche stricte).
"""
import os
import re
import shutil
import subprocess
import time

from . import config, safety

C_G = "\033[92m"; C_R = "\033[91m"; C_Y = "\033[93m"; C_B = "\033[94m"; C_0 = "\033[0m"


# ------------------------------------------------------------------ utilitaires
def run(cmd: list, sudo_ok: bool = True, timeout: int = 120) -> tuple:
    """Exécute une commande ; sudo non interactif si nécessaire. → (code, sortie)."""
    if cmd[0] == "sudo" and sudo_ok and os.geteuid() != 0:
        try:
            subprocess.run(["sudo", "-n", "true"], capture_output=True, timeout=10)
        except Exception:
            return 99, "[sudo indisponible sans mot de passe — action sautée]"
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return p.returncode, (p.stdout or "") + (p.stderr or "")
    except FileNotFoundError:
        return 98, f"[commande absente : {cmd[0]}]"
    except subprocess.TimeoutExpired:
        return 97, "[timeout]"


def du_octets(chemin: str) -> int:
    code, sortie = run(["du", "-sb", chemin], sudo_ok=False, timeout=60)
    if code == 0 and sortie:
        return int(sortie.split()[0])
    return 0


def humain(n: int) -> str:
    f = 1024.0
    for u in ["o", "Kio", "Mio", "Gio", "Tio"]:
        if n < f:
            return f"{n:.1f} {u}" if u != "o" else f"{n:.0f} {u}"
        n /= f
    return f"{n:.1f} Pio"


def sudo_absent() -> bool:
    if os.geteuid() == 0:
        return False
    code, _ = run(["sudo", "-n", "true"], sudo_ok=False)
    return code != 0


# ------------------------------------------------------------ OUTIL 1 : audit
def out_disk_audit(args: dict) -> dict:
    """Qui remplit le disque : Timeshift, journal, APT, caches, corbeille, fantômes."""
    res = {"occupation_pct": config.occupation_pct(), "zones": {}, "notes": []}
    zones = res["zones"]
    zones["journal_systemd"] = {
        "octets": _journal_octets(),
        "conseil": "borné à 100 Mo par le nettoyage"}
    if os.path.isdir("/var/cache/apt/archives"):
        zones["cache_apt"] = {"octets": du_octets("/var/cache/apt/archives"),
                              "conseil": "apt-get clean"}
    trash = os.path.expanduser("~/.local/share/Trash")
    if os.path.isdir(trash):
        zones["corbeille"] = {"octets": du_octets(trash), "conseil": "vidage corbeille"}
    thumbs = os.path.expanduser("~/.cache/thumbnails")
    if os.path.isdir(thumbs):
        zones["miniatures"] = {"octets": du_octets(thumbs), "conseil": "regénérables"}
    ts = "/run/timeshift" if os.path.isdir("/run/timeshift") else "/timeshift"
    if os.path.isdir("/timeshift"):
        ts = "/timeshift"
    if os.path.isdir(ts):
        zones["timeshift"] = {"octets": du_octets(ts),
                              "conseil": "garder 2-3 snapshots seulement"}
    fantomes = _fichiers_fantomes()
    if fantomes:
        res["fantomes"] = fantomes
        res["notes"].append("des fichiers supprimés sont encore ouverts (redémarrer "
                            "le programme concerné pour libérer)")
    # plus gros répertoires de /home/<user>
    home = os.path.expanduser("~")
    gros = []
    for nom in sorted(os.listdir(home)):
        p = os.path.join(home, nom)
        if os.path.isdir(p) and not nom.startswith("."):
            octets = du_octets(p)
            if octets > 100 * 1024 * 1024:
                gros.append({"chemin": p, "octets": octets})
    gros.sort(key=lambda x: -x["octets"])
    res["gros_dossiers_home"] = gros[:8]
    return res


def _journal_octets() -> int:
    code, sortie = run(["journalctl", "--disk-usage"], sudo_ok=True)
    m = re.search(r"([\d.]+)([KMGT]?)i?B", sortie)
    if code == 0 and m:
        facteur = {"": 1, "K": 1024, "M": 1024**2, "G": 1024**3, "T": 1024**4}
        return int(float(m.group(1)) * facteur.get(m.group(2), 1))
    return 0


def _fichiers_fantomes() -> list:
    code, sortie = run(["lsof", "-nP", "+L1"], sudo_ok=False, timeout=60)
    fantomes = []
    if code == 0:
        for ligne in sortie.splitlines()[1:]:
            parts = ligne.split()
            if len(parts) >= 7 and parts[0] not in ("COMMAND",):
                try:
                    size = int(parts[6]) if parts[6].isdigit() else 0
                except ValueError:
                    size = 0
                if size > 50 * 1024 * 1024:
                    fantomes.append({"processus": parts[0], "taille_octets": size})
    return fantomes[:5]


# ---------------------------------------------------------- OUTIL 2 : nettoyage
def out_disk_clean(args: dict) -> dict:
    """Purge par cibles. auto=True : uniquement journal/apt/vieuxlogs, sans question."""
    cibles = args.get("targets") or list(config.TARGETS_SURS if args.get("auto")
                                        else ["journal", "apt", "vieuxlogs",
                                              "miniatures", "corbeille"])
    confirm = bool(args.get("confirm", False))
    res = {"actions": [], "libere_total": 0, "sudo_absent": sudo_absent()}
    for cible in cibles:
        avant = _octets_cible(cible)
        detail, ok = _purge_cible(cible, confirm, args.get("auto", False))
        apres = _octets_cible(cible)
        libere = max(0, avant - apres) if ok else 0
        res["libere_total"] += libere
        res["actions"].append({"cible": cible, "ok": ok, "detail": detail,
                               "libere": libere})
    return res


def _octets_cible(cible: str) -> int:
    chemin = {
        "journal": None, "apt": "/var/cache/apt/archives",
        "vieuxlogs": "/var/log", "miniatures": os.path.expanduser("~/.cache/thumbnails"),
        "corbeille": os.path.expanduser("~/.local/share/Trash"),
    }.get(cible)
    if cible == "journal":
        return _journal_octets()
    if chemin and os.path.isdir(chemin):
        return du_octets(chemin)
    return 0


def _purge_cible(cible: str, confirm: bool, auto: bool) -> tuple:
    if cible in ("miniatures", "corbeille") and auto:
        return ("jamais en automatique (données utilisateur) — demandé explicitement", False)
    if confirm and not auto:
        rep = input(f"  purger « {cible} » ? [O/n] ").strip().lower()
        if rep not in ("", "o", "oui", "y"):
            return ("annulé par l'utilisateur", False)
    if cible == "journal":
        code, s = run(["sudo", "-n", "journalctl", "--vacuum-size=100M"])
        return ("journalctl --vacuum-size=100M", code == 0)
    if cible == "apt":
        code, s = run(["sudo", "-n", "apt-get", "clean"])
        return ("apt-get clean", code == 0)
    if cible == "vieuxlogs":
        for motif in ("*.gz", "*.1", "*.old"):
            run(["sudo", "-n", "find", "/var/log", "-type", "f", "-name", motif,
                 "-mtime", "+7", "-delete"])
        return ("archives de /var/log plus vieilles que 7 jours", True)
    if cible == "miniatures":
        run(["find", os.path.expanduser("~/.cache/thumbnails"), "-type", "f",
             "-mmin", "+10080", "-delete"], sudo_ok=False)
        return ("miniatures de plus de 7 jours", True)
    if cible == "corbeille":
        base = os.path.expanduser("~/.local/share/Trash")
        for sous in ("files", "info"):
            run(["find", os.path.join(base, sous), "-mindepth", "1", "-delete"],
                sudo_ok=False)
        return ("corbeille vidée", True)
    if cible == "timeshift":
        code, s = run(["sudo", "-n", "timeshift", "--list"], sudo_ok=False)
        if code != 0:
            return ("timeshift absent ou liste impossible", False)
        return ("timeshift : voir « docteur-disque.sh » pour choisir les snapshots "
                "à garder (2-3 conseillés)", False)
    return (f"cible inconnue : {cible}", False)


# ------------------------------------------------------ OUTIL 3 : qui écrit MAINTENANT
def out_top_writers(args: dict) -> dict:
    minutes = int(args.get("minutes", 1))
    res = {"minutes": minutes, "fichiers": []}
    code, sortie = run(["find", "/var", "/tmp", os.path.expanduser("~"),
                        "-xdev", "-type", "f", "-mmin", f"-{minutes}",
                        "-printf", "%s %p\\n"], sudo_ok=False, timeout=90)
    lignes = []
    for ligne in sortie.splitlines():
        try:
            taille, chemin = ligne.split(" ", 1)
            lignes.append((int(taille), chemin))
        except ValueError:
            continue
    lignes.sort(reverse=True)
    for taille, chemin in lignes[:15]:
        if taille >= 1024 * 1024 or "/var/log" in chemin or "/journal" in chemin:
            res["fichiers"].append({"octets": taille, "chemin": chemin})
    return res


# ------------------------------------------------------- OUTIL 4 : sticky audit
def out_sticky_audit(args: dict) -> dict:
    corriger = bool(args.get("corriger", False))
    res = {"dirs": [], "world_writable_sans_sticky": [], "fichiers_tous_modifiables": []}
    for d in config.STICKY_DIRS:
        if not os.path.isdir(d):
            continue
        mode = os.stat(d).st_mode
        perms = oct(mode & 0o7777)
        ok = (mode & 0o1777) == 0o1777
        entree = {"chemin": d, "mode": perms, "ok": ok}
        if not ok and corriger:
            code, s = run(["sudo", "-n", "chmod", "1777", d])
            entree["corrigé"] = code == 0
            ok = entree["corrigé"]
        res["dirs"].append(entree)
    code, sortie = run(["find", "/tmp", "/var/tmp", "-xdev", "-type", "d",
                        "-perm", "-0002", "!", "-perm", "-1000"], sudo_ok=False, timeout=60)
    res["world_writable_sans_sticky"] = [l for l in sortie.splitlines() if l][:15]
    code, sortie = run(["find", "/tmp", "/var/tmp", "-xdev", "-type", "f",
                        "-perm", "-0002"], sudo_ok=False, timeout=60)
    res["fichiers_tous_modifiables"] = [l for l in sortie.splitlines() if l][:15]
    return res


# ------------------------------------------------------------ OUTIL 5 : bench
def out_bench(args: dict) -> dict:
    mo = int(args.get("mo", config.DD_BENCH_MB))
    cle = args.get("cle", "bench")
    doss = config.DD_HOME
    tmp = os.path.join(doss, f"bench-{cle}.bin")
    config.etat_set(f"{cle}_mo", str(mo))
    code, s = run(["dd", "if=/dev/zero", f"of={tmp}", "bs=1M", f"count={mo}",
                   "conv=fdatasync"], sudo_ok=False, timeout=300)
    ecriture = _vitesse_dd(s)
    code2, s2 = run(["dd", f"if={tmp}", "of=/dev/null", "bs=1M"], sudo_ok=False,
                    timeout=300)
    lecture = _vitesse_dd(s2)
    os.path.exists(tmp) and os.unlink(tmp)
    config.etat_set(f"{cle}_ecriture", str(ecriture))
    config.etat_set(f"{cle}_lecture", str(lecture))
    return {"ecriture_Mo_s": ecriture, "lecture_Mo_s": lecture, "mo_testes": mo,
            "cle": cle}


def _vitesse_dd(sortie: str) -> float:
    m = re.search(r"([\d.,]+)\s*(GB|MB|kB)/s", sortie)
    if not m:
        return 0.0
    val = float(m.group(1).replace(",", "."))
    return val * 1000 if m.group(2) == "kB" else val


# ------------------------------------------------- OUTIL 6 : shell sous liste blanche
def out_shell(args: dict) -> dict:
    cmd = args.get("commande", "")
    verdict, raison = safety.verifier_shell(cmd)
    if verdict != safety.Verdict.OK:
        return {"refuse": True, "raison": raison, "commande": cmd}
    code, sortie = run(cmd.split(), sudo_ok=False, timeout=60)
    return {"refuse": False, "code": code, "sortie": sortie[:2000], "commande": cmd}


# ------------------------------------------------------------ OUTIL 7 : rapport
def out_report(args: dict) -> dict:
    occ = config.occupation_pct()
    bench = (config.etat_get("bench_ecriture") or "?",
             config.etat_get("bench_lecture") or "?")
    nettoyage = config.etat_get("nettoyage_libere") or "0"
    return {"resume": (
        f"Disque à {occ} % (seuil auto {config.DD_SEUIL} %). "
        f"Dernier nettoyage : {humain(int(nettoyage))} libérés. "
        f"Benchmark : écriture {bench[0]} Mo/s, lecture {bench[1]} Mo/s.")}


# ------------------------------------------------------- registre des outils
OUTILS = {
    "disk_audit":    {"fn": out_disk_audit,    "args": {},
                      "desc": "audit complet du disque (read-only)"},
    "disk_clean":    {"fn": out_disk_clean,    "args": {"targets": list, "confirm": bool, "auto": bool},
                      "desc": "purge par cibles sûres (journal, apt, vieuxlogs, miniatures, corbeille)"},
    "top_writers":   {"fn": out_top_writers,   "args": {"minutes": int},
                      "desc": "fichiers modifiés depuis N minutes (attraper le coupable)"},
    "sticky_audit":  {"fn": out_sticky_audit,  "args": {"corriger": bool},
                      "desc": "vérifie 1777 sur /tmp /var/tmp /dev/shm (+scan world-writable)"},
    "bench":         {"fn": out_bench,         "args": {"mo": int, "cle": str},
                      "desc": "vitesse écriture/lecture (dd)"},
    "shell":         {"fn": out_shell,         "args": {"commande": str},
                      "desc": "commande shell sous liste blanche stricte"},
    "report":        {"fn": out_report,        "args": {},
                      "desc": "résumé de situation"},
}


def executer(outil: str, args: dict) -> dict:
    """Point d'entrée unique : valide les arguments puis exécute l'outil."""
    if outil not in OUTILS:
        return {"erreur": f"outil inconnu : {outil}"}
    schema = OUTILS[outil]["args"]
    for cle, valeur in args.items():
        if cle not in schema:
            return {"erreur": f"argument inconnu '{cle}' pour {outil}"}
        if not safety._type_ok(valeur, schema[cle]):
            return {"erreur": f"'{cle}' doit être {schema[cle].__name__}"}
    t0 = time.time()
    resultat = OUTILS[outil]["fn"](args)
    resultat["_outil"] = outil
    resultat["_secondes"] = round(time.time() - t0, 1)
    return resultat
