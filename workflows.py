"""Moteur de workflows YAML + création de workflow à partir d'une phrase (prompt).

Promesse : chaque étape d'un workflow — créé par le modèle Phi OU par le
parseur local OU écrit à la main — passe par la MÊME validation (outils
connus, arguments connus, types corrects) avant d'être exécutée. Un workflow
invalide est refusé, jamais exécuté à moitié.
"""
import json
import os
import re
import time

import yaml

from . import agent, config, safety


# ------------------------------------------------------------------ chargement
def charger(chemin: str) -> dict:
    with open(chemin) as f:
        return yaml.safe_load(f)


def valider(wf: dict) -> list:
    return safety.verifier_workflow(wf, agent.OUTILS)


def sauver(wf: dict, chemin: str) -> str:
    with open(chemin, "w") as f:
        yaml.safe_dump(wf, f, allow_unicode=True, sort_keys=False)
    return chemin


# ------------------------------------------------------------------- exécution
def executer(wf: dict, source: str = "") -> dict:
    """Exécute les étapes l'une après l'autre ; journal JSON dans DD_RUNS."""
    erreurs = valider(wf)
    if erreurs:
        return {"ok": False, "erreurs": erreurs, "executed": False}
    on_error = wf.get("on_error") or "stop"
    resultats, ok_global, arret = [], True, False
    for i, etape in enumerate(wf["steps"], 1):
        outil = etape["tool"]
        args = etape.get("args", {}) or {}
        print(f"  [{i}/{len(wf['steps'])}] {outil} {json.dumps(args, ensure_ascii=False)}")
        try:
            res = agent.executer(outil, args)
            echec = bool(res.get("erreur")) or outil == "shell" and res.get("refuse")
        except Exception as e:
            res, echec = {"erreur": str(e)}, True
        resultats.append({"step": i, "tool": outil, "args": args, "resultat": res})
        if echec:
            ok_global = False
            if on_error == "stop":
                arret = True
                break
    if any(r["tool"] == "disk_clean" for r in resultats):
        libere = sum(r["resultat"].get("libere_total", 0) for r in resultats
                     if r["tool"] == "disk_clean" and isinstance(r["resultat"], dict))
        config.etat_set("nettoyage_libere", str(libere))
        config.etat_set("nettoyage_date", time.strftime("%Y-%m-%d %H:%M"))
    rapport = {"workflow": wf.get("name"), "source": source,
               "date": time.strftime("%Y-%m-%d %H:%M:%S"),
               "ok": ok_global and not arret, "resultats": resultats}
    chemin_rapport = os.path.join(
        config.DD_RUNS, f"{slug(wf.get('name', 'workflow'))}-{int(time.time())}.json")
    with open(chemin_rapport, "w") as f:
        json.dump(rapport, f, ensure_ascii=False, indent=2)
    rapport["rapport_json"] = chemin_rapport
    return rapport


def slug(texte: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", texte.lower()).strip("-")
    return s[:40] or "workflow"


# ------------------------------------------- création de workflow par prompt
# Règles du parseur local (moteur de secours, déterministe) :
REGLES = [
    (r"\b(audit|analyse|qui rempli|espace|diagnost)", "disk_audit", {}),
    (r"\b(nettoie|nettoyage|clean|purge)", "disk_clean", None),  # args spéciaux
    (r"\b(bench|vitesse|perfo|rapidit)", "bench", {"cle": "bench_wf"}),
    (r"\b(sticky|permission|1777|sécur)", "sticky_audit", {"corriger": False}),
    (r"\b(corrige|répare|repair)", "STICKY_CORRIGE", {}),
    (r"\b(qui écrit|espion|coupable|en ce moment|grossit)", "top_writers", {"minutes": 1}),
    (r"\b(rapport|résumé|resume|bilan)", "report", {}),
]


def creer_depuis_prompt(prompt: str, brain=None) -> dict:
    """Phrase → workflow YAML validé. Essaie le cerveau (Phi) puis le parseur local.

    Renvoie {workflow, moteur, erreurs}. Le workflow n'est PAS sauvegardé ni
    exécuté automatiquement : la validation et l'examen humain viennent d'abord.
    """
    wf = None
    moteur = None
    if brain is not None and getattr(brain, "nom", "") == "phi-pytorch":
        wf, moteur = _via_modele(prompt, brain)
    if wf is None:
        wf = _via_parseur(prompt)
        moteur = "parseur-local"
    erreurs = valider(wf)
    return {"workflow": wf, "moteur": moteur,
            "valide": not erreurs, "erreurs": erreurs}


def _via_modele(prompt: str, brain) -> tuple:
    """Demande au modèle un JSON de workflow, puis le valide SÉVÈREMENT."""
    consigne = (
        "Tu transformes une demande en workflow YAML/JSON. Réponds UNIQUEMENT avec "
        "un objet JSON : {\"name\": str, \"description\": str, \"steps\": [{\"tool\": "
        "str, \"args\": object}]}. Outils autorisés : " +
        ", ".join(f"{k}({', '.join(v['args']) or 'sans args'})"
                  for k, v in agent.OUTILS.items()) +
        ". Aucun autre outil. Demande : " + prompt)
    rep = brain.repondre(consigne)
    texte = rep.get("texte") or ""
    m = re.search(r"\{.*\}", texte, re.S)
    if not m:
        return None, "phi-json-absent"
    try:
        wf = json.loads(m.group(0))
        if "steps" not in wf and "workflow" in wf:
            wf = wf["workflow"]
        wf.setdefault("name", slug(prompt))
        return wf, "phi-pytorch"
    except json.JSONDecodeError:
        return None, "phi-json-invalide"


def _via_parseur(prompt: str) -> dict:
    p = prompt.lower()
    steps = []
    tout = bool(re.search(r"\b(tout|complet|full|entier)\b", p))
    leger = bool(re.search(r"\b(l[ée]ger|light|rapide)\b", p))
    corriger = bool(re.search(r"\b(corrige|répare|repair)\b", p))
    for rx, outil, args in REGLES:
        if outil == "STICKY_CORRIGE":
            for st in steps:
                if st["tool"] == "sticky_audit":
                    st["args"]["corriger"] = True
            continue
        if not re.search(rx, p):
            continue
        if outil == "disk_clean":
            targets = (["journal", "apt"] if leger else
                       ["journal", "apt", "vieuxlogs", "miniatures", "corbeille"])
            if tout or not leger:
                pass
            args = {"targets": targets, "confirm": not tout, "auto": False}
        if outil == "sticky_audit" and corriger:
            args = {"corriger": True}
        if not any(st["tool"] == outil for st in steps):
            steps.append({"tool": outil, "args": args})
    nom = re.sub(r"[^a-zA-Z0-9àâäéèêëîïôöùûüçé ]", "", prompt)[:60].strip()
    return {"name": slug(nom or "workflow utilisateur"),
            "description": prompt.strip()[:120],
            "steps": steps, "on_error": "continue"}
