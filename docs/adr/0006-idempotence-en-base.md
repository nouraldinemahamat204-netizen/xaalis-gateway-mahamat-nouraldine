# ADR 0006 : idempotence stockée dans PostgreSQL

- Statut : accepté

## Contexte
Un client qui réessaie après une coupure ne doit pas créer un second paiement ou remboursement.

## Décision
La clé `(marchand, environnement, Idempotency-Key)` est insérée dans la même transaction que l'effet. Une requête concurrente attend sur l'index unique puis rejoue la réponse (`Idempotent-Replayed: true`). Un corps différent avec la même clé est refusé (422). Le worker purge les clés de plus de 24 h.

## Alternatives écartées
Redis : la clé et l'effet ne seraient plus atomiques.

## Conséquences
Seuls les succès sont mémorisés : après une erreur, la même clé peut être réessayée.
