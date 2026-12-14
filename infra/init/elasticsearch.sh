#!/usr/bin/env bash
# Prépare Elasticsearch avant le démarrage de Logstash et de Kibana. Rejouable : chaque appel
# crée ou remplace l'objet concerné.
set -euo pipefail

ES=http://elasticsearch:9200

# Appel authentifié en tant que « elastic » ; échoue (et arrête le script) si le code HTTP n'est pas 2xx
api() {
  local methode=$1 chemin=$2 corps=${3:-}
  local reponse code
  reponse=$(curl -s -w '\n%{http_code}' -u "elastic:${ELASTIC_PASSWORD}" -X "$methode" "$ES$chemin" \
    -H 'Content-Type: application/json' ${corps:+-d "$corps"})
  code=${reponse##*$'\n'}
  if [[ $code != 2* ]]; then
    echo "ÉCHEC $methode $chemin ($code) : ${reponse%$'\n'*}" >&2
    exit 1
  fi
  echo "ok     $methode $chemin"
}

until curl -s -u "elastic:${ELASTIC_PASSWORD}" "$ES/_cluster/health" | grep -qE '"status":"(green|yellow)"'; do
  echo "attente d'Elasticsearch..."
  sleep 2
done

# ------------------------------------------------------------------ comptes et rôles
# Kibana se connecte avec ce compte intégré, dont il faut fixer le mot de passe
api POST /_security/user/kibana_system/_password "{\"password\":\"${KIBANA_SYSTEM_PASSWORD}\"}"

# Logstash : peut ajouter des documents aux journaux, rien d'autre (ni lire, ni supprimer)
api PUT /_security/role/journaux_ecriture '{
  "cluster": ["monitor"],
  "indices": [{
    "names": ["logs-boutique-*", "logs-postgresql-*"],
    "privileges": ["create_doc", "auto_configure"]
  }]
}'
api PUT /_security/user/logstash_ecriture "{
  \"password\": \"${LOGSTASH_PASSWORD}\",
  \"roles\": [\"journaux_ecriture\"],
  \"full_name\": \"Logstash (écriture des journaux)\"
}"

# Analyste : lit les journaux dans Kibana, sans pouvoir les modifier ni administrer quoi que ce soit.
# Le rôle Kibana (Discover, tableaux de bord) est ajouté par infra/init/kibana.sh.
api PUT /_security/role/journaux_lecture '{
  "indices": [{
    "names": ["logs-*", "alertes-journaux"],
    "privileges": ["read", "view_index_metadata", "read_failure_store"]
  }]
}'
api PUT /_security/user/analyste "{
  \"password\": \"${ANALYSTE_PASSWORD}\",
  \"roles\": [\"journaux_lecture\", \"kibana_analyste_journaux\"],
  \"full_name\": \"Analyste (lecture seule)\"
}"

# ------------------------------------------------------------------ cycle de vie
# Un nouvel index chaque jour (ou à 1 Go), supprimé après la durée de conservation
api PUT /_ilm/policy/journaux "{
  \"policy\": {
    \"phases\": {
      \"hot\": {
        \"actions\": {
          \"rollover\": { \"max_age\": \"1d\", \"max_primary_shard_size\": \"1gb\" }
        }
      },
      \"delete\": {
        \"min_age\": \"${CONSERVATION}\",
        \"actions\": { \"delete\": {} }
      }
    }
  }
}"

# ------------------------------------------------------------------ modèle d'index
# Elasticsearch fournit déjà le modèle logs-*-* (mapping ECS, mode logsdb). Il prévoit deux points
# d'extension, utilisés ici plutôt qu'un modèle complet écrit à la main :
#   - le modèle de composant logs@custom (réglages et champs propres au projet) ;
#   - le pipeline d'ingestion logs@custom (appelé pour chaque document).
api PUT /_component_template/logs@custom '{
  "template": {
    "settings": {
      "index.lifecycle.name": "journaux",
      "index.number_of_replicas": 0
    },
    "mappings": {
      "properties": {
        "correlation": { "properties": { "id": { "type": "keyword" } } },
        "event": {
          "properties": {
            "duration": { "type": "long" },
            "ingested": { "type": "date" },
            "action": { "type": "keyword" }
          }
        },
        "commande": {
          "properties": {
            "id": { "type": "long" },
            "total": { "type": "scaled_float", "scaling_factor": 100 }
          }
        },
        "produit": {
          "properties": {
            "id": { "type": "long" },
            "stock": { "type": "integer" }
          }
        },
        "sante": {
          "properties": {
            "service": { "type": "keyword" },
            "instance": { "type": "keyword" },
            "avant": { "type": "keyword" },
            "apres": { "type": "keyword" }
          }
        }
      }
    }
  },
  "_meta": { "description": "Journaux de la boutique : conservation, champs métier" }
}'

# Heure d'indexation : comparée à @timestamp (heure d'écriture par le service), elle donne le délai
# de bout en bout de la chaîne, visible dans Kibana
api PUT /_ingest/pipeline/logs@custom '{
  "description": "Ajoute event.ingested",
  "processors": [
    { "set": { "field": "event.ingested", "value": "{{{_ingest.timestamp}}}" } }
  ]
}'

echo "Elasticsearch prêt."
