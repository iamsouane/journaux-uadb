#!/usr/bin/env python3
"""Essai de bout en bout de la chaîne des journaux, sur la pile démarrée.

Une requête traverse trois services ; on la retrouve dans Elasticsearch par son identifiant de
corrélation. On vérifie aussi le masquage, le filtrage du bruit, PostgreSQL, les droits des comptes
et une alerte déclenchée par une panne. Utilisé par la CI. Code de sortie 1 au premier échec.

    python3 scripts/verifier.py
"""
import sys
import time

import outils as o


def exiger(nom, condition, limite=60):
    delai = o.attendre(condition, limite)
    if delai is None:
        sys.exit(f"ÉCHEC  {nom} (après {limite} s)")
    print(f"ok     {nom} ({delai} s)", flush=True)


# ------------------------------------------------------------------ la pile répond
exiger("passerelle : le catalogue répond", lambda: o.http(f"{o.GW}/api/produits")[0] == 200, 180)
exiger("Elasticsearch : cluster disponible",
       lambda: o.http(f"{o.ES}/_cluster/health", o.ELASTIC)[1]["status"] in ("green", "yellow"), 60)
exiger("Kibana : disponible",
       lambda: o.http(f"{o.KIBANA}/api/status", o.ELASTIC)[1]["status"]["overall"]["level"] == "available", 180)
exiger("des journaux arrivent dans logs-boutique-default",
       lambda: o.compter({"match_all": {}}, "logs-boutique-default") > 0, 120)

# ------------------------------------------------------------------ corrélation
exiger("la chaîne passerelle -> commande -> catalogue est prête",
       lambda: o.http(f"{o.GW}/api/commandes")[0] == 200 and o.http(f"{o.GW}/api/produits")[0] == 200, 120)
exiger("stocks remis à niveau (essais répétés)", lambda: all(o.reapprovisionner(p) for p in (1, 2, 3)), 30)
reponses = []
ident = o.identifiant("verif")
exiger("une commande est créée",
       lambda: reponses.append(o.commander(produit=1, correlation=ident, telephone="+221 77 123 45 67"))
       or reponses[-1][0] == 201, 60)
code, commande, entetes = reponses[-1]
exiger("la réponse renvoie l'identifiant de corrélation", lambda: entetes.get("X-Correlation-Id") == ident, 1)


def services_vus():
    return {d["service"]["name"] for d in o.documents(o.correlation(ident))}


exiger("la requête est retrouvée dans les trois services qu'elle a traversés",
       lambda: services_vus() >= {"api-gateway", "commande-service", "catalogue-service"}, 60)
docs = o.documents(o.correlation(ident))
creee = next(d for d in docs if d.get("event", {}).get("action") == "commande-creee")
exiger("l'événement métier porte ses champs structurés",
       lambda: creee["commande"]["id"] == commande["id"] and creee["produit"]["id"] == 1, 1)
exiger("chaque ligne indique son instance (service.node.name)",
       lambda: all(d["service"].get("node", {}).get("name") for d in docs), 1)

# ------------------------------------------------------------------ données personnelles
exiger("le téléphone du client est masqué", lambda: "[téléphone masqué]" in creee["message"]
       and "donnees_masquees" in creee.get("tags", []), 1)
exiger("le téléphone n'existe nulle part dans Elasticsearch",
       lambda: o.compter({"query_string": {"query": '"123 45 67"'}}) == 0, 1)

# ------------------------------------------------------------------ bruit
# Fenêtre récente : scripts/mesurer.py bruit indexe volontairement des sondes pendant quelques minutes
exiger("aucune sonde /actuator/health réussie n'est indexée (2 dernières minutes)",
       lambda: o.compter(o.tous({"prefix": {"url.path": "/actuator/health"}},
                                {"range": {"@timestamp": {"gte": "now-2m"}}},
                                {"range": {"http.response.status_code": {"lt": 400}}})) == 0, 1)
exiger("les erreurs de sécurité restent indexées (401 sur /actuator/metrics)",
       lambda: o.http(f"{o.SUP}/actuator/metrics")[0] == 401 and o.compter(o.tous(
           o.terme("url.path", "/actuator/metrics"), o.terme("http.response.status_code", 401))) > 0, 60)

# ------------------------------------------------------------------ PostgreSQL (texte, grok)
exiger("les journaux texte de PostgreSQL sont découpés par grok",
       lambda: o.compter(o.tous(o.terme("service.name", "postgres"), {"exists": {"field": "process.pid"}}),
                         "logs-postgresql-default") > 0, 60)
exiger("aucun échec d'analyse grok ou JSON",
       lambda: o.compter({"terms": {"tags": ["_grok_postgres", "_json_invalide"]}}) == 0, 1)

# ------------------------------------------------------------------ droits
exiger("Elasticsearch : 401 sans compte", lambda: o.http(f"{o.ES}/logs-*/_search")[0] == 401, 1)
exiger("Logstash peut écrire mais pas lire les journaux",
       lambda: o.http(f"{o.ES}/logs-*/_search", o.LOGSTASH_COMPTE)[0] == 403, 1)
exiger("l'analyste peut lire les journaux",
       lambda: o.http(f"{o.ES}/logs-*/_search", o.ANALYSTE)[0] == 200, 1)
exiger("l'analyste ne peut ni écrire ni supprimer",
       lambda: o.http(f"{o.ES}/logs-boutique-default/_doc", o.ANALYSTE, "POST", {"message": "faux"})[0] == 403
       and o.http(f"{o.ES}/logs-boutique-default/_delete_by_query", o.ANALYSTE, "POST",
                  {"query": {"match_all": {}}})[0] == 403, 1)
exiger("Kibana : tableau de bord importé",
       lambda: o.http(f"{o.KIBANA}/api/saved_objects/dashboard/tableau-journaux", o.ELASTIC)[0] == 200, 1)

# ------------------------------------------------------------------ panne -> journal -> alerte
code, instances, _ = o.http(f"{o.SUP}/api/supervision/services/catalogue-service", o.SUPERVISION)
victime = sorted(i["id"] for i in instances["instances"])[0]
panne = f"{o.SUP}/api/supervision/instances/{victime}/panne"
debut = time.time()
exiger("panne injectée sur une instance du catalogue",
       lambda: o.http(panne, o.ADMIN, "PUT", {"statut": "DOWN", "raison": "essai verifier.py"})[0] == 204, 5)
try:
    exiger("la transition UP -> DOWN est journalisée en WARN",
           lambda: o.compter(o.tous(o.terme("event.action", "transition-sante"), o.terme("sante.instance", victime),
                                    o.terme("sante.apres", "DOWN"), o.terme("log.level", "WARN"),
                                    {"range": {"@timestamp": {"gte": int(debut * 1000) - 2000}}})) > 0, 60)
    exiger("la règle Kibana « Instance devenue indisponible » a produit une alerte",
           lambda: o.compter(o.tous(o.terme("regle.keyword", "Instance devenue indisponible"),
                                    {"range": {"@timestamp": {"gte": int(debut * 1000)}}}),
                             "alertes-journaux") > 0, 150)
finally:
    o.http(panne, o.ADMIN, "DELETE")
# DEGRADE est aussi un retour en service (un produit en rupture de stock, voir le sujet A)
exiger("retour en service (UP ou DEGRADE) journalisé",
       lambda: o.compter(o.tous(o.terme("event.action", "transition-sante"), o.terme("sante.instance", victime),
                                {"terms": {"sante.apres": ["UP", "DEGRADE"]}},
                                {"range": {"@timestamp": {"gte": int(debut * 1000)}}})) > 0, 60)
print("Tout est conforme.")
