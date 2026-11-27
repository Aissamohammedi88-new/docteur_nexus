# DOCTEUR-IA ▸ OPS-AGENT

Agent pilote de poste — surveillance disque, nettoyage, workflows, réparation et alertes.
Cerveau **Phi** (PyTorch + Transformers) avec **moteur local de secours** si le modèle n'est pas chargeable.

> **Politique stricte** : administration de **MON poste uniquement**.
> Aucun outil d'attaque. **Liste noire impérative** de commandes refusées avant toute exécution.

---

## Sommaire

- [Ce que fait l'agent](#ce-que-fait-lagent)
- [Sécurité](#sécurité)
- [Selftest](#selftest)
- [Installation](#installation)
- [Utilisation](#utilisation)
- [Architecture](#architecture)
- [Outils disponibles](#outils-disponibles)
- [Workflows](#workflows)
- [Configuration](#configuration)
- [Logs & rapports](#logs--rapports)
- [Dépannage](#dépannage)
- [Licence](#licence)

---

## Ce que fait l'agent

| Domaine | Action |
|---|---|
| **Surveillance disque** | `disk_audit` — occupation par zone, seuils d'alerte |
| **Nettoyage** | `disk_clean` — journaux, cache APT, temporaires (léger par défaut) |
| **Réparation** | `repair` — vérification d'intégrité, permissions, services |
| **Sticky bits** | `sticky_audit` — vérifie `/tmp`, `/var/tmp`, `/dev/shm` (0o1777) |
| **Benchmark** | `bench` — I/O lecture/écriture (dd 8 Mo par défaut) |
| **Workflows** | Chaînes d'outils validées (ex. `audit-complet`) |
| **Alertes** | Notification si seuil dépassé ou anomalie détectée |
| **Rapport** | `report` — JSON horodaté écrit dans `DD_HOME/reports/` |

Le tout piloté par un **prompt en langage naturel** → parseur local → workflow validé → exécution.

Exemple :
