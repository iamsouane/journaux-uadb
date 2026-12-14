#!/usr/bin/env python3
"""Mesures de la chaîne des journaux, sur la pile démarrée. Résultats dans docs/mesures/<essai>.json.

    python3 scripts/mesurer.py latence             # délai écriture -> indexation sous charge
    python3 scripts/mesurer.py latence-filebeat-defaut  # idem, attentes par défaut de Filebeat
    python3 scripts/mesurer.py panne-logstash      # Logstash arrêté 60 s : perd-on des lignes ?
    python3 scripts/mesurer.py panne-elasticsearch # Elasticsearch arrêté 60 s
    python3 scripts/mesurer.py bruit               # poids des sondes /actuator/health
    python3 scripts/mesurer.py multiligne          # une trace d'erreur : JSON contre texte
    python3 scripts/mesurer.py stockage            # octets par ligne, logsdb contre standard
    python3 scripts/mesurer.py tout

Attention : certains essais arrêtent ou recréent des conteneurs de la pile.
"""
import json
import sys
import threading
import time
from datetime import datetime, timezone

import outils as o

MESURES = o.RACINE / "docs" / "mesures"


def enregistrer(nom, resultat):
    MESURES.mkdir(parents=True, exist_ok=True)
    resultat = {"essai": nom, "date": datetime.now(timezone.utc).isoformat(timespec="seconds"), **resultat}
    (MESURES / f"{nom}.json").write_text(json.dumps(resultat, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps(resultat, indent=2, ensure_ascii=False))


def maintenant_ms():
    return int(time.time() * 1000)


class Charge:
    """Requêtes GET /api/produits à débit à peu près constant, chacune avec son identifiant."""

    def __init__(self, par_seconde, prefixe, fils=4):
        self.intervalle = fils / par_seconde
        self.prefixe, self.actif, self.envoyees, self.reussies = prefixe, True, 0, 0
        self.verrou = threading.Lock()
        self.fils = [threading.Thread(target=self.boucle, daemon=True) for _ in range(fils)]
        for f in self.fils:
            f.start()

    def boucle(self):
        while self.actif:
            debut = time.monotonic()
            with self.verrou:
                self.envoyees += 1
                numero = self.envoyees
            code = o.http(f"{o.GW}/api/produits", entetes={"X-Correlation-Id": f"{self.prefixe}-{numero:06d}"})[0]
            if code == 200:
                with self.verrou:
                    self.reussies += 1
            time.sleep(max(0.0, self.intervalle - (time.monotonic() - debut)))

    def arreter(self):
        self.actif = False
        for f in self.fils:
            f.join()


def lignes_acces_passerelle(prefixe):
    """Nombre d'identifiants distincts « prefixe-* » vus dans les lignes d'accès de la passerelle."""
    r = o.chercher(requete=o.tous({"prefix": {"correlation.id": prefixe + "-"}}, o.terme("service.name", "api-gateway"),
                                  o.terme("event.type", "access")),
                   taille=0, trier=False, agregations={"n": {"cardinality": {"field": "correlation.id",
                                                                             "precision_threshold": 40000}}})
    return r["aggregations"]["n"]["value"]


LATENCE_MS = {"latence_ms": {"type": "long", "script": {"source":
    "emit(doc['event.ingested'].value.toInstant().toEpochMilli() - doc['@timestamp'].value.toInstant().toEpochMilli())"}}}


def latences(debut_ms, fin_ms, filtre=None):
    corps = {"size": 0, "runtime_mappings": LATENCE_MS,
             "query": o.tous({"range": {"@timestamp": {"gte": debut_ms, "lte": fin_ms}}},
                             {"exists": {"field": "event.ingested"}}, *([filtre] if filtre else [])),
             "aggs": {"p": {"percentiles": {"field": "latence_ms", "percents": [50, 90, 95, 99, 100]}},
                      "moy": {"avg": {"field": "latence_ms"}}}}
    code, r, _ = o.http(f"{o.ES}/logs-*/_search", o.ELASTIC, "POST", corps, delai=60)
    p = r["aggregations"]["p"]["values"]
    return {"documents": r["hits"]["total"]["value"], "moyenne": round(r["aggregations"]["moy"]["value"] or 0),
            **{f"p{float(k):g}": round(v) for k, v in p.items() if v is not None}}


# ------------------------------------------------------------------ essais
def essai_latence(nom="latence", env=None, debit=20, duree=120):
    """Charge constante ; on mesure le délai entre l'écriture d'une ligne et son indexation."""
    o.compose("up", "-d", "--force-recreate", "filebeat", env=env)
    time.sleep(20)
    prefixe = o.identifiant("latence")
    memoire_avant = o.memoire_conteneurs()
    stats_avant = o.logstash_evenements()
    debut = maintenant_ms()
    charge = Charge(debit, prefixe)
    time.sleep(duree / 2)
    memoire_pendant = o.memoire_conteneurs()
    time.sleep(duree / 2)
    charge.arreter()
    fin = maintenant_ms()
    time.sleep(15)
    o.rafraichir()
    stats_apres = o.logstash_evenements()
    enregistrer(nom, {
        "filebeat": env or "réglages du projet (attente 100 ms à 1 s, tampon 200 ms)",
        "debit_vise_req_s": debit, "duree_s": duree,
        "requetes_envoyees": charge.envoyees, "requetes_reussies": charge.reussies,
        "lignes_acces_retrouvees": lignes_acces_passerelle(prefixe),
        "evenements_logstash_par_s": round((stats_apres["sortis"] - stats_avant["sortis"]) / ((fin - debut) / 1000 + 15), 1),
        "latence_ms_toutes_lignes": latences(debut, fin),
        "latence_ms_passerelle": latences(debut, fin, o.terme("service.name", "api-gateway")),
        "memoire_mio_avant": memoire_avant, "memoire_mio_pendant": memoire_pendant,
    })


def essai_panne(service, nom, arret=60, debit=10):
    """Trafic continu ; « service » est arrêté pendant « arret » secondes puis redémarré."""
    prefixe = o.identifiant(nom)
    charge = Charge(debit, prefixe)
    time.sleep(10)
    t_arret = time.monotonic()
    o.compose("stop", service)
    time.sleep(arret)
    o.compose("start", service)
    t_redemarrage = time.monotonic()
    time.sleep(20)
    charge.arreter()
    attendues = charge.reussies

    def compte():
        o.rafraichir()
        return lignes_acces_passerelle(prefixe)

    rattrapage = o.attendre(lambda: compte() >= attendues, 300, pas=2)
    trouvees = compte()
    enregistrer(nom, {
        "service_arrete": service, "duree_arret_s": arret, "debit_req_s": debit,
        "requetes_reussies": attendues, "lignes_retrouvees": trouvees, "lignes_perdues": attendues - trouvees,
        "rattrapage_s_apres_fin_du_trafic": rattrapage,
        "redemarrage_service_s": round(t_redemarrage - t_arret - arret, 1),
        "file_logstash_en_fin_d_essai": (o.logstash_evenements() or {}).get("file"),
    })


def essai_bruit(duree=120):
    """Sans filtre, part des lignes dues aux sondes de santé réussies (pile au repos, puis en charge)."""
    o.compose("up", "-d", "--force-recreate", "--wait", "logstash", env={"FILTRER_SANTE": "false"})
    try:
        resultat = {}
        for etat, debit in (("repos", 0), ("charge_5_req_s", 5)):
            charge = Charge(debit, o.identifiant("bruit")) if debit else None
            debut = maintenant_ms()
            time.sleep(duree)
            fin = maintenant_ms()
            if charge:
                charge.arreter()
            time.sleep(10)
            o.rafraichir()
            fenetre = {"range": {"@timestamp": {"gte": debut, "lte": fin}}}
            total = o.compter(fenetre)
            sante = o.compter(o.tous(fenetre, o.terme("event.type", "access"),
                                     {"prefix": {"url.path": "/actuator/health"}},
                                     {"range": {"http.response.status_code": {"lt": 400}}}))
            resultat[etat] = {"lignes": total, "sondes_sante_reussies": sante,
                              "part_sondes_pct": round(100 * sante / total, 1) if total else None,
                              "lignes_par_minute_sans_filtre": round(total * 60000 / (fin - debut)),
                              "lignes_par_minute_avec_filtre": round((total - sante) * 60000 / (fin - debut))}
        enregistrer("bruit", resultat)
    finally:
        o.compose("up", "-d", "--force-recreate", "--wait", "logstash")


def essai_multiligne():
    """Une erreur avec trace : combien de documents, selon que le service écrit du JSON ou du texte ?"""
    resultat = {}
    code, etat, _ = o.http(f"{o.SUP}/api/supervision/services/catalogue-service", o.SUPERVISION)
    instances = [i["id"] for i in etat["instances"]]
    for format_journal in ("ecs", "texte"):
        # Format texte : variable vide, Spring Boot revient à son format console habituel
        env = {"FORMAT_JOURNAL": "" if format_journal == "texte" else "ecs"}
        o.compose("up", "-d", "--force-recreate", "--wait", "commande-service", env=env)
        o.attendre(lambda: o.http(f"{o.GW}/api/commandes")[0] == 200, 120)
        for i in instances:
            o.http(f"{o.SUP}/api/supervision/instances/{i}/panne", o.ADMIN, "PUT", {"statut": "DOWN"})
        try:
            # Plus aucune instance UP du catalogue : la commande échoue et la cause est journalisée
            o.attendre(lambda: o.commander()[0] == 503, 90, pas=2)
            time.sleep(5)
            debut = maintenant_ms()
            o.commander(correlation=o.identifiant("trace"))
            fin = maintenant_ms() + 1000
        finally:
            for i in instances:
                o.http(f"{o.SUP}/api/supervision/instances/{i}/panne", o.ADMIN, "DELETE")
        time.sleep(15)
        o.rafraichir()
        fenetre = o.tous({"range": {"@timestamp": {"gte": debut - 200, "lte": fin}}},
                         o.terme("service.name", "commande-service"))
        docs = o.documents(fenetre)
        trace = next((d for d in docs if d.get("error", {}).get("stack_trace")), None)
        resultat[format_journal] = {
            "documents_pour_une_requete": o.compter(fenetre),
            "documents_niveau_error": o.compter(o.tous(fenetre, o.terme("log.level", "ERROR"))),
            "lignes_de_la_trace": trace["error"]["stack_trace"].count("\n") + 1 if trace else None,
            "exemples": [d["message"][:120] for d in docs[:6]],
        }
    o.compose("up", "-d", "--force-recreate", "--wait", "commande-service")
    enregistrer("multiligne", resultat)


def essai_stockage():
    """Mêmes documents, même mapping que le data stream réel ; seul le mode d'index change.

    Les index créés portent l'heure dans leur nom et sont conservés (rien n'est supprimé).
    """
    code, ds, _ = o.http(f"{o.ES}/_data_stream/logs-boutique-default", o.ELASTIC)
    reel = ds["data_streams"][0]["indices"][-1]["index_name"]
    code, m, _ = o.http(f"{o.ES}/{reel}/_mapping", o.ELASTIC)
    mapping = m[reel]["mappings"]
    for cle in ("_data_stream_timestamp",):
        mapping.pop(cle, None)
    code, reglages, _ = o.http(f"{o.ES}/{reel}/_settings?flat_settings=true", o.ELASTIC)
    mode_source = reglages[reel]["settings"].get("index.mapping.source.mode", "?")
    code, licence, _ = o.http(f"{o.ES}/_license", o.ELASTIC)
    suffixe = time.strftime("%Y%m%d%H%M%S")
    resultat = {"licence": licence["license"]["type"], "source_du_data_stream_reel": mode_source}
    for mode in ("standard", "logsdb"):
        index = f"mesure-stockage-{mode}-{suffixe}"
        o.http(f"{o.ES}/{index}", o.ELASTIC, "PUT", {"settings": {"index.mode": mode, "number_of_replicas": 0,
                                                                  "codec": "best_compression"},
                                                     "mappings": mapping})
        o.http(f"{o.ES}/_reindex?refresh=true", o.ELASTIC, "POST",
               {"source": {"index": reel}, "dest": {"index": index, "op_type": "create"}}, delai=600)
        o.http(f"{o.ES}/{index}/_forcemerge?max_num_segments=1", o.ELASTIC, "POST", delai=600)
        code, stats, _ = o.http(f"{o.ES}/{index}/_stats/docs,store", o.ELASTIC)
        code, r, _ = o.http(f"{o.ES}/{index}/_settings?flat_settings=true&include_defaults=true", o.ELASTIC)
        tout = {**r[index].get("defaults", {}), **r[index]["settings"]}
        p = stats["_all"]["primaries"]
        resultat[mode] = {"index": index, "source": tout.get("index.mapping.source.mode", "?"),
                          "documents": p["docs"]["count"], "octets": p["store"]["size_in_bytes"],
                          "octets_par_ligne": round(p["store"]["size_in_bytes"] / max(1, p["docs"]["count"]))}
    resultat["ecart_logsdb_pct"] = round(100 * (resultat["logsdb"]["octets"] / resultat["standard"]["octets"] - 1), 1)
    enregistrer("stockage", resultat)


ESSAIS = {
    "latence": essai_latence,
    # Mêmes mesures avec les attentes par défaut de Filebeat
    "latence-filebeat-defaut": lambda: essai_latence("latence-filebeat-defaut",
                                                     {"FILEBEAT_ATTENTE_MIN": "2s", "FILEBEAT_ATTENTE_MAX": "10s",
                                                      "FILEBEAT_TAMPON": "1s"}),
    "panne-logstash": lambda: essai_panne("logstash", "panne-logstash"),
    "panne-elasticsearch": lambda: essai_panne("elasticsearch", "panne-elasticsearch"),
    "bruit": essai_bruit,
    "multiligne": essai_multiligne,
    "stockage": essai_stockage,
}

if __name__ == "__main__":
    choix = sys.argv[1:] or ["latence"]
    for nom in (ESSAIS if choix == ["tout"] else choix):
        print(f"--- {nom}", flush=True)
        ESSAIS[nom]()
    # Filebeat revient aux réglages du projet
    o.compose("up", "-d", "filebeat")
