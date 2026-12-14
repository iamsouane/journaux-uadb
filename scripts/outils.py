"""Fonctions communes aux scripts : HTTP, recherche dans Elasticsearch, Docker Compose.

Python 3.9+, bibliothèque standard uniquement (macOS, Linux, Windows).
"""
import base64
import json
import os
import subprocess
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

RACINE = Path(__file__).resolve().parent.parent
ENV = dict(l.split("=", 1) for l in (RACINE / ".env").read_text().splitlines() if "=" in l and not l.startswith("#"))

ES = "http://localhost:9200"
KIBANA = "http://localhost:5601"
GW = "http://localhost:8080"
SUP = "http://localhost:8090"
LOGSTASH = "http://localhost:9600"

ELASTIC = ("elastic", ENV["ELASTIC_PASSWORD"])
ANALYSTE = ("analyste", ENV["ANALYSTE_PASSWORD"])
LOGSTASH_COMPTE = ("logstash_ecriture", ENV["LOGSTASH_PASSWORD"])
ADMIN = ("admin", ENV["ADMIN_PASSWORD"])
SUPERVISION = ("supervision", ENV["SUPERVISION_PASSWORD"])


def http(url, compte=None, methode="GET", corps=None, delai=10, entetes=None):
    """Renvoie (code, corps décodé en JSON si possible, en-têtes). Code 0 si injoignable."""
    h = {"Accept": "application/json", **(entetes or {})}
    if compte:
        h["Authorization"] = "Basic " + base64.b64encode(":".join(compte).encode()).decode()
    donnees = None
    if corps is not None:
        donnees = json.dumps(corps).encode()
        h["Content-Type"] = "application/json"
    requete = urllib.request.Request(url, data=donnees, headers=h, method=methode)
    try:
        with urllib.request.urlopen(requete, timeout=delai) as r:
            return r.status, _json(r.read()), r.headers
    except urllib.error.HTTPError as e:
        return e.code, _json(e.read()), e.headers
    except OSError:
        return 0, None, {}


def _json(brut):
    try:
        return json.loads(brut)
    except ValueError:
        return brut.decode(errors="replace")


def identifiant(prefixe="essai"):
    """Identifiant de corrélation unique, accepté par les services (lettres, chiffres, tirets)."""
    return f"{prefixe}-{uuid.uuid4().hex[:16]}"


def commander(produit=1, quantite=1, correlation=None, telephone=None):
    corps = {"produitId": produit, "quantite": quantite}
    if telephone:
        corps["telephoneClient"] = telephone
    entetes = {"X-Correlation-Id": correlation} if correlation else {}
    return http(f"{GW}/api/commandes", methode="POST", corps=corps, entetes=entetes)


def reapprovisionner(produit, quantite=100):
    """Remet du stock (compte admin) : les essais répétés finissent par vider le catalogue."""
    return http(f"{GW}/api/produits/{produit}/reapprovisionnements", ADMIN, "POST", {"quantite": quantite})[0] == 200


def chercher(requete_kql=None, requete=None, taille=100, index="logs-*", agregations=None, trier=True):
    """Recherche dans Elasticsearch (compte elastic). requete : DSL ; requete_kql : simple chaîne."""
    if requete is None:
        requete = {"query_string": {"query": requete_kql}} if requete_kql else {"match_all": {}}
    corps = {"size": taille, "query": requete, "track_total_hits": True}
    if trier:
        corps["sort"] = [{"@timestamp": "asc"}]
    if agregations:
        corps["aggs"] = agregations
    code, r, _ = http(f"{ES}/{index}/_search", ELASTIC, "POST", corps, delai=30)
    if code != 200:
        raise RuntimeError(f"recherche refusée ({code}) : {r}")
    return r


def documents(requete):
    return [h["_source"] for h in chercher(requete=requete)["hits"]["hits"]]


def compter(requete, index="logs-*"):
    code, r, _ = http(f"{ES}/{index}/_count", ELASTIC, "POST", {"query": requete}, delai=30)
    return r["count"] if code == 200 else 0


def terme(champ, valeur):
    return {"term": {champ: valeur}}


def correlation(ident):
    return terme("correlation.id", ident)


def tous(*conditions):
    return {"bool": {"filter": list(conditions)}}


def rafraichir():
    http(f"{ES}/logs-*/_refresh", ELASTIC, "POST")


def attendre(condition, limite, pas=0.5):
    """Délai (s) au bout duquel condition() devient vraie, ou None après « limite » secondes."""
    debut = time.monotonic()
    while time.monotonic() - debut < limite:
        try:
            if condition():
                return round(time.monotonic() - debut, 1)
        except (RuntimeError, KeyError, TypeError):
            pass
        time.sleep(pas)
    return None


def compose(*args, env=None, sortie=False):
    r = subprocess.run(["docker", "compose", *args], cwd=RACINE, check=True, env={**os.environ, **(env or {})},
                       capture_output=True, text=True)
    return r.stdout if sortie else None


def logstash_evenements():
    """Compteurs du pipeline principal de Logstash (entrées, sorties, file d'attente)."""
    code, r, _ = http(f"{LOGSTASH}/_node/stats/pipelines/journaux")
    if code != 200:
        return None
    p = r["pipelines"]["journaux"]
    return {"entres": p["events"]["in"], "sortis": p["events"]["out"], "filtres": p["events"]["filtered"],
            "file": p.get("queue", {}).get("events_count", 0)}


def memoire_conteneurs():
    """Mémoire utilisée par conteneur (Mio), via docker stats."""
    brut = subprocess.run(["docker", "stats", "--no-stream", "--format", "{{.Name}};{{.MemUsage}}"],
                          capture_output=True, text=True, check=True).stdout
    unites = {"B": 1 / 2**20, "KiB": 1 / 1024, "MiB": 1, "GiB": 1024}
    resultat = {}
    for ligne in brut.splitlines():
        nom, usage = ligne.split(";")
        valeur = usage.split("/")[0].strip()
        for u, f in sorted(unites.items(), key=lambda x: -len(x[0])):
            if valeur.endswith(u):
                resultat[nom.replace("journaux-uadb-", "")] = round(float(valeur[: -len(u)]) * f)
                break
    return resultat
