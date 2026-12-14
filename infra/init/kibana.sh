#!/usr/bin/env bash
# Configure Kibana une fois démarré : objets enregistrés, rôle de l'analyste, alertes. Rejouable.
set -euo pipefail

KB=http://kibana:5601

api() {
  local methode=$1 chemin=$2 corps=${3:-}
  local reponse code
  reponse=$(curl -s -w '\n%{http_code}' -u "elastic:${ELASTIC_PASSWORD}" -X "$methode" "$KB$chemin" \
    -H 'kbn-xsrf: init' -H 'Content-Type: application/json' ${corps:+-d "$corps"})
  code=${reponse##*$'\n'}
  if [[ $code != 2* ]]; then
    echo "ÉCHEC $methode $chemin ($code) : ${reponse%$'\n'*}" >&2
    exit 1
  fi
  echo "ok     $methode $chemin"
}

# Supprime un objet s'il existe (404 accepté), pour pouvoir le recréer à l'identique
supprimer() {
  curl -s -o /dev/null -u "elastic:${ELASTIC_PASSWORD}" -X DELETE "$KB$1" -H 'kbn-xsrf: init'
}

until curl -s "$KB/api/status" | grep -q '"level":"available"'; do
  echo "attente de Kibana..."
  sleep 3
done

# ------------------------------------------------------------------ objets enregistrés
reponse=$(curl -s -u "elastic:${ELASTIC_PASSWORD}" -X POST "$KB/api/saved_objects/_import?overwrite=true" \
  -H 'kbn-xsrf: init' -F file=@/kibana/objets.ndjson)
if ! grep -q '"success":true' <<<"$reponse"; then
  echo "ÉCHEC de l'import des objets : $reponse" >&2
  exit 1
fi
echo "ok     import de $(grep -o '"successCount":[0-9]*' <<<"$reponse" | cut -d: -f2) objets"
api POST /api/data_views/default '{"data_view_id": "journaux", "force": true}'

# ------------------------------------------------------------------ rôle Kibana de l'analyste
# Lecture seule de Discover et des tableaux de bord ; les index lisibles sont fixés par le rôle
# Elasticsearch journaux_lecture
api PUT /api/security/role/kibana_analyste_journaux '{
  "elasticsearch": { "cluster": [], "indices": [] },
  "kibana": [{
    "base": [],
    "feature": { "discover_v2": ["read"], "dashboard_v2": ["read"] },
    "spaces": ["default"]
  }]
}'

# ------------------------------------------------------------------ alertes
# Connecteur « index » : chaque alerte devient un document de alertes-journaux (licence gratuite)
supprimer /api/actions/connector/alertes-journaux
api POST /api/actions/connector/alertes-journaux '{
  "name": "Index alertes-journaux",
  "connector_type_id": ".index",
  "config": { "index": "alertes-journaux", "refresh": true, "executionTimeField": "@timestamp" }
}'

ACTION='[{
  "id": "alertes-journaux",
  "group": "query matched",
  "frequency": { "summary": false, "notify_when": "onActiveAlert" },
  "params": { "documents": [{
    "@timestamp": "{{context.date}}",
    "regle": "{{rule.name}}",
    "valeur": "{{context.value}}",
    "message": "{{context.message}}"
  }]}
}]'

# Règle 1 : plus de 5 erreurs en une minute, tous services confondus
supprimer /api/alerting/rule/trop-d-erreurs
api POST /api/alerting/rule/trop-d-erreurs "{
  \"name\": \"Plus de 5 erreurs en 1 minute\",
  \"rule_type_id\": \".es-query\",
  \"consumer\": \"stackAlerts\",
  \"schedule\": { \"interval\": \"30s\" },
  \"params\": {
    \"searchType\": \"esQuery\",
    \"index\": [\"logs-*\"],
    \"timeField\": \"@timestamp\",
    \"esQuery\": \"{\\\"query\\\":{\\\"term\\\":{\\\"log.level\\\":\\\"ERROR\\\"}}}\",
    \"size\": 5,
    \"threshold\": [5],
    \"thresholdComparator\": \">\",
    \"timeWindowSize\": 1,
    \"timeWindowUnit\": \"m\"
  },
  \"actions\": $ACTION
}"

# Règle 2 : une instance a quitté l'état UP (événement écrit par la supervision du sujet A)
supprimer /api/alerting/rule/instance-indisponible
api POST /api/alerting/rule/instance-indisponible "{
  \"name\": \"Instance devenue indisponible\",
  \"rule_type_id\": \".es-query\",
  \"consumer\": \"stackAlerts\",
  \"schedule\": { \"interval\": \"30s\" },
  \"params\": {
    \"searchType\": \"esQuery\",
    \"index\": [\"logs-*\"],
    \"timeField\": \"@timestamp\",
    \"esQuery\": \"{\\\"query\\\":{\\\"bool\\\":{\\\"filter\\\":[{\\\"term\\\":{\\\"event.action\\\":\\\"transition-sante\\\"}},{\\\"terms\\\":{\\\"sante.apres\\\":[\\\"DOWN\\\",\\\"INJOIGNABLE\\\",\\\"OUT_OF_SERVICE\\\"]}}]}}}\",
    \"size\": 5,
    \"threshold\": [0],
    \"thresholdComparator\": \">\",
    \"timeWindowSize\": 1,
    \"timeWindowUnit\": \"m\"
  },
  \"actions\": $ACTION
}"

echo "Kibana prêt : http://localhost:5601 (compte analyste ou elastic)"
