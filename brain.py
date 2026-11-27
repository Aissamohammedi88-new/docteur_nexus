"""Le cerveau : modèle Phi réel (PyTorch + transformers) + moteur local de secours.

BrainRouter répond toujours :
  1. si PyTorch + transformers sont là et que le modèle demandé charge → PhiBrain
  2. sinon → LocalBrain, moteur 100 % hors-ligne (aucune dépendance réseau)
L'usage jamais rompu : si le modèle ne charge pas, l'agent continue à agir.
"""
import json
import os
import re
import time

from . import config

# ------------------------------------------------------------------ Brain Phi
class PhiBrain:
    """Modèle Phi réel chargé via PyTorch (transformers AutoModelForCausalLM).

    Chaîne de dtype essayés : float16 → bfloat16 → float32, avec replis vers des
    modèles plus légers si la RAM ne suffit pas. Le modèle est chargé paresseusement :
    le premier appel décide, les suivants réutilisent.
    """

    nom = "phi-pytorch"

    def __init__(self, modele=None, dtypes=("float16", "bfloat16", "float32")):
        self.modele_demande = modele or config.DD_MODEL
        self.dtypes = dtypes
        self._model = None
        self._tok = None
        self.actif = None          # (nom_modele, dtype) réellement chargé
        self.erreur = None
        os.environ.setdefault("HF_HOME", os.path.join(config.DD_HOME, "hf-cache"))
        os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")

    # --- chargement -----------------------------------------------------------
    def charger(self) -> bool:
        """Essaie de charger un modèle Phi (ou repli) ; True si un modèle tourne."""
        if self._model is not None:
            return True
        if self.erreur and os.environ.get("DD_BRAIN_REESSAI") != "1":
            return False  # ne re-essaie pas un échec dur à chaque message
        try:
            import torch
            from transformers import AutoModelForCausalLM, AutoTokenizer
        except Exception as e:
            self.erreur = f"torch/transformers indisponibles : {e}"
            return False

        torch.set_num_threads(min(2, os.cpu_count() or 1))
        candidats = [self.modele_demande] + [m for m in config.MODELES_REPLI
                                             if m != self.modele_demande]
        for nom in candidats:
            for dtype_name in self.dtypes:
                if self._ram_trop_juste(nom, dtype_name):
                    self.erreur = (f"{nom} [{dtype_name}] : RAM insuffisante "
                                   f"({self._ram_dispo()} MiB dispo)")
                    continue
                try:
                    import torch as t
                    dt = {"float16": t.float16, "bfloat16": t.bfloat16,
                          "float32": t.float32}[dtype_name]
                    tok = AutoTokenizer.from_pretrained(nom)
                    model = AutoModelForCausalLM.from_pretrained(
                        nom, torch_dtype=dt, low_cpu_mem_usage=True)
                    model.eval()
                    self._model, self._tok = model, tok
                    self.actif = (nom, dtype_name)
                    self.erreur = None
                    return True
                except Exception as e:
                    self.erreur = f"{nom} [{dtype_name}] : {e}"
                    self._model, self._tok = None, None
        return False

    @staticmethod
    def _ram_dispo() -> int:
        with open("/proc/meminfo") as f:
            for ligne in f:
                if ligne.startswith("MemAvailable:"):
                    return int(ligne.split()[1]) // 1024
        return 0

    def _ram_trop_juste(self, nom: str, dtype: str) -> bool:
        # Calibration FAITE SUR MESURE mesurée : phi-1_5 (1,42B) fp16 tient avec
        # ~3 Go disponibles (poids fp32 mmap réclamables) — testé pour de vrai.
        facteur = 2.0 if dtype == "float32" else 1.0
        params = 1.42 if "phi-1" in nom else (3.8 if "phi-4-mini" in nom else 0.12)
        besoin = params * 2.05 * facteur * 1024  # MiB, poids fp16 réels
        return besoin > self._ram_dispo() * 1.05  # tenté même limite si cache chaud

    # --- réponse --------------------------------------------------------------
    def repondre(self, message: str, contexte: str = "") -> dict:
        """Réponse du modèle Phi réel. Renvoie {texte, moteur, détails}."""
        if not self.charger():
            return {"texte": None, "moteur": self.nom, "erreur": self.erreur}
        import torch
        consigne = (
            "Tu es Docteur-IA, agent de maintenance Linux Mint. Réponds en français, "
            "brièvement (5 lignes max), concrètement, avec des commandes sûres "
            "si nécessaire. Ne propose jamais de commande destructrice.\n"
        )
        if contexte:
            consigne += f"Contexte système : {contexte}\n"
        texte = f"{consigne}Question: {message}\nRéponse:"
        entree = self._tok(texte, return_tensors="pt")
        t0 = time.time()
        with torch.no_grad():
            sortie = self._model.generate(
                **entree, max_new_tokens=config.DD_MAX_NEW_TOKENS,
                do_sample=False, pad_token_id=self._tok.eos_token_id,
                no_repeat_ngram_size=3,        # anti-boucle (bug observé au test #1)
                repetition_penalty=1.15)       # idem, pénalité de répétition
        duree = time.time() - t0
        reponse = self._tok.decode(
            sortie[0][entree["input_ids"].shape[1]:], skip_special_tokens=True)
        return {"texte": reponse.strip(), "moteur": self.nom,
                "details": {"modele": self.actif[0], "dtype": self.actif[1],
                            "secondes": round(duree, 1)}}


