"""Sentinelle en arrière-plan : tourne à chaque démarrage (service systemd).

Boucle : mesurer l'occupation de / → écrire status.json + daemon.log →
si au-delà du seuil : nettoyage AUTOMATIQUE limité aux cibles sûres
(journal, cache APT, vieilles archives de logs) — jamais la corbeille,
jamais Timeshift, jamais les documents.
"""
import json
import os
import signal
import sys
import time

from . import agent, config

_tourne = True


def _stop(sig, frame):
    global _tourne
    _tourne = False


def un_cycle() -> dict:
    """Un cycle de surveillance (appelable aussi pour les tests)."""
    occ = config.occupation_pct()
    etat = {"date": time.strftime("%Y-%m-%d %H:%M:%S"),
            "occupation_pct": occ, "seuil": config.DD_SEUIL,
            "pid": os.getpid(), "actions": []}
    config.etat_set("occupation_pct", str(occ))
    config.etat_set("dernier_cycle", etat["date"])

    if occ >= config.DD_SEUIL:
        if agent.sudo_absent():
            etat["actions"].append("seuil dépassé mais sudo non interactif "
                                   "indisponible : nettoyage auto sauté")
        else:
            res = agent.executer("disk_clean", {"auto": True,
                                                "targets": list(config.TARGETS_SURS)})
            libere = res.get("libere_total", 0)
            etat["actions"].append(
                f"nettoyage auto (journal/apt/vieuxlogs) : {agent.humain(libere)} libérés")
            config.etat_set("nettoyage_libere", str(libere))
            config.etat_set("nettoyage_date", etat["date"])
    status = json.dumps(etat, ensure_ascii=False)
    with open(config.DD_STATUS, "w") as f:
        f.write(status)
    with open(config.DD_LOG, "a") as f:
        f.write(f"{etat['date']}  occupation {occ} %  "
                f"{' ; '.join(etat['actions']) or 'rien à signaler'}\n")
    return etat


def verrou() -> int:
    """Verrou anti-doublon : renvoie le pid porteur du verrou (0 si acquis)."""
    chemin = os.path.join(config.DD_HOME, "daemon.pid")
    try:
        with open(chemin) as f:
            ancien_pid = int(f.read().strip())
        os.kill(ancien_pid, 0)  # 0 = vérifier l'existence
        return ancien_pid       # un daemon vit déjà
    except (ValueError, ProcessLookupError, PermissionError):
        pass
    except FileNotFoundError:
        pass
    with open(chemin, "w") as f:
        f.write(str(os.getpid()))
    return 0


def main(intervalle: int = 0):
    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    intervalle = intervalle or config.DD_INTERVALLE
    ancien = verrou()
    if ancien:
        print(f"Un daemon tourne déjà (pid {ancien}) — rien à lancer.", flush=True)
        sys.exit(0)
    with open(config.DD_LOG, "a") as f:
        f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')}  daemon démarré "
                f"(pid {os.getpid()}, intervalle {intervalle}s, seuil "
                f"{config.DD_SEUIL}%)\n")
    while _tourne:
        try:
            un_cycle()
        except Exception as e:
            with open(config.DD_LOG, "a") as f:
                f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')}  ERREUR cycle : {e}\n")
        for _ in range(intervalle):
            if not _tourne:
                break
            time.sleep(1)
    os.path.exists(os.path.join(config.DD_HOME, "daemon.pid")) and \
        os.unlink(os.path.join(config.DD_HOME, "daemon.pid"))


if __name__ == "__main__":
    main()
