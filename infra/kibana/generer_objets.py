#!/usr/bin/env python3
"""Génère infra/kibana/objets.ndjson : vue de données, recherches enregistrées, visualisations Lens
et tableau de bord, importés dans Kibana par infra/init/kibana.sh.

Écrire ces objets en Python plutôt qu'exporter un fichier depuis Kibana : le fichier reste lisible,
relu en revue de code, et une modification (ajouter un panneau) tient en une ligne.

    python3 infra/kibana/generer_objets.py
"""
import json
from pathlib import Path

VUE = "journaux"  # identifiant de la vue de données
objets = []


def reference_vue(nom):
    return {"type": "index-pattern", "id": VUE, "name": nom}


# ------------------------------------------------------------------ vue de données
# Champ calculé latence_ms : délai entre l'écriture de la ligne par le service (@timestamp) et son
# indexation (event.ingested, posé par le pipeline d'ingestion logs@custom)
LATENCE = """
if (doc.containsKey('event.ingested') && doc['event.ingested'].size() > 0) {
  emit(doc['event.ingested'].value.toInstant().toEpochMilli() - doc['@timestamp'].value.toInstant().toEpochMilli());
}""".strip()

objets.append({
    "type": "index-pattern", "id": VUE,
    "attributes": {
        "title": "logs-*", "name": "Journaux de la boutique", "timeFieldName": "@timestamp",
        "runtimeFieldMap": json.dumps({"latence_ms": {"type": "long", "script": {"source": LATENCE}}}),
        "fieldFormatMap": json.dumps({"event.duration": {"id": "duration", "params": {
            "inputFormat": "nanoseconds", "outputFormat": "asMilliseconds", "outputPrecision": 1}}}),
        "fieldAttrs": json.dumps({"latence_ms": {"customLabel": "Latence de la chaîne (ms)"},
                                  "correlation.id": {"customLabel": "Identifiant de corrélation"}}),
    },
    "references": [],
})


# ------------------------------------------------------------------ recherches enregistrées
def recherche(ident, titre, requete, colonnes, ordre="desc"):
    source = {"query": {"query": requete, "language": "kuery"}, "filter": [],
              "indexRefName": "kibanaSavedObjectMeta.searchSourceJSON.index"}
    objets.append({
        "type": "search", "id": ident,
        "attributes": {
            "title": titre, "description": "", "columns": colonnes, "sort": [["@timestamp", ordre]],
            "grid": {}, "hideChart": False, "isTextBasedQuery": False,
            "kibanaSavedObjectMeta": {"searchSourceJSON": json.dumps(source)},
        },
        "references": [reference_vue("kibanaSavedObjectMeta.searchSourceJSON.index")],
    })
    return ident


ERREURS = recherche("recherche-erreurs", "Erreurs et avertissements", "log.level : (ERROR or WARN)",
                    ["service.name", "log.level", "message", "correlation.id"])
recherche("recherche-parcours", "Parcours d'une requête (filtrer sur correlation.id)", "correlation.id : *",
          ["service.name", "service.node.name", "message", "correlation.id"], ordre="asc")
TRANSITIONS = recherche("recherche-transitions", "Transitions de santé (lien avec le sujet A)",
                        'event.action : "transition-sante"',
                        ["sante.instance", "sante.avant", "sante.apres", "message"])
recherche("recherche-masquees", "Lignes dont une donnée personnelle a été masquée", "tags : donnees_masquees",
          ["service.name", "message", "correlation.id"])
# Documents refusés à l'indexation, conservés par le failure store (sélecteur ::failures)
objets.append({
    "type": "index-pattern", "id": "echecs",
    "attributes": {"title": "logs-*::failures", "name": "Échecs d'indexation", "timeFieldName": "@timestamp"},
    "references": [],
})
source_echecs = {"query": {"query": "", "language": "kuery"}, "filter": [],
                 "indexRefName": "kibanaSavedObjectMeta.searchSourceJSON.index"}
objets.append({
    "type": "search", "id": "recherche-echecs",
    "attributes": {
        "title": "Documents refusés par Elasticsearch (failure store)", "description": "",
        "columns": ["error.type", "error.message", "document.index"], "sort": [["@timestamp", "desc"]],
        "grid": {}, "hideChart": False, "isTextBasedQuery": False,
        "kibanaSavedObjectMeta": {"searchSourceJSON": json.dumps(source_echecs)},
    },
    "references": [{"type": "index-pattern", "id": "echecs", "name": "kibanaSavedObjectMeta.searchSourceJSON.index"}],
})


