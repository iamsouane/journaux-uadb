<section class="garde">
<p class="univ">Université Alioune DIOP de Bambey<br>SID, Développement Web Avancé, 2026-2027</p>
<h1>Centralisation des logs avec ELK</h1>
<p class="sous">Filebeat, Logstash, Elasticsearch, Kibana</p>
<p class="type">Rapport technique, sujet B, binôme 3</p>
<p class="noms">Serigne Ismaila SOUANE<br>Moussa NIANG</p>
<p class="prof">Enseignant : Maodo DIOP</p>
</section>

## Résumé

Dans une application en microservices, chaque instance écrit son propre journal. Pour comprendre une seule requête, il faut alors ouvrir plusieurs terminaux et recouper les heures à la main. Ce projet rassemble tous ces journaux en un seul endroit, où l'on peut les chercher, les compter et en tirer des alertes.

Nous avons repris la boutique en microservices du sujet A (passerelle, catalogue en deux instances, commandes, Eureka, supervision, PostgreSQL). Nous lui avons ajouté une chaîne ELK complète, démarrée par Docker Compose : Filebeat lit les journaux des conteneurs, Logstash les analyse, Elasticsearch les stocke et Kibana les présente. Puis nous avons mesuré la chaîne, et cherché à la mettre en défaut.

Les constats principaux :

1. **Aucune ligne perdue** quand Logstash, puis Elasticsearch, est arrêté 60 secondes sous trafic : 951 lignes sur 951, puis 944 sur 944.
2. **Le délai entre l'écriture d'une ligne et sa présence dans Kibana** est passé d'une médiane de 2,1 s à 0,36 s (99e centile : de 8,0 s à 3,3 s) en changeant deux réglages de Filebeat.
3. **Une erreur avec sa trace de pile donne 3 documents en JSON, 149 en texte.** Écrire le journal en JSON à la source règle le problème des lignes multiples.
4. **Au repos, 70 % des lignes sont des sondes `/health` réussies.** Les filtrer dans Logstash divise le volume par 3,4 sans rien perdre d'utile.
5. **La centralisation a révélé une erreur du sujet A restée invisible** : le serveur Eureka écrivait une erreur 401 toutes les quelques secondes.
6. **La chaîne de journaux consomme plus de mémoire que l'application elle-même** : 2,3 Go contre 1,3 Go.

## 1. Le sujet

### 1.1 Problème

Notre boutique compte sept conteneurs applicatifs. Sans centralisation, retrouver la trace d'une commande qui a échoué revient à exécuter `docker compose logs` sur trois services. Il faut ensuite deviner quelles lignes vont ensemble, alors que deux requêtes peuvent s'entremêler à la milliseconde près. Les journaux disparaissent aussi avec le conteneur, et rien ne prévient quand le nombre d'erreurs augmente.

Il faut donc :

| Besoin | Réponse retenue |
|---|---|
| Rassembler les journaux de toutes les instances | Filebeat lit le journal Docker de chaque conteneur |
| Leur donner une forme commune et exploitable | Format JSON ECS à la source, Logstash pour le reste |
| Retrouver toutes les lignes d'une même requête | Identifiant de corrélation transmis de service en service |
| Chercher vite, garder un temps limité | Elasticsearch, data streams, politique de cycle de vie |
| Voir, explorer, être prévenu | Kibana : tableau de bord, recherches, règles d'alerte |

### 1.2 Objectifs

- Collecter les journaux de tous les conteneurs sans modifier la façon dont les services écrivent (sortie standard).
- Structurer chaque ligne pour pouvoir filtrer par service, niveau, code HTTP, identifiant de requête.
- Protéger les données personnelles qui pourraient se glisser dans un journal.
- Ne perdre aucune ligne quand un maillon de la chaîne tombe.
- **Mesurer** : délai, pertes, volume, place occupée, mémoire.

### 1.3 Périmètre

Le sujet A (endpoint `/health`, Eureka, supervision) est réutilisé tel quel, avec une correction révélée par les journaux (section 8.4). Le tracing distribué (OpenTelemetry) et les métriques Prometheus relèvent d'autres binômes : notre identifiant de corrélation en est une version simple, sans durées par étape. Le backlog, avec 14 User Stories, est dans `docs/backlog.md`.

## 2. Notions

### 2.1 Journal, métrique, trace

| | Journal (*log*) | Métrique | Trace |
|---|---|---|---|
| Ce que c'est | Un événement daté, avec du texte et des champs | Un nombre mesuré à intervalle régulier | Le parcours d'une requête, étape par étape |
| Question typique | Que s'est-il passé à 10 h 42 sur cette instance ? | Combien d'erreurs par minute ? | Quelle étape a pris 800 ms ? |
| Volume | Élevé | Faible | Moyen |
| Outil du projet | ELK (ce sujet) | Prometheus (sujet A) | Hors périmètre |

Les trois se complètent. Un journal bien structuré permet aussi de compter, et donc de faire des métriques simples dans Kibana : c'est ce que fait notre tableau de bord.

### 2.2 Journalisation structurée et ECS

Une ligne de texte classique se lit bien à l'œil, mais une machine doit la découper :

```text
2026-12-14T12:41:50.123Z  WARN 1 --- [catalogue-service] [nio-8081-exec-3] s.u.s.c.ProduitController : Stock insuffisant pour le produit 4 (999 demandés)
```

La même ligne en JSON n'a plus besoin d'être découpée : chaque information a déjà son nom.

```json
{"@timestamp":"2026-12-14T12:41:50.123Z","log":{"level":"WARN","logger":"sn.uadb...ProduitController"},
 "service":{"name":"catalogue-service","node":{"name":"b209750efbcb"}},
 "message":"Stock insuffisant pour le produit 4 (999 demandés)",
 "event":{"action":"stock-insuffisant"},"produit":{"id":4},
 "correlation":{"id":"7cafef14-93c6-4b7b-b2c5-cc350a14499b"},"ecs":{"version":"8.11"}}
```

