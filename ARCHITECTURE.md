# Architecture

Xaalis Gateway est une API FastAPI asynchrone structurée autour des domaines métier. Les modules métier dépendent des contrats et utilitaires de `core`; les routes API adaptent HTTP vers ces services. PostgreSQL est la source de vérité. Redis fournit le stockage du limiteur de débit en exécution Compose.

```mermaid
flowchart LR
    Client[Marchand / client] --> API[API FastAPI<br/>xaalis.api]
    API --> Core[core<br/>config · auth · DB · erreurs]
    API --> Merchants[merchants]
    API --> Payments[payments]
    Payments --> Ledger[ledger]
    Payments --> Operators[Simulateur opérateurs<br/>operators_sim]
    Payments --> Hooks[webhooks<br/>outbox + livraison]
    Hooks --> Demo[Marchand simulé<br/>merchant_demo]
    Worker[worker] --> Reconcile[reconciliation]
    Reconcile --> Ledger
    API --> PG[(PostgreSQL)]
    Merchants --> PG
    Payments --> PG
    Ledger --> PG
    Hooks --> PG
    Reconcile --> PG
    Core --> Redis[(Redis, limiteur)]
    Migrations[Alembic + seed] --> PG
```

## Modules et dépendances

- **`xaalis.main` et `xaalis.api`** : assemblent l’application et exposent les routes admin, marchands, clés, paiements, fonds, webhooks, opérateurs, SSE et GraphQL. Les routes appellent les services métier et utilisent les schémas Pydantic.
- **`xaalis.core`** : configuration depuis l’environnement, connexion SQLAlchemy asynchrone, authentification, erreurs HTTP, idempotence, identifiants, journalisation, métriques, middleware et limitation de débit. C’est la couche partagée; elle ne dépend pas des routes.
- **`xaalis.merchants`** : création des marchands, hachage et rotation des clés. Utilise `core` et PostgreSQL.
- **`xaalis.payments`** : règles et orchestration des paiements, frais, états, routage opérateur, disjoncteur et opérations sur les fonds. Utilise `core`, `merchants`, `ledger` et le client HTTP d’opérateur.
- **`xaalis.ledger`** : comptes et écritures équilibrées en partie double. Utilisé par les paiements, remboursements et rapprochements; PostgreSQL garantit les contraintes d’intégrité.
- **`xaalis.webhooks`** : événements transactionnels via outbox, signatures, protection SSRF et livraison avec reprise. Déclenché par les services métier et le worker; stocke événements et livraisons dans PostgreSQL.
- **`xaalis.reconciliation` et `xaalis.worker`** : import et rapprochement des relevés simulés, tâches périodiques de fond et traitement des livraisons en attente. Le worker appelle les services de rapprochement et de webhook.
- **`operators_sim` et `merchant_demo`** : applications FastAPI autonomes de simulation, appelées par la passerelle pendant les parcours de démonstration; elles ne sont pas des dépendances métier de production.
- **`alembic/` et `xaalis.seed`** : migrations du schéma et données de démonstration; lancées par le service `migrate` avant l’API dans Compose.

## Flux de paiement simplifié

Le marchand authentifié soumet une demande à l’API. Le domaine `payments` valide l’idempotence et les règles, choisit un opérateur simulé, puis persiste l’état et les écritures du ledger dans PostgreSQL. Les événements sont inscrits dans l’outbox; le worker les livre au marchand simulé et exécute les tâches de rapprochement. Les callbacks opérateur reviennent à l’API, qui met à jour le paiement et le ledger.
