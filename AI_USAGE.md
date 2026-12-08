# Déclaration d’usage de l’intelligence artificielle

## Assistant utilisé

- **Outil :** ChatGPT (OpenAI). La version exacte du modèle n’a pas été consignée.
- **Période :** pendant les différentes étapes du projet; utilisation documentée pour la finalisation et les vérifications du 30 nov au 7 décembre 2026.
- **Projet concerné :** Xaalis Gateway, passerelle de paiement multi-opérateurs réalisée dans le cadre du M2 DATA-IA à l’ISM Dakar.

## Usages de l’assistant

J’ai utilisé ChatGPT comme outil d’aide au travail, notamment pour :

- mieux comprendre le sujet, les exigences fonctionnelles et les notions liées à une passerelle de paiement;
- clarifier l’architecture du projet, le rôle de ses composants et les échanges entre l’API, les opérateurs simulés, le worker, les webhooks et la base de données;
- analyser des messages d’erreur, des traces et des comportements inattendus pendant le développement, afin d’en comprendre la cause et de trouver une correction;
- obtenir des propositions de code ou de commandes, puis les adapter au projet;
- préparer la documentation et le scénario de démonstration, ainsi que les commandes de vérification locale.

Les propositions de l’assistant ont servi de pistes de travail. Je les ai examinées et adaptées au dépôt. Dans le cadre de cette assistance, les services locaux ont été lancés et les parcours de paiement, de suivi SSE, de bascule d’opérateur, de remboursement partiel, de livraison et rejeu de webhook, de rapprochement et de règlement T+1 ont été vérifiés. Ces vérifications ont aussi permis de repérer puis corriger une erreur SQL rencontrée lors d’un remboursement.

## Second assistant : Claude (Anthropic)

- **Date :** 8 décembre 2026.
- **Travail réalisé par Claude à ma demande**, à partir du barème du projet :
  - écriture des tests de concurrence, d'idempotence, de cycle de vie, de propriétés (Hypothesis), BOLA, SSRF, SSE, GraphQL, webhooks et worker ;
  - correction des défauts trouvés : contexte GraphQL invalide, plage 100.64.0.0/10 acceptée par la protection SSRF, erreurs 500 sur l'octet nul, dates numériques acceptées, en-tête `Allow` incomplet, clés d'idempotence jamais purgées ;
  - contrat OpenAPI des erreurs, configuration Schemathesis, CI à 85 % de couverture ;
  - essai de charge, `docs/load-test.md`, ADR 0003 à 0006, `openapi.json` et compléments du README.

Ces éléments ont été produits par l'assistant et non écrits par moi ; les vérifications citées ont été exécutées par lui dans son environnement.

## Responsabilité et limites

ChatGPT peut proposer du code inexact, incomplet ou incompatible avec l’environnement. Je reste responsable du code livré, de sa compréhension et des résultats présentés. Les suggestions doivent être vérifiées par lecture, exécution et tests adaptés avant leur utilisation.

Les opérateurs et les paiements du projet sont simulés. Les clés utilisées pour les démonstrations sont des clés locales de test; aucune clé réelle ni donnée sensible ne doit figurer dans cette déclaration.

## Attestation

Je déclare que cette déclaration décrit fidèlement l’usage de ChatGPT et de Claude dans le cadre de ce projet.

- **Nom :** MAHAMAT Nouraldine
- **Date de déclaration :** 8 décembre 2026