**ECS** (*Elastic Common Schema*) fixe les noms : `log.level`, `service.name`, `http.response.status_code`, `error.stack_trace`… Comme tous les services utilisent les mêmes noms, une seule requête Kibana interroge tout le système. Spring Boot 4 sait écrire ce format sans bibliothèque supplémentaire (`logging.structured.format.console=ecs`).

### 2.3 La pile ELK

| Composant | Rôle dans le projet |
|---|---|
| **Filebeat** | Agent léger. Lit les fichiers de journal de Docker, retient sa position, envoie à Logstash et attend un accusé de réception. |
| **Logstash** | Analyse et transforme : lit le JSON, découpe le texte (grok), normalise les niveaux, masque les données personnelles, filtre le bruit. |
| **Elasticsearch** | Stocke et indexe. Recherche en texte libre et agrégations (comptages, centiles) en quelques millisecondes. |
| **Kibana** | Interface : Discover pour chercher, tableaux de bord, règles d'alerte, gestion des droits. |

« ELK » désignait à l'origine Elasticsearch, Logstash et Kibana ; Elastic parle aujourd'hui d'*Elastic Stack*, Beats compris.

### 2.4 Data streams, cycle de vie, modèle d'index

Un journal ne fait que grandir : on ajoute, on ne modifie jamais. Elasticsearch propose pour cela le **data stream**, un nom unique (`logs-boutique-default`) derrière lequel se succèdent des index. Le plus récent reçoit les écritures et les anciens sont supprimés après un délai.

- **ILM** (*Index Lifecycle Management*) décide quand créer un nouvel index (ici chaque jour ou à 1 Go) et quand supprimer les anciens (ici après 7 jours).
- Le **modèle d'index** fixe les réglages et le type de chaque champ. Elasticsearch fournit déjà le modèle `logs-*-*`, conforme à ECS. Il prévoit deux points d'extension, que nous utilisons au lieu d'écrire un modèle complet (section 4.4).
- Le **failure store** (Elasticsearch 9) met de côté un document refusé, par exemple pour un champ de type incompatible, au lieu de le rejeter.
- Le mode **LogsDB** (activé par défaut pour `logs-*-*` en version 9) trie les documents et compresse davantage (section 6.6).

### 2.5 ELK ou OpenSearch ?

En 2021, Elastic a quitté la licence Apache 2.0 pour des licences plus restrictives (SSPL, Elastic License). AWS a alors créé **OpenSearch**, une copie d'Elasticsearch 7.10 et de Kibana (OpenSearch Dashboards) restée sous licence Apache 2.0. Elle est confiée depuis 2024 à la Linux Foundation. Elastic a ajouté la licence libre AGPL en 2024.

| Critère | Elastic Stack 9.5 | OpenSearch |
|---|---|---|
| Licence | AGPL, SSPL ou Elastic License ; fonctions avancées payantes | Apache 2.0, tout est gratuit |
| Sécurité (comptes, rôles) | Gratuite (licence *basic*) | Gratuite (extension *security*) |
| Alertes | Gratuites, connecteurs limités (index, journal du serveur) | Gratuites (extension *alerting*), plus de destinations |
| Schéma de journaux | ECS, compris de bout en bout | SS4O ; ECS utilisable |
| Collecte | Beats, Elastic Agent, Logstash | Data Prepper, Fluent Bit, Logstash (avec une extension de sortie) |
| Nouveautés récentes | LogsDB, failure store, ES\|QL | Évolution indépendante depuis 2021 |

**Notre choix : ELK.** Le sujet nomme Logstash et Kibana, Spring Boot écrit directement le format ECS, et Elasticsearch 9 apporte LogsDB et le failure store, que nous avons mesurés ou utilisés. OpenSearch serait le bon choix pour éviter toute question de licence ou pour obtenir gratuitement des fonctions payantes chez Elastic. Le passage resterait simple : Filebeat et nos filtres Logstash sont inchangés, seule la sortie de Logstash change. **Nous n'avons pas mesuré OpenSearch** : son image ne tenait pas sur le disque de notre machine en plus d'ELK (section 8.7).

## 3. Architecture

![Architecture de la chaîne des journaux](schema-architecture.svg)

*Figure 1. Les services écrivent sur leur sortie standard ; la chaîne des journaux vit sur un réseau séparé.*

### 3.1 Comment les journaux quittent les services

C'est la décision la plus importante. Trois façons de faire existaient :

| Option | Pour | Contre |
|---|---|---|
| L'application envoie elle-même (appender Logback vers Logstash) | Pas d'agent | Le service dépend de Logstash : file pleine ou réseau coupé, il ralentit ou perd des lignes. Une bibliothèque à ajouter partout. |
| Pilote de journal Docker `gelf` ou `fluentd` | Rien à lire sur disque | En UDP, rien n'est garanti ; `docker logs` devient moins fiable ; dépendance au démon Docker. |
| **Sortie standard + Filebeat** (retenu) | Le service ignore tout de la chaîne ; Filebeat reprend où il s'était arrêté | Filebeat doit lire les fichiers de Docker (droits élevés, section 7) |

Avec la troisième option, le service ne fait qu'écrire sur sa sortie standard, comme le recommande la méthode *twelve-factor*. Si toute la chaîne des journaux tombe, l'application continue sans le moindre ralentissement. Les lignes attendent dans le fichier de Docker et sont envoyées au retour de Logstash (section 6.3).

### 3.2 Décisions

