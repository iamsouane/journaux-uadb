# Backlog et User Stories

Sujet B du binôme 3 : **Centralisation des logs avec ELK (Logstash, Elasticsearch, Kibana)**.
Priorité MoSCoW : M (Must), S (Should), C (Could). Effort en points.

| ID | User story | Prio. | Pts | Critères d'acceptation | Vérifié par |
|----|-----------|:-----:|:---:|------------------------|-------------|
| US01 | En tant qu'exploitant, je veux les journaux de tous les conteneurs au même endroit, pour ne plus ouvrir un terminal par service. | M | 5 | Les 7 conteneurs applicatifs apparaissent dans `logs-*` ; une nouvelle instance est collectée sans redémarrer Filebeat | `verifier.py` |
| US02 | En tant que développeur, je veux des journaux structurés, pour filtrer par service, niveau ou code HTTP sans expression régulière. | M | 3 | Chaque ligne Java est un JSON ECS valide avec `service.name`, `log.level`, `@timestamp` | `JournauxCatalogueTests` |
| US03 | En tant que développeur, je veux retrouver toutes les lignes d'une requête, quel que soit le service qui les écrit. | M | 5 | Même `correlation.id` dans passerelle, commande et catalogue ; renvoyé au client | `verifier.py`, `CorrelationTests` |
| US04 | En tant qu'exploitant, je veux une ligne par requête HTTP (méthode, chemin, statut, durée), refus de sécurité compris. | M | 2 | 401 sur `/actuator/metrics` présent dans l'index | `JournauxCatalogueTests`, `verifier.py` |
| US05 | En tant qu'exploitant, je veux les journaux de PostgreSQL découpés comme les autres. | S | 3 | Niveau, pid, horodatage et durée de requête extraits | `tester_pipeline.py` |
| US06 | En tant que responsable des données, je veux qu'aucun téléphone ni e-mail de client n'atteigne Elasticsearch. | M | 3 | Valeur masquée, étiquette `donnees_masquees`, aucune occurrence dans l'index | `tester_pipeline.py`, `verifier.py` |
| US07 | En tant qu'exploitant, je ne veux pas payer le stockage des sondes de santé réussies. | S | 2 | Sondes 200 supprimées, sondes en échec conservées | `tester_pipeline.py`, `mesurer.py bruit` |
| US08 | En tant qu'exploitant, je ne veux perdre aucune ligne si Logstash ou Elasticsearch s'arrête. | M | 5 | 0 perte pour un arrêt de 60 s sous trafic | `mesurer.py panne-logstash`, `panne-elasticsearch` |
| US09 | En tant qu'exploitant, je veux une conservation limitée et automatique. | M | 2 | Politique ILM : rotation quotidienne, suppression à 7 jours | `infra/init/elasticsearch.sh` |
| US10 | En tant qu'analyste, je veux un tableau de bord prêt à l'emploi. | M | 5 | Tableau importé au démarrage ; volume, erreurs, HTTP, latence, événements métier | `verifier.py`, capture |
| US11 | En tant qu'exploitant, je veux être prévenu d'une rafale d'erreurs ou d'une instance indisponible. | S | 3 | Alerte écrite dans `alertes-journaux` après une panne injectée | `verifier.py` |
| US12 | En tant que responsable sécurité, je veux des comptes au moindre privilège. | M | 3 | Logstash : écriture seule ; analyste : lecture seule ; 401 sans compte | `verifier.py` |
| US13 | En tant qu'exploitant, je veux connaître le délai entre l'écriture d'une ligne et sa présence dans Kibana. | S | 3 | Champ `event.ingested` ; centiles mesurés et affichés | `mesurer.py latence`, tableau de bord |
| US14 | En tant qu'architecte, je veux savoir ce que coûte la chaîne (mémoire, disque) et la comparer à OpenSearch. | C | 3 | Mémoire par conteneur, octets par ligne, comparaison documentée | `mesurer.py`, rapport section 6 et 2.5 |

## Sprints

| Sprint | Contenu | Résultat |
|--------|---------|----------|
| 1 | US02, US03, US04 côté services ; Compose ELK ; US01 | Journaux visibles dans Elasticsearch |
| 2 | US05, US06, US07 (Logstash) ; US09, US12 (Elasticsearch) | Pipeline testé, comptes séparés |
| 3 | US10, US11 (Kibana) ; US08, US13, US14 (mesures) | Tableau de bord, alertes, rapport |

## Hors périmètre

Tracing distribué avec durées par étape (OpenTelemetry), TLS, cluster Elasticsearch multi-nœuds, mesures OpenSearch.
