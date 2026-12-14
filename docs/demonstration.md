# Déroulé de la démonstration (15 à 20 minutes)

Préparation, la veille : `docker compose up -d --build --wait` une première fois (téléchargement des images),
puis `python3 scripts/verifier.py`. Le jour même, démarrer la pile 10 minutes avant et lancer
`python3 scripts/trafic.py 300` en fond. Se connecter à Kibana avec le compte `analyste`.

## 1. Le problème (2 min)

```bash
docker compose ps                         # 7 conteneurs applicatifs, 2 instances du catalogue
docker compose logs --tail 5 catalogue-service commande-service api-gateway
```

Montrer qu'il faut recouper trois sorties à la main, et que les deux catalogues sont mêlés.

## 2. Une requête, trois services (4 min)

```bash
curl -i -X POST localhost:8080/api/commandes -H 'Content-Type: application/json' \
  -H 'X-Correlation-Id: demo-soutenance-0001' \
  -d '{"produitId":3,"quantite":1,"telephoneClient":"+221 77 555 12 34"}'
```

1. Montrer l'en-tête `X-Correlation-Id` dans la réponse.
2. Kibana → Discover → recherche *Parcours d'une requête* → `correlation.id : "demo-soutenance-0001"`.
3. Cinq lignes : passerelle, commande, catalogue, chacune avec son instance (`service.node.name`).
4. Ouvrir la ligne *Commande créée* : champs `commande.id`, `commande.total`, et `[téléphone masqué]`.

## 3. Le tableau de bord (3 min)

*Tableaux de bord → Journaux de la boutique* : volume, erreurs, codes HTTP, latence de la chaîne,
événements métier. Cliquer sur une barre 409 pour filtrer, montrer le lien avec *Stock insuffisant*.

## 4. Une panne devient une alerte (4 min)

```bash
python3 scripts/etat.py   # (sujet A) instances UP
```

Dans Swagger de la supervision (http://localhost:8090/swagger-ui.html, compte `admin`), injecter une panne `DOWN`
sur une instance du catalogue. Puis, dans Kibana :

1. Recherche *Transitions de santé* : ligne WARN `UP -> DOWN`.
2. *Gestion de la Suite → Règles* : la règle *Instance devenue indisponible* passe active en moins de 30 s.
3. Discover sur `alertes-journaux` : le document d'alerte.

Rétablir la panne : transition `DOWN -> UP` journalisée.

## 5. On coupe la chaîne : rien n'est perdu (4 min)

```bash
docker compose stop logstash
for i in $(seq 1 50); do curl -s -o /dev/null -H "X-Correlation-Id: coupure-$i-abcdef" localhost:8080/api/produits; done
docker compose start logstash
```

Dans Kibana, `correlation.id : coupure-*` et `service.name : api-gateway` : 50 lignes après quelques secondes.
Expliquer : Filebeat n'avance pas sans accusé de réception, les lignes attendaient dans le fichier de Docker.

## 6. Ce qu'il faut retenir (2 min)

Les chiffres de la section 6 du rapport : 0 perte, médiane de 362 ms, 3 documents contre 149, 70 % de bruit au repos,
et l'erreur Eureka du sujet A découverte grâce aux journaux.

## Si quelque chose ne marche pas

| Problème | Action |
|---|---|
| Tableau vide | Période en haut à droite : *15 dernières minutes* ; relancer `scripts/trafic.py` |
| Commande en 409 | Stock épuisé : `python3 scripts/trafic.py 5` réapprovisionne |
| Kibana lent au premier affichage | Normal (chargement des modules) ; ouvrir les pages une fois avant |
