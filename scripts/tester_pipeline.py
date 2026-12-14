#!/usr/bin/env python3
"""Teste les filtres Logstash (infra/logstash/pipeline/02-filtres.conf) sans la pile.

Des événements tels que Filebeat les envoie sont passés au vrai fichier de filtres, dans un conteneur
Logstash jetable ; on vérifie ce qui ressort. Docker seul est nécessaire. Utilisé par la CI.

    python3 scripts/tester_pipeline.py
"""
import json
import subprocess
import sys
import tempfile
from pathlib import Path

RACINE = Path(__file__).resolve().parent.parent
IMAGE = "docker.elastic.co/logstash/logstash:9.5.7"


def java(essai, **champs):
    """Ligne JSON ECS écrite par un service Java, enveloppée comme par Filebeat."""
    ligne = {"@timestamp": "2026-12-14T10:00:00.123Z", "log": {"level": "INFO", "logger": "x"},
             "service": {"name": "catalogue-service", "node": {"name": "abc"}}, "ecs": {"version": "8.11"}}
    for cle, valeur in champs.items():
        cible = ligne
        *parents, dernier = cle.split("__")
        for p in parents:
            cible = cible.setdefault(p, {})
        cible[dernier] = valeur
    return brut(essai, json.dumps(ligne), "catalogue-service")


def brut(essai, message, service):
    return {"essai": essai, "message": message, "stream": "stdout",
            "docker": {"container": {"labels": {"com_docker_compose_service": service,
                                                "com_docker_compose_project_working_dir": "/Users/x/projet"}}},
            "log": {"offset": 12, "file": {"path": "/var/lib/docker/containers/x/x-json.log"}},
            "host": {"name": "filebeat"}, "agent": {"type": "filebeat"}, "tags": ["beats_input_codec_plain_applied"]}


ENTREES = [
    java("sante-ok", message="GET /actuator/health 200 3 ms", event__type="access",
         url__path="/actuator/health", http__response__status_code=200),
    java("sante-503", message="GET /actuator/health 503 3 ms", event__type="access",
         url__path="/actuator/health", http__response__status_code=503, log__level="WARN"),
    java("telephone", message="Commande 12 créée : 1 x produit 3 pour le client +221 77 123 45 67",
         event__action="commande-creee", commande__id=12),
    java("telephone-court", message="Rappeler le 771234567 demain"),
    java("email", message="Facture envoyée à awa.diop@exemple.sn"),
    java("secret", message="Connexion refusée password=Sup3rSecret"),
    java("uuid", message="Requête 3f2a7712-3456-4890-a7b6-771234567890 traitée"),
    java("erreur", message="Catalogue indisponible", log__level="ERROR",
         error__type="java.lang.IllegalStateException",
         error__stack_trace="java.lang.IllegalStateException: x\n\tat a.B.c(B.java:1)\n\tat d.E.f(E.java:2)"),
    brut("postgres-log", "2026-12-14 10:00:01.250 UTC [57] LOG:  connection authorized: user=catalogue "
                         "database=catalogue", "postgres"),
    brut("postgres-lent", "2026-12-14 10:00:02.000 UTC [58] LOG:  duration: 512.300 ms  statement: select 1",
         "postgres"),
    brut("postgres-fatal", "2026-12-14 10:00:03.000 UTC [59] FATAL:  password authentication failed for user "
                           "\"catalogue\"", "postgres"),
    brut("postgres-initdb", "The files belonging to this database system will be owned by user \"postgres\".",
         "postgres"),
    brut("texte-spring", "2026-12-14T10:00:04.000Z  WARN 1 --- [commande-service] [nio-8082-exec-1] "
                         "s.u.s.commande.CommandeController       : Réservation refusée", "commande-service"),
    brut("texte-libre", "Picked up JAVA_TOOL_OPTIONS: -XX:MaxRAMPercentage=60", "api-gateway"),
    brut("json-casse", "{message: guillemets oubliés}", "api-gateway"),
]

with tempfile.TemporaryDirectory() as dossier:
    d = Path(dossier)
    (d / "01-entree.conf").write_text("input { stdin { codec => json_lines } }\n")
    (d / "02-filtres.conf").write_text((RACINE / "infra/logstash/pipeline/02-filtres.conf").read_text(encoding="utf-8"),
                                       encoding="utf-8")
    (d / "03-sortie.conf").write_text("output { stdout { codec => json_lines } }\n")
    # Sous Linux, le dossier temporaire n'est lisible que par son propriétaire : Logstash, qui tourne
    # sous un autre utilisateur dans le conteneur, n'y trouverait aucune configuration
    d.chmod(0o755)
    for f in d.iterdir():
        f.chmod(0o644)
    entree = "".join(json.dumps(e, ensure_ascii=False) + "\n" for e in ENTREES)
    r = subprocess.run(["docker", "run", "--rm", "-i", "-v", f"{d}:/test:ro", "-e", "FILTRER_SANTE=true",
                        "-e", "LS_JAVA_OPTS=-Xms256m -Xmx256m", IMAGE,
                        "-f", "/test/*.conf", "--pipeline.workers", "1", "--log.level", "error",
                        "--path.data", "/tmp/donnees"],
                       input=entree, capture_output=True, text=True, encoding="utf-8", timeout=300)

