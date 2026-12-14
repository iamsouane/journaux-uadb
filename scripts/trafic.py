#!/usr/bin/env python3
"""Génère un trafic varié pendant N secondes, pour remplir le tableau de bord Kibana.

Mélange : catalogue (lecture), commandes valides (avec ou sans téléphone), produit inconnu (404),
stock insuffisant (409), demande invalide (400), accès refusé (401).

    python3 scripts/trafic.py 120        # 120 s, environ 20 requêtes/s
"""
import random
import sys
import threading
import time

import outils as o

DUREE = float(sys.argv[1]) if len(sys.argv) > 1 else 60
compteurs = {}
verrou = threading.Lock()


def une_requete():
    tirage = random.random()
    if tirage < 0.50:
        code = o.http(f"{o.GW}/api/produits")[0]
    elif tirage < 0.70:
        telephone = random.choice([None, "77 {:03d} {:02d} {:02d}".format(
            random.randint(0, 999), random.randint(0, 99), random.randint(0, 99))])
        code = o.commander(produit=random.randint(1, 3), quantite=1, telephone=telephone)[0]
    elif tirage < 0.80:
        code = o.http(f"{o.GW}/api/produits/999")[0]
    elif tirage < 0.88:
        code = o.commander(produit=4, quantite=500)[0]
    elif tirage < 0.95:
        code = o.http(f"{o.GW}/api/commandes", methode="POST", corps={"produitId": 0, "quantite": 0})[0]
    else:
        code = o.http(f"{o.SUP}/api/supervision/etat")[0]
    with verrou:
        compteurs[code] = compteurs.get(code, 0) + 1


def travailleur(fin):
    while time.monotonic() < fin:
        une_requete()
        time.sleep(0.2)


for produit in (1, 2, 3):
    o.reapprovisionner(produit, 200)
fin = time.monotonic() + DUREE
fils = [threading.Thread(target=travailleur, args=(fin,)) for _ in range(4)]
for f in fils:
    f.start()
for f in fils:
    f.join()
# Stocks remis à niveau pour les essais suivants (le produit 4 reste rare : il produit des 409)
for produit in (1, 2, 3):
    o.reapprovisionner(produit, 200)
o.reapprovisionner(4, 1)
print("Réponses par code HTTP :", dict(sorted(compteurs.items())))
