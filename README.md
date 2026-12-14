# Centralisation des logs avec ELK

**Logstash, Elasticsearch, Kibana (et Filebeat)**
Développement Web Avancé, SID Bambey 2026-2027, binôme 3 : Serigne Ismaila SOUANE et Moussa NIANG. Sujet B.

La boutique en microservices du [sujet A](https://github.com/iamsouane/sante-uadb) (passerelle, catalogue ×2,
commandes, Eureka, supervision, PostgreSQL) écrit ses journaux en JSON. Filebeat les collecte, Logstash les analyse
et masque les données personnelles, Elasticsearch les stocke 7 jours, et Kibana les présente : tableau de bord,
recherche par identifiant de requête, alertes.

## Démarrage depuis zéro

Prérequis : **Docker Desktop** avec 5 Go de mémoire et **10 Go d'espace disque libre** (les images Elastic pèsent
6,4 Go), Git, Python 3.9+. Ni Java ni Node ne sont nécessaires. Le premier démarrage prend 5 à 10 minutes.

```bash
cd journaux-uadb
scripts/init-env.sh                     # crée .env avec des mots de passe aléatoires
docker compose up -d --build --wait     # application + chaîne ELK, configurées automatiquement
python3 scripts/verifier.py             # essai de bout en bout : « Tout est conforme. »
```

**Sous Windows** (PowerShell), remplacer la première commande par `python scripts\init_env.py`.

Pour remplir le tableau de bord : `python3 scripts/trafic.py 120` (2 minutes de trafic varié).

| Adresse | Contenu | Compte |
|---------|---------|--------|
| http://localhost:5601 | **Kibana** : *Analytics → Tableaux de bord → Journaux de la boutique* | `analyste` (lecture seule) ou `elastic` |
| http://localhost:9200 | Elasticsearch | `elastic` |
| http://localhost:9600/_node/stats/pipelines | Suivi de Logstash (débit, file) | aucun |
| http://localhost:8080/api/produits | API de la boutique via la passerelle | aucun |
| http://localhost:8090/swagger-ui.html | Supervision (sujet A) | aucun pour lire |
| http://localhost:8761 | Console Eureka | `eureka` |

Les mots de passe sont dans `.env`. Tous les ports n'écoutent que sur `127.0.0.1`.

```bash
docker compose down              # arrêter (ajouter -v pour effacer les journaux et la base)
```

## Architecture

```mermaid
flowchart LR
  C[Client] --> GW[api-gateway]
  GW --> CAT[catalogue ×2] & CMD[commande]
  CMD --> CAT
  CAT & CMD --> PG[(PostgreSQL)]
  subgraph services [Application : sortie standard]
    GW
    CAT
    CMD
    PG
    EU[eureka-server]
    SUP[supervision]
  end
  services -. journal Docker json-file .-> FB[Filebeat]
  FB -->|beats :5044| LS[Logstash<br/>file sur disque]
  LS -->|compte écriture seule| ES[(Elasticsearch<br/>logs-*-default, ILM 7 j)]
  ES --> KB[Kibana :5601]
  KB -->|règles d'alerte| AL[(alertes-journaux)]
```

| Élément | Rôle |
|---------|------|
| `actuator-commun` | Identifiant de corrélation (`X-Correlation-Id`), journal d'accès HTTP, configuration ECS commune |
| Services Java | Journal JSON ECS sur la sortie standard ; événements métier avec champs (`event.action`, `produit.id`…) |
| `infra/filebeat` | Collecte des conteneurs étiquetés `journaux.collecter=true` |
| `infra/logstash` | Pipeline : JSON, grok PostgreSQL, normalisation, filtre des sondes `/health`, masquage, routage |
| `infra/init/elasticsearch.sh` | Comptes et rôles, politique ILM, extension du modèle `logs-*-*` (`logs@custom`) |
| `infra/init/kibana.sh`, `infra/kibana` | Vue de données, recherches, tableau de bord (générés par `generer_objets.py`), règles d'alerte |
| `scripts` | Essai de bout en bout, test du pipeline, trafic, mesures |
| `docs` | Rapport, backlog, sécurité, démonstration, mesures, captures |

## Ce qui est vérifié

| Propriété | Résultat mesuré |
|-----------|-----------------|
| Une requête se retrouve dans les trois services qu'elle traverse | `correlation.id` commun (figure 3 du rapport) |
| Logstash ou Elasticsearch arrêté 60 s sous trafic | 0 ligne perdue sur 951 et 944 |
| Délai écriture → recherche possible | médiane 362 ms, 99e centile 3,3 s (2,1 s et 8,0 s avant réglage de Filebeat) |
| Une erreur et sa trace de pile | 3 documents en JSON, 149 en texte |
| Sondes `/health` au repos | 70 % du volume, filtrées dans Logstash |
| Téléphone d'un client écrit dans un journal | masqué avant Elasticsearch, absent de l'index |
| Comptes | Logstash ne peut pas lire, l'analyste ne peut pas écrire ni supprimer |

## Tests et mesures

```bash
./mvnw verify                                  # tests Java (Java 21)
python3 scripts/tester_pipeline.py             # filtres Logstash sur 15 événements types (Docker seul)
python3 scripts/verifier.py                    # bout en bout, pile démarrée
python3 scripts/mesurer.py latence             # aussi : latence-filebeat-defaut, panne-logstash,
                                               #   panne-elasticsearch, bruit, multiligne, stockage
```

Les mesures arrêtent ou recréent des conteneurs ; résultats dans `docs/mesures/`.

## Réglages utiles (`.env` ou variables d'environnement)

| Variable | Défaut | Effet |
|----------|--------|-------|
| `CONSERVATION_JOURNAUX` | `7d` | Durée de conservation (politique ILM) |
| `FILTRER_SANTE` | `true` | `false` : garder les sondes `/health` réussies |
| `FORMAT_JOURNAL` | `ecs` | vide : journal texte, pour comparer |
| `FILEBEAT_ATTENTE_MIN` / `MAX` | `100ms` / `1s` | Attente de Filebeat en fin de fichier (Filebeat : 2s / 10s) |
| `PANNE_ACTIVE` | `true` | Injection de panne (démonstration) |

## Documentation

- [Rapport technique (PDF)](docs/rapport.pdf), source [docs/rapport.md](docs/rapport.md)
- [Déroulé de la démonstration](docs/demonstration.md)
- [Backlog et User Stories](docs/backlog.md)
- [Rapport de sécurité](docs/securite.md)
- Contrats OpenAPI : [commande](docs/openapi/commande.json), [catalogue](docs/openapi/catalogue.json), [supervision](docs/openapi/supervision.json)
- [Mesures brutes](docs/mesures), [captures Kibana](docs/captures)

## Dépannage

| Symptôme | Cause et remède |
|----------|-----------------|
| `lancer scripts/init-env.sh` au démarrage | `.env` absent |
| Elasticsearch redémarre en boucle, `exit 137` | Mémoire insuffisante : donner 5 Go ou plus à Docker Desktop |
| Tableau de bord vide | Pas encore de trafic (`scripts/trafic.py`) ou mauvaise période (en haut à droite) |
| `no space left on device` | Libérer de la place : il faut 10 Go pour les images |
| Erreur 409 sur les commandes | Stock épuisé par des essais répétés ; `verifier.py` et `trafic.py` réapprovisionnent |
| `password authentication failed` | `.env` régénéré alors que les volumes existent : `docker compose down -v` |
