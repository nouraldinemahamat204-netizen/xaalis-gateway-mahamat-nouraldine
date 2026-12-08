# ADR 0005 : relances, dead letter et rejeu

- Statut : accepté

## Contexte
Un marchand peut être indisponible pendant plusieurs heures.

## Décision
8 tentatives, délai `15 s × 4^(n-1)` avec ±20 % d'aléa (environ 23 h au total), puis statut `dead`. `POST /v1/webhook-events/{id}/replay` relance l'événement. Chaque envoi est signé (HMAC-SHA256 horodaté), sans suivre les redirections, avec revalidation SSRF de l'URL.

## Conséquences
Un rejeu peut redélivrer un événement déjà reçu. La revalidation SSRF résout le nom avant la connexion HTTP, qui le résout à nouveau : une attaque par DNS rebinding reste théoriquement possible.