| Décision | Raison |
|---|---|
| JSON ECS écrit par les services | Pas de découpage fragile ; trace de pile dans un seul champ (section 6.4) |
| Logstash entre Filebeat et Elasticsearch | Masquage, filtrage et analyse du texte PostgreSQL au même endroit, avec une file sur disque |
| Étiquette `journaux.collecter=true` | Ne collecter que ce que l'on a choisi ; la chaîne ne collecte pas ses propres journaux |
| Réseau Docker `journaux` séparé | Les services métier ne peuvent pas joindre Elasticsearch |
| Modèle `logs-*-*` d'Elasticsearch étendu, pas remplacé | Mapping ECS, LogsDB et failure store gratuits, mises à jour d'Elastic conservées |
| Tâches `elastic-init` et `kibana-init` | Démarrage depuis zéro en une commande, rejouable sans risque |
| Objets Kibana générés par un script Python | Relisibles en revue de code, contrairement à un export de Kibana |

### 3.3 Ce que devient une requête

Prenons `POST /api/commandes` :

1. La passerelle reçoit la requête, crée l'identifiant de corrélation `7cafef14-…` et l'ajoute aux en-têtes transmis.
2. Le service de commande reçoit l'en-tête, le reprend et le transmet à son tour au catalogue.
3. Chacun des trois services écrit ses lignes (accès HTTP, réservation, commande créée) avec ce même identifiant.
4. Docker ajoute ces lignes au fichier de chaque conteneur ; Filebeat les lit et les envoie à Logstash.
5. Logstash masque le téléphone du client, ajoute le nom du data stream et envoie à Elasticsearch.
6. Dans Kibana, la recherche `correlation.id : "7cafef14-…"` affiche les cinq lignes dans l'ordre (figure 3).

## 4. Réalisation

### 4.1 Côté services

**Format.** Une seule variable dans le Compose suffit : `LOGGING_STRUCTURED_FORMAT_CONSOLE=ecs`. La configuration commune (`actuator-commun`) complète ECS avec la version et l'environnement. Elle ajoute aussi le nom de l'instance, indispensable pour distinguer les deux catalogues, et elle limite les traces de pile :

```yaml
logging:
  structured:
    ecs:
      service:
        environment: ${APP_ENVIRONNEMENT:local}
        node-name: ${HOSTNAME:local}      # distingue les deux instances du catalogue
    json:
      stacktrace:
        include-common-frames: false      # supprime les cadres répétés
        max-length: 8192
```

**Corrélation.** Un filtre servlet, placé avant Spring Security, lit l'en-tête `X-Correlation-Id`. Il le garde seulement s'il est sûr (8 à 64 lettres, chiffres ou tirets) et en crée un sinon. Il le range ensuite dans le MDC, d'où Spring le recopie dans chaque ligne. La validation n'est pas un détail : un identifiant contenant un retour à la ligne permettrait de fabriquer une fausse ligne de journal (*log injection*). Un test le vérifie.

```java
String id = Correlation.accepterOuCreer(requete.getHeader("X-Correlation-Id"));
MDC.put("correlation.id", id);
reponse.setHeader("X-Correlation-Id", id);
suite.doFilter(new AvecCorrelation(requete, id), reponse);   // la passerelle le recopie en aval
```

Le service de commande transmet l'identifiant au catalogue grâce à un intercepteur de `RestClient`. Pour la passerelle, il fallait que l'en-tête figure dans la requête *entrante*, car c'est elle que la passerelle recopie. Le filtre enveloppe donc la requête (`HttpServletRequestWrapper`) pour y ajouter l'identifiant qu'il vient de créer.

**Journal d'accès.** Le même filtre écrit une ligne par requête HTTP, avec les champs ECS `http.request.method`, `url.path`, `http.response.status_code` et `event.duration` (en nanosecondes). Placé avant la sécurité, il journalise aussi les refus 401 et 403, ce qui est utile pour repérer une attaque.

**Événements métier.** L'API fluide de SLF4J 2 ajoute des champs à une ligne sans les mêler au texte :

```java
log.atWarn().setMessage("Stock insuffisant pour le produit {} ({} demandés)")
        .addArgument(id).addArgument(q.quantite())
        .addKeyValue("event.action", "stock-insuffisant")
        .addKeyValue("produit.id", id)
        .log();
```

Sept actions sont journalisées ainsi : commande créée, réservation, réservation refusée, stock insuffisant, réapprovisionnement, catalogue indisponible, transition de santé. Cette dernière est écrite par la supervision du sujet A, en WARN quand une instance cesse d'être disponible.

**Une erreur volontaire.** Le service de commande accepte un téléphone client facultatif et l'écrit dans le journal (« pour le client +221 77 … »). Nous avons laissé cette erreur, très courante en entreprise, pour éprouver le masquage de Logstash (section 4.3, étape 5).

### 4.2 Filebeat

Filebeat écoute les démarrages de conteneurs (fournisseur *autodiscover* Docker). Pour chaque conteneur qui porte l'étiquette `journaux.collecter=true`, il lit le fichier `/var/lib/docker/containers/<id>/<id>-json.log` et retire l'enveloppe ajoutée par Docker. Une nouvelle instance du catalogue est donc collectée sans redémarrer Filebeat.

```yaml
filebeat.autodiscover.providers:
  - type: docker
    templates:
      - condition.equals:
          docker.container.labels.journaux.collecter: "true"
        config:
          - type: filestream
            paths: ["/var/lib/docker/containers/${data.docker.container.id}/*-json.log"]
            parsers: [{ container: { format: docker } }]
            backoff.init: 100ms          # 2 s par défaut (section 6.2)
            backoff.max: 1s              # 10 s par défaut
```

Sa position de lecture est enregistrée dans un volume : après un redémarrage, il reprend exactement où il s'était arrêté. Il n'avance cette position qu'après l'accusé de réception de Logstash.

### 4.3 Logstash

Le pipeline tient en trois fichiers : entrée (`beats`, port 5044), filtres, sortie. Le fichier des filtres est testé seul (section 9.1). Les filtres s'enchaînent en six étapes :

