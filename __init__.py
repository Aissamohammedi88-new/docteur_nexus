"""Docteur-IA — cerveau de surveillance et de nettoyage pour Linux Mint.

Modules :
  config    — chemins et seuils (surchargables par variables d'environnement DD_*)
  safety    — liste noire / liste blanche des commandes, garde-fous
  brain     — cerveau : modèle Phi (PyTorch + transformers) + moteur local de secours
  workflows — moteur de workflows YAML + création de workflow à partir d'un prompt
  agent     — outils d'action (« mains ») et boucle agent
  daemon    — sentinelle en arrière-plan (systemd) : surveille, alerte, nettoie
  cli       — interface en ligne de commande
"""

__version__ = "1.1.0"