sorties = {}
for ligne in r.stdout.splitlines():
    if ligne.startswith("{"):
        evenement = json.loads(ligne)
        sorties[evenement.get("essai")] = evenement
if not sorties:
    sys.exit(f"ÉCHEC  Logstash n'a rien produit :\n{r.stdout[-2000:]}\n{r.stderr[-2000:]}")

echecs = 0


def verifier(nom, condition):
    global echecs
    try:
        ok = bool(condition())
    except (KeyError, TypeError, AttributeError):
        ok = False
    print(f"{'ok    ' if ok else 'ÉCHEC '} {nom}")
    echecs += not ok


s = sorties
verifier("sonde /health réussie : supprimée", lambda: "sante-ok" not in s)
verifier("sonde /health en échec (503) : gardée", lambda: s["sante-503"]["http"]["response"]["status_code"] == 503)
verifier("JSON : champs ECS du service conservés",
         lambda: s["telephone"]["service"]["node"]["name"] == "abc" and s["telephone"]["commande"]["id"] == 12)
verifier("JSON : @timestamp du service conservé", lambda: s["telephone"]["@timestamp"].startswith("2026-12-14T10:00:00.123"))
verifier("téléphone +221 masqué", lambda: s["telephone"]["message"].endswith("pour le client [téléphone masqué]")
         and "donnees_masquees" in s["telephone"]["tags"])
verifier("téléphone sans indicatif masqué", lambda: s["telephone-court"]["message"] == "Rappeler le [téléphone masqué] demain")
verifier("e-mail masqué", lambda: s["email"]["message"] == "Facture envoyée à [e-mail masqué]")
verifier("mot de passe masqué", lambda: s["secret"]["message"] == "Connexion refusée password=[masqué]")
verifier("un UUID n'est pas pris pour un téléphone",
         lambda: "771234567890" in s["uuid"]["message"] and "donnees_masquees" not in s["uuid"].get("tags", []))
verifier("erreur : étiquette « erreur » et trace en un seul champ",
         lambda: "erreur" in s["erreur"]["tags"] and s["erreur"]["error"]["stack_trace"].count("\n") == 2)
verifier("champs de Filebeat et chemin local retirés",
         lambda: all(k not in s["telephone"] for k in ("docker", "agent", "host"))
         and "file" not in s["telephone"]["log"] and "beats_input_codec_plain_applied" not in s["telephone"].get("tags", []))
verifier("data stream logs-boutique-default",
         lambda: s["telephone"]["data_stream"] == {"type": "logs", "dataset": "boutique", "namespace": "default"})
verifier("PostgreSQL : niveau, pid, service, data stream",
         lambda: s["postgres-log"]["log"]["level"] == "INFO" and s["postgres-log"]["process"]["pid"] == 57
         and s["postgres-log"]["service"]["name"] == "postgres"
         and s["postgres-log"]["data_stream"]["dataset"] == "postgresql")
verifier("PostgreSQL : horodatage lu dans la ligne", lambda: s["postgres-log"]["@timestamp"].startswith("2026-12-14T10:00:01.250"))
verifier("PostgreSQL : message sans préfixe", lambda: s["postgres-log"]["message"].startswith("connection authorized"))
verifier("PostgreSQL : durée de requête en nanosecondes", lambda: s["postgres-lent"]["event"]["duration"] == 512_300_000)
verifier("PostgreSQL : FATAL devient ERROR", lambda: s["postgres-fatal"]["log"]["level"] == "ERROR"
         and "erreur" in s["postgres-fatal"]["tags"])
verifier("PostgreSQL : ligne d'initialisation gardée, sans échec d'analyse",
         lambda: "texte_libre" in s["postgres-initdb"]["tags"] and s["postgres-initdb"]["log"]["level"] == "INFO"
         and s["postgres-initdb"]["data_stream"]["dataset"] == "postgresql")
verifier("Spring texte : niveau, logger, message découpés",
         lambda: s["texte-spring"]["log"]["level"] == "WARN" and s["texte-spring"]["message"] == "Réservation refusée"
         and s["texte-spring"]["log"]["logger"] == "s.u.s.commande.CommandeController")
verifier("ligne libre : gardée telle quelle, niveau INFO",
         lambda: "texte_libre" in s["texte-libre"]["tags"] and s["texte-libre"]["log"]["level"] == "INFO"
         and s["texte-libre"]["service"]["name"] == "api-gateway")
verifier("JSON invalide : gardé et signalé", lambda: "_json_invalide" in s["json-casse"]["tags"])

if echecs:
    sys.exit(f"{echecs} vérification(s) en échec")
print(f"Tous les filtres sont conformes ({len(ENTREES)} événements en entrée, {len(sorties)} en sortie).")