# ------------------------------------------------------------------ visualisations Lens
def colonne_compte(libelle="Lignes"):
    return {"label": libelle, "customLabel": True, "dataType": "number", "operationType": "count",
            "sourceField": "___records___", "isBucketed": False, "scale": "ratio", "params": {"emptyAsNull": False}}


def colonne_temps():
    return {"label": "@timestamp", "dataType": "date", "operationType": "date_histogram",
            "sourceField": "@timestamp", "isBucketed": True, "scale": "interval",
            "params": {"interval": "auto", "includeEmptyRows": True, "dropPartials": False}}


def colonne_termes(champ, libelle, tri, taille=10, autres=True):
    return {"label": libelle, "customLabel": True, "dataType": "string", "operationType": "terms",
            "sourceField": champ, "isBucketed": True, "scale": "ordinal",
            "params": {"size": taille, "orderBy": {"type": "column", "columnId": tri}, "orderDirection": "desc",
                       "otherBucket": autres, "missingBucket": False, "parentFormat": {"id": "terms"}}}


def colonne_centile(champ, centile, libelle):
    return {"label": libelle, "customLabel": True, "dataType": "number", "operationType": "percentile",
            "sourceField": champ, "isBucketed": False, "scale": "ratio", "params": {"percentile": centile}}


def lens(ident, titre, type_vis, colonnes, ordre, visualisation, requete=""):
    objets.append({
        "type": "lens", "id": ident,
        "attributes": {
            "title": titre, "description": "", "visualizationType": type_vis,
            "state": {
                "datasourceStates": {"formBased": {"layers": {"c": {
                    "columns": colonnes, "columnOrder": ordre, "incompleteColumns": {}}}}},
                "visualization": visualisation,
                "query": {"query": requete, "language": "kuery"},
                "filters": [], "internalReferences": [], "adHocDataViews": {},
            },
        },
        "references": [reference_vue("indexpattern-datasource-layer-c")],
    })
    return ident


def metrique(ident, titre, requete="", couleur=None):
    vis = {"layerId": "c", "layerType": "data", "metricAccessor": "n"}
    if couleur:
        vis["color"] = couleur
    return lens(ident, titre, "lnsMetric", {"n": colonne_compte(titre)}, ["n"], vis, requete)


def barres_temps(ident, titre, champ, libelle, requete="", taille=6):
    colonnes = {"g": colonne_termes(champ, libelle, "n", taille), "t": colonne_temps(), "n": colonne_compte()}
    vis = {"legend": {"isVisible": True, "position": "right"}, "valueLabels": "hide",
           "preferredSeriesType": "bar_stacked",
           "layers": [{"layerId": "c", "layerType": "data", "seriesType": "bar_stacked",
                       "xAccessor": "t", "splitAccessor": "g", "accessors": ["n"]}]}
    return lens(ident, titre, "lnsXY", colonnes, ["g", "t", "n"], vis, requete)


def anneau(ident, titre, champ, libelle, requete=""):
    colonnes = {"g": colonne_termes(champ, libelle, "n", 8), "n": colonne_compte()}
    vis = {"shape": "donut", "layers": [{"layerId": "c", "layerType": "data", "primaryGroups": ["g"],
                                         "metrics": ["n"], "numberDisplay": "percent",
                                         "categoryDisplay": "default", "legendDisplay": "default"}]}
    return lens(ident, titre, "lnsPie", colonnes, ["g", "n"], vis, requete)


def tableau(ident, titre, champ, libelle, requete="", taille=10):
    colonnes = {"g": colonne_termes(champ, libelle, "n", taille, autres=False), "n": colonne_compte("Nombre")}
    vis = {"layerId": "c", "layerType": "data", "columns": [{"columnId": "g"}, {"columnId": "n"}]}
    return lens(ident, titre, "lnsDatatable", colonnes, ["g", "n"], vis, requete)