# ------------------------------------------------------------ Brain de secours
INTENTS = [
    ("salutation", r"\b(salut|bonjour|bonsoir|coucou|hello|hi|hey|yo|parle|parler)\b"),
    ("nettoyage", r"\b(nettoie|nettoyer|clean|purge|vide|libère|liberer|libère)\b"),
    ("audit", r"\b(audit|analyse|diagnost|débog|debug|pourquoi|rempl\w+|espace|disque|qui rempl\w+)\b"),
    ("benchmark", r"\b(bench|vitesse|rapide|performance|dd)\b"),
    ("sticky", r"\b(sticky|permission|1777|sécurit\w+)\b"),
    ("espion", r"\b(qui écrit|espion|coupable|grossit|en ce moment)\b"),
    ("statut", r"\b(statut|status|état|santé)\b"),
    ("workflow", r"\b(workflow|automatise|plan|routine)\b"),
    ("liste", r"\b(liste|list|ls|commandes)\b"),
    ("aide", r"\b(aide|help|comment|que peux-tu|qui es-tu|c'est quoi)\b"),
]


class LocalBrain:
    """Moteur 100 % local : détection d'intention + réponses d'expert pré-écrites.

    Ce n'est PAS un LLM : c'est le filet de sécurité qui garantit que le
    docteur répond et agit même sans modèle, sans réseau, sans RAM libre.
    Pour tout ce qu'il ne reconnaît pas, il explique ce qu'il comprend
    et comment obtenir le chat libre (Phi), au lieu de répéter la même phrase.
    """

    nom = "local-secours"

    def repondre(self, message: str, contexte: str = "") -> dict:
        m = message.lower()
        intent = next((nom for nom, rx in INTENTS if re.search(rx, m)), "inconnu")
        texte = self._reponse(intent, message, contexte)
        return {"texte": texte, "moteur": self.nom, "details": {"intent": intent}}

    def _note_phi(self) -> str:
        raison = getattr(self, "raison_phi", None)
        if not raison:
            return ""
        return (f"\n\nNote : la conversation libre exige le cerveau Phi, non chargé "
                f"ici ({raison}). Libère ~3 Go de RAM (ferme les applications) et "
                f"relance : il se chargera tout seul. Ce moteur local suffit pour "
                f"toutes les actions de maintenance.")

    def _reponse(self, intent: str, message: str, contexte: str) -> str:
        ctx = f"\nÉtat mesuré : {contexte}" if contexte else ""
        note = self._note_phi()
        table = {
            "salutation": (
                "Salut ! Je tourne en arrière-plan et je réponds sur la maintenance "
                "du PC. Essaie par exemple : « analyse le disque », « nettoie », "
                "« qui écrit maintenant », « vérifie le sticky bit », "
                "« mesure la vitesse », « statut », ou « crée un workflow : … »." + ctx),
            "nettoyage": (
                "Je peux purger sans risque : journal systemd (borné à 100 Mo), cache APT, "
                "vieilles archives de /var/log, miniatures, corbeille. Dites : "
                "« docteur-ia agent \"nettoie\" --oui » ou lancez le workflow "
                "nettoyage-express. Timeshift et vos documents ne sont jamais touchés "
                "sans confirmation explicite." + ctx),
            "audit": (
                "Je lance un audit : usage de / (df), Timeshift, journal systemd, cache APT, "
                "caches utilisateur, corbeille, fichiers fantômes (supprimés mais ouverts), "
                "plus gros dossiers. Commande : « docteur-ia agent \"analyse le disque\" ». "
                "Sur Mint, 80 % du disque qui se remplit tout seul = Timeshift + journal."
                + ctx),
            "benchmark": (
                "Benchmark écriture/lecture via dd (test de 64 Mo par défaut, "
                "DD_BENCH_MB pour changer). Avant ET après nettoyage pour comparer. "
                "Commande : « docteur-ia agent \"mesure la vitesse\" »." + ctx),
            "sticky": (
                "Sur Mint, /tmp, /var/tmp et /dev/shm doivent être en 1777 (le 't' du sticky "
                "bit empêche chacun d'effacer les fichiers des autres). Je vérifie et propose "
                "la correction : « docteur-ia agent \"vérifie le sticky bit\" »." + ctx),
            "espion": (
                "Pour attraper ce qui remplit le disque pendant que ça arrive : "
                "« docteur-ia agent \"qui écrit maintenant\" » liste les fichiers modifiés "
                "dans les 60 dernières secondes. Un service qui boucle sur ses logs est le "
                "coupable typique." + ctx),
            "statut": ("Le daemon écrit son état en continu dans ~/.docteur-ia/status.json "
                       "(occupation, seuil, dernières actions). Commande : "
                       "« docteur-ia statut »." + ctx),
            "workflow": (
                "Décrivez la routine en une phrase, je crée un fichier YAML validé : "
                "« docteur-ia workflow-nouveau \"chaque matin : audit puis nettoyage léger "
                "puis rapport\" ». Chaque étape est vérifiée contre la liste des outils "
                "avant d'être acceptée." + ctx),
            "liste": (
                "Commandes : docteur-ia chat | agent \"…\" | workflow-liste | "
                "workflow-run <nom> | workflow-nouveau \"…\" | daemon | statut | selftest. "
                "Workflows embarqués : audit-complet, nettoyage-express, sentinelle. "
                "Vos workflows créés par prompt vivent dans ~/.docteur-ia/workflows/."
                + ctx),
            "aide": (
                "Je suis Docteur-IA : je surveille le disque en arrière-plan à chaque "
                "démarrage, j'audite, je nettoie sur ordre, je mesure la vitesse, je "
                "vérifie le sticky bit, et je transforme vos phrases en workflows YAML. "
                "Commandes : docteur-ia chat | agent \"…\" | workflow-liste | statut."
                + note + ctx),
        }
        if intent in table:
            return table[intent]
        # inconnu : réponse variée + ce que je comprends + comment avoir plus
        essai = message.strip()[:60] or "(message vide)"
        variantes = (
            "Je n'ai pas reconnu « {m} » comme une demande de maintenance.\n"
            "Ce que je comprends : « analyse le disque », « nettoie », "
            "« qui écrit maintenant », « vérifie le sticky bit », « mesure la vitesse », "
            "« statut », « liste », « crée un workflow : … ».",
            "« {m} » ne correspond pas à un outil que je connais.\n"
            "Exemples compris : « pourquoi mon disque se remplit ? » (audit), "
            "« nettoie » (purge sûre), « qui écrit maintenant » (espion), "
            "« statut » (daemon), « workflow » (automatisation).",
            "Je suis spécialisé maintenance système, pas conversation générale : "
            "« {m} » sort de mes outils.\nEssayez : « analyse le disque », « nettoie », "
            "« sticky », « vitesse », « statut » — ou « aide » pour tout voir.",
        )
        return variantes[hash(message) % len(variantes)].format(m=essai) + note + ctx


# --------------------------------------------------------------------- Router
_router = None


def get_brain() -> PhiBrain | LocalBrain:
    """Cerveau par défaut : Phi si possible, sinon moteur local (jamais d'échec).

    DD_BRAIN=local force le moteur local (rapide, sans modèle).
    DD_BRAIN=phi exige le modèle (échec visible plutôt que repli silencieux).
    """
    global _router
    if _router is None:
        mode = os.environ.get("DD_BRAIN", "auto")
        phi = PhiBrain()
        if mode == "phi":
            if not phi.charger():
                raise RuntimeError(f"DD_BRAIN=phi mais modèle non chargé : {phi.erreur}")
            _router = phi
        elif mode == "local":
            _router = LocalBrain()
            _router.raison_phi = "DD_BRAIN=local (modèle désactivé)"
        elif phi.charger():
            _router = phi
        else:
            _router = LocalBrain()
            _router.raison_phi = phi.erreur
    return _router


def repondre(message: str, contexte: str = "") -> dict:
    return get_brain().repondre(message, contexte)