| Étape | Ce qu'elle fait |
|---|---|
| 1. Origine | Retient le nom du service Compose ; retire les champs de Filebeat qui feraient doublon, et les étiquettes Docker qui contenaient le chemin local du projet |
| 2. Analyse | JSON → champs (services Java) ; grok pour PostgreSQL et pour les rares lignes texte de Java ; horodatage lu dans la ligne |
| 3. Normalisation | Niveaux en majuscules ; niveaux PostgreSQL ramenés à ceux de Java (`LOG`→`INFO`, `FATAL`→`ERROR`…) ; durée PostgreSQL en nanosecondes |
| 4. Bruit | Supprime les sondes `/actuator/health` *réussies* ; garde les échecs |
| 5. Données personnelles | Masque téléphones sénégalais, e-mails et mots de passe (`password=…`) |
| 6. Classement | Étiquette `erreur` ; nom du data stream : `logs-boutique-default` ou `logs-postgresql-default` |

Extrait de l'analyse d'une ligne PostgreSQL :

```ruby
grok {
  match => { "message" => "^%{TIMESTAMP_ISO8601:[@metadata][horodatage]} %{WORD:[@metadata][fuseau]} \[%{POSINT:[process][pid]:int}\] %{WORD:[log][level]}:\s+%{GREEDYDATA:message}$" }
  overwrite => ["message"]
}
```

Et le masquage d'un numéro de téléphone :

```ruby
gsub => [ "message", "(?<!\w)(?:\+221[ .-]?)?7[05678](?:[ .-]?\d){7}(?!\w)", "[téléphone masqué]" ]
```

Les deux assertions `(?<!\w)` et `(?!\w)` empêchent de masquer neuf chiffres pris au milieu d'un identifiant (un UUID en contient souvent) ; un test le vérifie. Masquer dans Logstash est une **défense en profondeur**. Le bon réflexe reste de ne pas écrire la donnée, mais Logstash rattrape l'oubli d'un développeur avant que la donnée soit stockée, copiée dans les sauvegardes et visible de tous les lecteurs. La loi sénégalaise n° 2008-12 sur les données personnelles, comme le RGPD, impose cette minimisation.

**File sur disque.** Avec `queue.type: persisted`, un événement accepté par Logstash est écrit sur disque avant d'être traité. Ni un redémarrage de Logstash ni une indisponibilité d'Elasticsearch ne le font perdre (section 6.3).

### 4.4 Elasticsearch

La tâche `elastic-init` prépare tout avant le démarrage de Logstash et de Kibana :

| Objet | Contenu |
|---|---|
| Compte `logstash_ecriture`, rôle `journaux_ecriture` | Ajouter des documents à `logs-boutique-*` et `logs-postgresql-*`, rien d'autre : ni lire, ni supprimer |
| Compte `analyste`, rôle `journaux_lecture` | Lire `logs-*` et les documents refusés ; Kibana en lecture seule |
| Compte `kibana_system` | Mot de passe fixé ; utilisé par Kibana pour son propre fonctionnement |
| Politique ILM `journaux` | Nouvel index chaque jour ou à 1 Go ; suppression après 7 jours (`CONSERVATION_JOURNAUX`) |
| Modèle de composant `logs@custom` | Politique ILM, 0 réplique (un seul nœud), types des champs métier (`commande.total` en `scaled_float`, `correlation.id` en `keyword`…) |
| Pipeline d'ingestion `logs@custom` | Ajoute `event.ingested`, l'heure d'indexation |

`logs@custom` est le nom réservé par Elasticsearch pour personnaliser le modèle `logs-*-*`. Nous l'avons vérifié sur le cluster : ce modèle est composé de `logs@mappings`, `logs@settings`, `logs@custom` et `ecs@mappings`, et son pipeline par défaut appelle `logs@custom` s'il existe. Nous gardons ainsi tout ce qu'Elastic fournit (mapping ECS, LogsDB, failure store, compression maximale) en ajoutant seulement ce qui nous est propre.