def latence(ident):
    colonnes = {"t": colonne_temps(), "p50": colonne_centile("latence_ms", 50, "Médiane"),
                "p95": colonne_centile("latence_ms", 95, "95e centile"),
                "p99": colonne_centile("latence_ms", 99, "99e centile")}
    vis = {"legend": {"isVisible": True, "position": "right"}, "valueLabels": "hide",
           "preferredSeriesType": "line",
           "yLeftExtent": {"mode": "dataBounds"},
           "layers": [{"layerId": "c", "layerType": "data", "seriesType": "line",
                       "xAccessor": "t", "accessors": ["p50", "p95", "p99"]}]}
    return lens(ident, "Latence de la chaîne (ms) : écriture -> indexation", "lnsXY", colonnes,
                ["t", "p50", "p95", "p99"], vis, "event.ingested : *")


panneaux = [
    # (identifiant, type, x, y, largeur, hauteur) sur une grille de 48 colonnes
    (metrique("m-total", "Lignes"), "lens", 0, 0, 12, 7),
    (metrique("m-erreurs", "Erreurs", "log.level : ERROR", "#BD271E"), "lens", 12, 0, 12, 7),
    (metrique("m-avert", "Avertissements", "log.level : WARN", "#D6BF57"), "lens", 24, 0, 12, 7),
    (metrique("m-5xx", "Réponses 5xx", "http.response.status_code >= 500", "#BD271E"), "lens", 36, 0, 12, 7),
    (barres_temps("b-niveaux", "Lignes par niveau", "log.level", "Niveau"), "lens", 0, 7, 32, 13),
    (anneau("a-services", "Répartition par service", "service.name", "Service"), "lens", 32, 7, 16, 13),
    (barres_temps("b-statuts", "Réponses HTTP par code", "http.response.status_code", "Code",
                  'event.type : "access"'), "lens", 0, 20, 24, 13),
    (latence("l-latence"), "lens", 24, 20, 24, 13),
    (tableau("t-erreurs", "Exceptions les plus fréquentes", "error.type",
             "Type d'erreur", "log.level : ERROR"), "lens", 0, 33, 16, 13),
    (tableau("t-actions", "Événements métier", "event.action", "Action", "event.action : *"), "lens", 16, 33, 16, 13),
    (tableau("t-instances", "Lignes par conteneur", "container.name", "Conteneur"), "lens", 32, 33, 16, 13),
    (ERREURS, "search", 0, 46, 28, 16),
    (TRANSITIONS, "search", 28, 46, 20, 16),
]

panels, references = [], []
for i, (ident, type_obj, x, y, w, h) in enumerate(panneaux, 1):
    p = f"p{i}"
    # Les compteurs affichent déjà leur nom : le titre du panneau ferait doublon
    config = {"hidePanelTitles": True} if ident.startswith("m-") else {}
    panels.append({"type": type_obj, "panelIndex": p, "gridData": {"x": x, "y": y, "w": w, "h": h, "i": p},
                   "embeddableConfig": config, "panelRefName": f"panel_{p}"})
    references.append({"name": f"{p}:panel_{p}", "type": type_obj, "id": ident})

objets.append({
    "type": "dashboard", "id": "tableau-journaux",
    "attributes": {
        "title": "Journaux de la boutique",
        "description": "Vue d'ensemble des journaux centralisés : volume, erreurs, HTTP, latence de la chaîne",
        "panelsJSON": json.dumps(panels),
        "optionsJSON": json.dumps({"useMargins": True, "syncColors": False, "syncCursor": True,
                                   "syncTooltips": False, "hidePanelTitles": False}),
        "timeRestore": True, "timeFrom": "now-30m", "timeTo": "now",
        "refreshInterval": {"pause": False, "value": 10000},
        "kibanaSavedObjectMeta": {"searchSourceJSON": json.dumps(
            {"query": {"query": "", "language": "kuery"}, "filter": []})},
    },
    "references": references,
})

# Sans version, Kibana croit ces objets très anciens et leur applique toutes les migrations depuis la
# 7.x (dont celles de l'ancien format Lens « indexpattern »), qui échouent sur le format actuel
for o in objets:
    if o["type"] == "lens":
        o["coreMigrationVersion"] = "8.8.0"
        o["typeMigrationVersion"] = "8.9.0"

sortie = Path(__file__).with_name("objets.ndjson")
sortie.write_text("".join(json.dumps(o, ensure_ascii=False) + "\n" for o in objets), encoding="utf-8")
print(f"{sortie.name} : {len(objets)} objets")
