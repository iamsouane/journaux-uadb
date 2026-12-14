# Rapport de sécurité

Périmètre : chaîne des journaux (Filebeat, Logstash, Elasticsearch, Kibana) et journalisation des services Java,
exécutés sur un poste local avec Docker Compose. La sécurité propre au sujet A (Actuator, Eureka, injection de panne)
est inchangée : voir le [rapport de sécurité du sujet A](https://github.com/iamsouane/sante-uadb/blob/main/docs/securite.md).

## 1. Pourquoi des journaux sont une cible

Un système de journaux centralisé contient, par construction, une copie de ce qui se passe dans toute l'application :
adresses internes, noms d'utilisateurs, erreurs détaillées, parfois des données personnelles. Il est aussi la
première source d'une enquête après incident : un attaquant a intérêt à le lire, à l'effacer ou à y injecter de
fausses lignes.

## 2. Comptes et droits

| Compte | Utilisé par | Droits | Preuve |
|---|---|---|---|
| `elastic` | Tâches d'initialisation, scripts de mesure | Super-utilisateur | — |
| `kibana_system` | Kibana (fonctionnement interne) | Rôle intégré d'Elastic | — |
| `logstash_ecriture` | Logstash | `create_doc`, `auto_configure` sur `logs-boutique-*` et `logs-postgresql-*` ; rien d'autre | 403 en lecture (`verifier.py`) |
| `analyste` | Personnes qui consultent | Lecture de `logs-*`, des documents refusés et des alertes ; Discover et tableaux de bord en lecture seule | 200 en lecture, 403 en écriture et en suppression (`verifier.py`) |

Sans compte : 401 sur Elasticsearch (`verifier.py`). Tous les ports sont liés à `127.0.0.1`.

## 3. Menaces et réponses

| Menace | Réponse | OWASP 2021 |
|---|---|:---:|
| Lire tous les journaux en joignant Elasticsearch | Authentification obligatoire, ports locaux seulement, réseau `journaux` séparé des services | A01, A05 |
| Logstash compromis : lecture ou effacement de l'historique | Compte en ajout seul | A01 |
| Analyste qui modifie ou efface des preuves | Rôle en lecture seule | A01 |
| Données personnelles conservées et diffusées | Masquage des téléphones, e-mails et mots de passe dans Logstash ; ILM 7 jours | A02, A04 |
| Injection de fausses lignes (*log injection*, CWE-117) | Journal JSON : un retour à la ligne reste dans la valeur ; identifiant de corrélation validé (`[A-Za-z0-9-]{8,64}`) ou remplacé | A03, A09 |
| Fuite d'informations sur la machine | Étiquettes Docker (chemin local, nom d'utilisateur) retirées avant indexation | A05 |
| Secrets des connecteurs d'alerte | Chiffrés par Kibana avec `KIBANA_CLE`, aléatoire | A02 |
| Saturation du disque (déni de service) | Rotation des journaux Docker (3 × 10 Mo par conteneur), file Logstash bornée (512 Mo), ILM, seuils de disque d'Elasticsearch | A05 |
| Journaux absents pendant un incident | Aucune perte mesurée pour un arrêt de 60 s de Logstash ou d'Elasticsearch | A09 |
| Mots de passe dans Git | `.env` ignoré, généré aléatoirement ; Compose refuse de démarrer si une variable manque | A02, A05 |

## 4. Données personnelles

Le service de commande écrit volontairement le téléphone du client dans son journal, pour éprouver la défense.
Logstash remplace, dans `message` :

| Motif | Remplacé par |
|---|---|
| Téléphone sénégalais (`+221 77 123 45 67`, `771234567`…) | `[téléphone masqué]` |
| Adresse e-mail | `[e-mail masqué]` |
| `password=`, `secret:`, `token=`… suivi d'une valeur | `password=[masqué]` |

La ligne reçoit l'étiquette `donnees_masquees`, ce qui permet de retrouver et corriger le code fautif
(recherche enregistrée *Lignes dont une donnée personnelle a été masquée*). Le masquage est une défense en profondeur :
la bonne correction reste de ne pas écrire la donnée. Cadre : loi sénégalaise n° 2008-12 (CDP), RGPD.

Limites : seuls les formats connus sont reconnus ; un numéro étranger ou un nom de client ne le sont pas. Les champs
structurés (autres que `message` et `error.message`) ne sont pas examinés : ils sont choisis par le code et relus.

## 5. Limites assumées et mise en production

| Limite actuelle | En production |
|---|---|
| Pas de TLS entre les composants | Certificats (`elasticsearch-certutil`), TLS sur le port 5044, HTTPS pour Kibana |
| Filebeat en root avec la socket Docker en lecture (équivaut à un accès root à la machine) | Lecture des fichiers sans la socket, ou Elastic Agent géré, ou nœud dédié |
| Compte `elastic` dans `.env` | Désactivé après l'installation ; clés d'API par usage, avec expiration |
| Un seul nœud, sans sauvegarde | Trois nœuds, répliques, *snapshots* vers un stockage objet |
| Journaux non signés | Index en écriture seule côté application ; copie vers un stockage immuable si les journaux servent de preuve |

## 6. Images

Les images Elastic sont officielles et épinglées sur une version (`9.5.7`, variable `VERSION_ELASTIC`) : une mise à
jour est un choix explicite. Leurs correctifs relèvent d'Elastic ; nous ne les analysons pas dans la CI. Les images
des services Java, construites par nous, sont analysées par Trivy à chaque intégration et restent durcies comme au
sujet A (utilisateur non root, système de fichiers en lecture seule, `cap_drop: ALL`).