L'heure d'indexation `event.ingested`, comparée à `@timestamp` (heure d'écriture par le service), donne le délai de bout en bout de la chaîne. Il est calculé par un champ de la vue de données Kibana (`latence_ms`) et tracé sur le tableau de bord.

### 4.5 Kibana

`kibana-init` importe 19 objets générés par `infra/kibana/generer_objets.py` :

- deux vues de données : les journaux (`logs-*`) et les documents refusés (`logs-*::failures`) ;
- cinq recherches enregistrées : erreurs et avertissements, parcours d'une requête, transitions de santé, données masquées, documents refusés ;
- onze visualisations Lens et le tableau de bord *Journaux de la boutique* (figure 2).

Elle crée aussi le rôle Kibana de l'analyste (Discover et tableaux de bord en lecture), un connecteur qui écrit dans l'index `alertes-journaux`, et deux règles d'alerte évaluées toutes les 30 s :

| Règle | Condition |
|---|---|
| Plus de 5 erreurs en 1 minute | `log.level: ERROR`, plus de 5 documents sur la dernière minute |
| Instance devenue indisponible | `event.action: transition-sante` avec `sante.apres` à DOWN, INJOIGNABLE ou OUT_OF_SERVICE |

La seconde règle relie les deux sujets : une panne détectée par la supervision du sujet A devient une alerte dans Kibana. Lors de l'essai automatique, l'alerte est apparue 13 à 16 s après l'injection de la panne. La licence gratuite limite les destinations aux connecteurs *index* et *journal du serveur*. Un courriel ou un message Slack demanderait une licence payante, ou OpenSearch.

## 5. Démonstration

![Tableau de bord Kibana](captures/tableau-de-bord.png)

*Figure 2. Le tableau de bord, vu par le compte analyste après 150 s de trafic varié (`scripts/trafic.py`).*

En haut, les compteurs : lignes, erreurs, avertissements, réponses 5xx. Au milieu : les lignes par niveau et par service, les réponses HTTP par code, et la latence de la chaîne (médiane, 95e et 99e centiles). En bas : les exceptions, les événements métier, les lignes par conteneur, puis deux recherches enregistrées.

![Parcours d'une requête](captures/parcours.png)

*Figure 3. Une commande retrouvée par son identifiant : passerelle, commande, catalogue, chacun avec son instance.*

![Données masquées](captures/masquees.png)

*Figure 4. Les numéros de téléphone écrits par le service de commande n'atteignent jamais Elasticsearch.*

![Transitions de santé](captures/transitions.png)

*Figure 5. Les changements d'état détectés par la supervision du sujet A, devenus des journaux.*

Le déroulé complet de la démonstration, avec les commandes à taper, est dans `docs/demonstration.md`.

## 6. Mesures

### 6.1 Protocole

Toutes les mesures sont faites par `scripts/mesurer.py` sur la pile complète, sur un MacBook Air (puce Apple, 8 Go) avec Docker Desktop limité à 4,8 Go de mémoire. Les résultats bruts sont dans `docs/mesures/*.json`.

Le trafic est fait de requêtes `GET /api/produits` envoyées par quatre fils, à débit à peu près constant. Chaque requête porte un identifiant unique (`latence-…-000123`). Pour compter les pertes, on cherche dans Elasticsearch combien d'identifiants distincts figurent dans le journal d'accès de la passerelle, puis on compare au nombre de requêtes réussies. Le délai d'une ligne est `event.ingested − @timestamp`.

Chaque mesure n'a été faite qu'une fois, sur une seule machine : les chiffres donnent des ordres de grandeur, pas des valeurs à la milliseconde près.

### 6.2 Délai de la chaîne

Deux minutes à 20 requêtes par seconde, soit environ 4 900 lignes indexées par essai (36 par seconde) :

| Réglage de Filebeat | Requêtes | Retrouvées | Médiane | 90e c. | 95e c. | 99e c. | Max |
|---|---:|---:|---:|---:|---:|---:|---:|
| Initial : attente 2 s → 10 s, tampon 1 s | 2 412 | 2 412 | 2 091 ms | 3 540 | 4 428 | 8 036 | 9 184 |
| Attente 100 ms → 1 s, tampon 1 s | 2 419 | 2 419 | 947 ms | 2 048 | 2 606 | 3 346 | 3 831 |
| **Attente 100 ms → 1 s, tampon 200 ms** (retenu) | 2 394 | 2 394 | **362 ms** | 1 325 | 1 877 | 3 293 | 4 083 |

**Analyse.** Le premier essai nous a surpris : plus de 2 s en médiane pour une chaîne locale. En lisant la configuration de Filebeat, nous avons trouvé la cause. Quand Filebeat atteint la fin d'un fichier, il attend avant de relire : 2 s d'abord, puis jusqu'à 10 s si rien de nouveau n'arrive (`backoff.init`, `backoff.max`). Notre trafic est réparti sur sept fichiers, dont la plupart restent souvent inactifs : Filebeat dort donc la plupart du temps. Ramener ces attentes à 100 ms et 1 s divise la médiane par 2,2. Le second réglage est le délai maximal avant l'envoi d'un lot incomplet (`flush.timeout`, que nous avions fixé à 1 s). À 36 lignes par seconde, un lot de 512 lignes n'est jamais plein : chaque lot attendait donc ce délai. À 200 ms, la médiane tombe à 362 ms, presque six fois moins qu'au départ.

Le 99e centile reste vers 3,3 s. Nous l'attribuons aux pauses du ramasse-miettes de Java dans Logstash et Elasticsearch, très serrés en mémoire (heap de 256 Mo et 512 Mo), sans l'avoir prouvé. Les attentes plus courtes ont un prix : Filebeat relit plus souvent des fichiers inchangés, ce qui coûte un peu de processeur.

### 6.3 Pannes de la chaîne : perd-on des lignes ?

Trafic à 10 requêtes par seconde. Après 10 s, un maillon est arrêté 60 s, puis redémarré ; le trafic continue 20 s encore.

| Maillon arrêté 60 s | Requêtes réussies | Lignes retrouvées | Perdues | Retard résorbé après |
|---|---:|---:|---:|---:|
| Logstash | 951 | 951 | **0** | 19,8 s |
| Elasticsearch | 944 | 944 | **0** | 50,2 s |

L'application, elle, n'a rien remarqué : aucune requête n'a échoué. Les deux résultats ne s'expliquent pas de la même façon :

- **Logstash arrêté** : Filebeat ne reçoit plus d'accusé de réception, donc il n'avance pas sa position de lecture. Les lignes restent dans les fichiers de Docker. Au retour de Logstash, Filebeat renvoie tout depuis la dernière position confirmée.
- **Elasticsearch arrêté** : Logstash continue d'accepter les lignes, les écrit dans sa file sur disque et réessaie d'envoyer. Le rattrapage est plus long : Elasticsearch doit d'abord redémarrer et redevenir disponible, puis Logstash vider sa file.

**La limite.** Cette garantie dure tant que les fichiers de Docker existent. Nous les avons bornés à 3 fichiers de 10 Mo par conteneur (`max-size`, `max-file`). Une ligne de la passerelle occupe environ 700 octets dans le fichier de Docker (mesuré) : à 10 lignes par seconde, 30 Mo représentent environ 70 minutes. Si Logstash reste arrêté plus longtemps, Docker efface les plus anciennes lignes avant qu'elles soient lues. La file de Logstash (512 Mo) protège de la même façon contre une panne d'Elasticsearch.

### 6.4 Une erreur, combien de documents ?

On provoque une erreur réelle : les deux instances du catalogue sont mises DOWN, puis on passe une commande. Le service de commande journalise « Catalogue indisponible » avec sa trace de pile (71 lignes une fois les cadres répétés retirés).

| Format écrit par le service | Documents pour une requête | Dont niveau ERROR | La trace est… |
|---|---:|---:|---|
| JSON ECS (retenu) | **3** | 1 | dans le champ `error.stack_trace` d'un seul document |
| Texte | **149** | 1 | découpée en une ligne par document, sans niveau ni identifiant |

En texte, chaque ligne de la trace (`\tat org.springframework…`) devient un document à part, sans identifiant de corrélation ni niveau. On ne peut plus retrouver la trace à partir de l'erreur. Filebeat sait recoller ces lignes (option `multiline`), mais avec une règle fragile : « toute ligne commençant par une tabulation appartient à la précédente ». Le JSON supprime le problème à la source : une ligne de journal égale un événement, quelle que soit sa longueur.

### 6.5 Le poids du bruit

Mesure faite pendant 2 minutes, avec le filtre des sondes désactivé (`FILTRER_SANTE=false`) :

| Situation | Lignes par minute | Dont sondes `/health` réussies | Avec le filtre |
|---|---:|---:|---:|
| Pile au repos | 163 | 70 % | 48 |
| Trafic de 5 requêtes par seconde | 761 | 15 % | 646 |

Docker sonde chaque conteneur Java toutes les 5 s, et la supervision du sujet A en fait autant pour chaque instance. Au repos, ces sondes forment les sept dixièmes du journal. Elles ne disent rien que le sujet A ne mesure déjà : nous ne gardons que les échecs, qui sont précieux. Le filtre est placé dans Logstash plutôt que dans les services, pour pouvoir le désactiver au besoin sans reconstruire les images. Au repos, les 48 lignes restantes par minute sont surtout des connexions PostgreSQL (`log_connections=on`) et des messages d'Eureka.

### 6.6 Place occupée : LogsDB

Les 28 022 lignes du data stream ont été réindexées dans deux index au mapping identique (celui du data stream réel), l'un en mode standard, l'autre en LogsDB. Chacun a ensuite été fusionné en un seul segment.

| Mode | Octets par ligne | Total |
|---|---:|---:|
| Standard | 179 | 5,0 Mo |
| LogsDB | **110** | 3,1 Mo |

LogsDB occupe **38,5 % de place en moins**. Pourtant, son principal atout manque ici : nous avons constaté que le document original reste stocké tel quel (`index.mapping.source.mode: STORED`). Le mode qui le reconstruit au lieu de le stocker est réservé aux licences payantes d'Elastic. Le gain obtenu vient du tri des documents (par heure), qui place les valeurs semblables côte à côte et les rend plus faciles à compresser. 110 octets par ligne, c'est environ 1 Go pour 10 millions de lignes.

Notre premier essai donnait le résultat inverse, LogsDB 67 % plus gros. Les deux index de test n'avaient pas le même mapping, si bien que la comparaison ne mesurait pas ce qu'elle prétendait. Nous l'avons refaite en copiant le mapping réel.

### 6.7 Mémoire

Pendant l'essai de latence (`docker stats`) :

| Partie | Conteneurs | Mémoire |
|---|---|---:|
| Application | 6 services Java + PostgreSQL | 1 315 Mo |
| Chaîne des journaux | Elasticsearch 919, Kibana 722, Logstash 568, Filebeat 47 | **2 256 Mo** |

La chaîne des journaux coûte 1,7 fois l'application qu'elle observe. Sur une petite application, c'est le prix à payer, et une raison de partager un même cluster de journaux entre plusieurs applications. Filebeat, le seul composant présent sur chaque machine, ne pèse que 47 Mo. C'est pour cela qu'on le place au plus près des services et qu'on centralise Logstash.

## 7. Sécurité

### 7.1 Menaces et réponses

| Menace | Réponse |
|---|---|
| Lire tous les journaux en accédant à Elasticsearch | Authentification obligatoire ; 401 sans compte ; ports sur `127.0.0.1` seulement |
| Logstash compromis lit ou efface l'historique | Son compte n'a que `create_doc` : 403 en lecture (vérifié par `verifier.py`) |
| Un analyste modifie ou supprime des journaux | Rôle en lecture seule : 403 en écriture et sur `_delete_by_query` (vérifié) |
| Données personnelles dans les journaux | Masquage dans Logstash ; téléphone absent de tout Elasticsearch (vérifié) |
| Fausse ligne de journal injectée par un en-tête | Identifiant de corrélation validé ou remplacé (test `unIdentifiantDangereuxEstRemplace`) |
| Chemin local et étiquettes de la machine indexés | Champs `docker.*` retirés par Logstash (test du pipeline) |
| Services métier qui joindraient Elasticsearch | Réseau `journaux` séparé ; les services n'envoient rien eux-mêmes |
| Secrets du connecteur d'alerte en clair | Clé de chiffrement Kibana (`KIBANA_CLE`) générée aléatoirement |
| Disque saturé par les journaux | Rotation Docker, ILM 7 jours, seuils de disque d'Elasticsearch en valeur absolue |
| Mots de passe dans Git | `.env` ignoré, généré par `scripts/init-env.sh` ; démarrage refusé si une variable manque |

### 7.2 Limites assumées

- **Pas de TLS** entre Filebeat, Logstash, Elasticsearch et Kibana : tout reste sur un réseau Docker local. En production, il faut des certificats (Elastic fournit `elasticsearch-certutil`), le chiffrement du port 5044 et HTTPS pour Kibana.
- **Filebeat tourne en root** et monte la socket Docker en lecture : c'est le seul moyen de lire les fichiers de Docker et de connaître le nom des conteneurs. La socket Docker donne en pratique un accès root à la machine : Filebeat n'a pas de port ouvert et son image vient d'Elastic, mais c'est le composant à surveiller en priorité.
- Le mot de passe du compte `elastic` (super-utilisateur) sert aux tâches d'initialisation et aux scripts de mesure. En production, chaque usage aurait son propre compte ou sa propre clé d'API.
- Les journaux déjà indexés avant une correction (section 8.3) gardent les champs retirés depuis, jusqu'à leur suppression par ILM.

## 8. Difficultés rencontrées

### 8.1 Aucun conteneur collecté

Au premier démarrage, Filebeat ne collectait rien, sans le moindre message d'erreur. Nous avons relancé Filebeat en mode débogage (`-d autodiscover`) pour voir les événements reçus de Docker. L'étiquette `journaux.collecter` y apparaît sous forme imbriquée (`journaux: {collecter: "true"}`), alors que la documentation et nos souvenirs parlaient d'un point remplacé par un souligné. Ce remplacement ne s'applique qu'aux données envoyées à Logstash, pas aux conditions d'autodiscover. Il fallait donc écrire `docker.container.labels.journaux.collecter`.

### 8.2 Import des objets Kibana : erreur 500

Kibana refusait notre fichier d'objets (« Cannot read properties of undefined (reading 'currentIndexPatternId') »). Faute de numéro de version, il croyait nos visualisations Lens écrites pour une ancienne version. Il leur appliquait alors les conversions de l'ancien format, qui échouaient sur le format actuel. Indiquer `typeMigrationVersion` sur les objets Lens a suffi. L'indiquer sur tous les objets provoquait une autre erreur (« belongs to a more recent version »), car chaque type d'objet a sa propre numérotation.

### 8.3 Le chemin de notre machine dans chaque document

En inspectant un document, nous avons trouvé toutes les étiquettes Docker. Parmi elles figurait `com_docker_compose_project_working_dir`, avec le chemin complet du projet sur notre ordinateur, nom d'utilisateur compris. Notre filtre cherchait les étiquettes sous `container.labels`, alors que Filebeat 9 les place sous `docker.container.labels`. Logstash retire désormais tout le bloc `docker`, et un test du pipeline le vérifie.

### 8.4 Une erreur du sujet A révélée par les journaux

Dès les premiers journaux centralisés, le tableau de bord affichait 94 erreurs en quelques minutes, toutes venant d'Eureka : « Batch update failure with HTTP status code 401 ». Le serveur Eureka, faute d'adresse configurée, prenait l'adresse par défaut (`localhost:8761`) pour celle d'un autre serveur. Il tentait de s'y recopier, sans mot de passe. Cette erreur existait dans le sujet A, mais nous ne l'avions jamais vue : elle était noyée dans le défilement de `docker compose logs`. Deux lignes de configuration l'ont corrigée. C'est l'argument le plus concret en faveur de la centralisation que nous ayons rencontré.

### 8.5 Le test qui a trouvé un défaut

Le test des filtres (section 9.1) envoie une ligne JSON invalide et vérifie qu'elle est marquée `_json_invalide`. Il a échoué. L'option `skip_on_invalid_json`, que nous avions ajoutée par prudence, fait ignorer l'erreur *sans* marquer la ligne. Une ligne cassée serait passée inaperçue. L'option a été retirée.

### 8.6 Ce que seule une machine neuve montrait

La première exécution de l'intégration continue sur GitHub a échoué deux fois là où tout passait sur notre poste. D'abord, le test des filtres ne trouvait aucune configuration : sous Linux, le dossier temporaire créé par le script n'était lisible que par son propriétaire, et Logstash tourne sous un autre utilisateur dans son conteneur ; Docker Desktop masque ce problème de droits sur macOS. Ensuite, l'essai de bout en bout a trouvé des échecs d'analyse : sur une base neuve, PostgreSQL écrit au démarrage des lignes sans horodatage (« The files belonging to this database system… »), que notre filtre ne reconnaissait pas. Ces lignes sont désormais gardées telles quelles, comme les lignes libres des services Java, et un cas de test les couvre. Démarrer depuis zéro sur une machine vierge reste le seul vrai test du « démarrage en une commande ».

### 8.7 Disque plein

Les images d'Elasticsearch (1,7 Go), Kibana (2,6 Go), Logstash (1,5 Go) et Filebeat (0,6 Go) pèsent 6,4 Go ensemble. Pendant le développement, le disque de notre machine s'est retrouvé presque plein, et il a fallu supprimer d'anciennes images Docker d'un autre projet. C'est aussi pour cette raison que nous n'avons pas pu installer OpenSearch à côté pour le comparer en mesures. Retenir : prévoir au moins 10 Go libres pour ce projet.

### 8.8 Détails

- `${FORMAT_JOURNAL:-ecs}` dans le Compose remplaçait aussi une valeur *vide* par `ecs` : impossible de passer en texte pour la mesure 6.4. `${FORMAT_JOURNAL-ecs}` ne remplace que l'absence de valeur.
- Les essais répétés vidaient le stock des produits. Les commandes échouaient alors en 409, et l'instance du catalogue passait DEGRADE (règle du sujet A). Les scripts remettent désormais du stock avant de commencer.

## 9. Qualité

### 9.1 Tests

| Niveau | Outil | Ce qui est vérifié |
|---|---|---|
| Unitaires et intégration Java | JUnit 5, MockMvc (60 tests, dont 9 nouveaux) | Ligne ECS valide par requête ; identifiant repris, créé ou remplacé s'il est dangereux ; transmission au service appelé ; refus 401 journalisés ; avertissement métier avec ses champs |
| Filtres Logstash | `scripts/tester_pipeline.py` (21 vérifications) | Le vrai fichier de filtres, dans un conteneur Logstash jetable, sur 15 événements types : JSON, PostgreSQL (dont une ligne d'initialisation), texte Spring, téléphone, e-mail, mot de passe, UUID, sonde 200 et 503, JSON invalide |
| Bout en bout | `scripts/verifier.py` (26 vérifications) | Pile complète : corrélation à travers trois services, masquage, bruit, PostgreSQL, droits des trois comptes, objets Kibana, panne → journal → alerte → rétablissement |
| Mesures | `scripts/mesurer.py` | Section 6 |

Les vérifications de `verifier.py` attendent qu'une condition devienne vraie, avec une limite de temps, au lieu de dormir un temps fixe. L'essai est ainsi rapide sur une machine rapide, tout en restant fiable sur une machine lente.

### 9.2 Intégration continue

La CI GitHub Actions (`.github/workflows/ci.yml`) reprend celle du sujet A et l'adapte :

1. tests Java sous Ubuntu, Windows et macOS ;
2. test des filtres Logstash ;
3. pile complète démarrée sur le serveur de CI, puis `verifier.py` ; en cas d'échec, les journaux des conteneurs sont affichés ;
4. analyse Trivy des fichiers et des images des services (les images Elastic, officielles et épinglées, n'en font pas partie).

## 10. Organisation

### 10.1 Répartition du travail

| Membre | Parties prises en charge |
|---|---|
| Serigne Ismaila SOUANE | Chaîne ELK (Compose, Filebeat, Logstash, Elasticsearch), Kibana, mesures |
| Moussa NIANG | Journalisation côté services (ECS, corrélation, événements métier), sécurité, tests |

### 10.2 Usage de l'intelligence artificielle

L'énoncé autorise l'IA à condition de comprendre le sujet. Comme pour le sujet A, nous avons utilisé **Claude Code** (Anthropic) de façon importante. Il a servi à écrire le code, la configuration, les tests, les scripts et la première version de ce rapport, ainsi qu'à exécuter les mesures et à diagnostiquer les défauts de la section 8.

Les garde-fous : les chiffres viennent d'exécutions réelles, dont les fichiers bruts sont dans `docs/mesures`. Le comportement d'Elasticsearch décrit en 4.4 (composition du modèle `logs-*-*`, pipeline par défaut) a été lu sur notre cluster et non supposé. La cause du 99e centile (section 6.2) est une hypothèse, signalée comme telle.

## 11. Bilan

### 11.1 Ce que nous retenons

- Les journaux valent ce que vaut leur structure. Le JSON écrit à la source simplifie toute la chaîne, en aval comme en amont.
- Un identifiant de corrélation coûte quelques lignes de code et change complètement la façon d'enquêter.
- « Aucune perte » ne se décrète pas : c'est la somme d'accusés de réception, de positions de lecture et de files sur disque. Et cette garantie a une durée (section 6.3).
- Les valeurs par défaut visent l'économie de ressources, pas la rapidité : deux réglages ont divisé le délai par six.
- Le premier service rendu par la centralisation a été de nous montrer une erreur que nous avions sous les yeux depuis le sujet A.

### 11.2 Limites

- Un seul nœud Elasticsearch, sans réplique ni sauvegarde (*snapshot*) : une panne du disque perd l'historique.
- Une seule exécution par mesure, sur une seule machine.
- Pas de TLS (section 7.2).
- OpenSearch comparé sur le papier seulement.

### 11.3 Perspectives

1. Cluster de trois nœuds Elasticsearch, avec répliques et sauvegardes vers un stockage objet.
2. TLS partout, et clés d'API à la place des mots de passe.
3. Kafka entre Filebeat et Logstash pour absorber de longues pannes ou de gros pics.
4. OpenTelemetry pour compléter la corrélation par des durées étape par étape (sujet d'un autre binôme).
5. Mesures sur OpenSearch avec le même pipeline, sur une machine disposant de plus d'espace disque.

## Annexe A. Démarrer le projet

```bash
scripts/init-env.sh                       # mots de passe aléatoires dans .env
docker compose up -d --build --wait       # 5 à 10 minutes la première fois
python3 scripts/verifier.py               # essai de bout en bout
python3 scripts/trafic.py 120             # trafic varié pour remplir Kibana
```

| Adresse | Contenu | Compte |
|---|---|---|
| http://localhost:5601 | Kibana : tableau de bord *Journaux de la boutique* | `analyste` (lecture) ou `elastic` |
| http://localhost:9200 | Elasticsearch (API) | `elastic` |
| http://localhost:9600 | API de suivi de Logstash | aucun |
| http://localhost:8080/api/produits | API de la boutique | aucun |
| http://localhost:8090/swagger-ui.html | Supervision (sujet A) | aucun pour lire |

## Annexe B. Glossaire

| Terme | Sens |
|---|---|
| Accusé de réception (*ack*) | Confirmation qu'un lot a été reçu ; tant qu'elle manque, l'émetteur garde le lot |
| Corrélation (identifiant de) | Valeur commune à toutes les lignes produites par une même requête, dans tous les services |
| Data stream | Nom unique derrière lequel Elasticsearch fait se succéder des index, pour des données ajoutées seulement |
| ECS | Elastic Common Schema : noms et types communs des champs |
| Grok | Langage de motifs de Logstash pour découper du texte en champs |
| ILM | Gestion du cycle de vie des index : création, suppression |
| LogsDB | Mode d'index d'Elasticsearch optimisé pour les journaux |
| MDC | *Mapped Diagnostic Context* : valeurs attachées au fil d'exécution et recopiées dans chaque ligne |
| Vue de données | Dans Kibana, motif d'index et champs associés (`logs-*`) |

## Annexe C. Références

- Elastic, *Filebeat Reference*, autodiscover et filestream : https://www.elastic.co/docs/reference/beats/filebeat
- Elastic, *Logstash Reference*, persistent queues : https://www.elastic.co/docs/reference/logstash
- Elastic, *Data streams*, *ILM*, *LogsDB*, *failure store* : https://www.elastic.co/docs/manage-data
- Elastic Common Schema : https://www.elastic.co/docs/reference/ecs
- Spring Boot, *Structured logging* : https://docs.spring.io/spring-boot/reference/features/logging.html
- OpenSearch : https://opensearch.org/docs/latest/
- The Twelve-Factor App, *Logs* : https://12factor.net/logs
- Loi n° 2008-12 du 25 janvier 2008 sur la protection des données à caractère personnel (Sénégal)
- Sujet A du binôme : https://github.com/iamsouane/sante-uadb
