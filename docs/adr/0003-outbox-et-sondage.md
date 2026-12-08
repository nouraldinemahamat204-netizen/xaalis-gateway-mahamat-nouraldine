# ADR 0003 : outbox transactionnelle et worker par sondage

- Statut : accepté

## Contexte
Un webhook ne doit ni partir pour un paiement annulé, ni se perdre pour un paiement validé.

## Décision
L'événement est inséré dans `webhook_events` dans la même transaction que le changement d'état. Un worker interroge la table (toutes les secondes), crée les livraisons et les envoie, avec `FOR UPDATE SKIP LOCKED`.

## Alternatives écartées
- Appel HTTP direct dans la requête : lent, et incohérent si le commit échoue.
- File externe (RabbitMQ, Kafka) : un composant de plus, et la double écriture reste à résoudre.

## Conséquences
Livraison « au moins une fois » : le marchand doit dédupliquer sur `X-Xaalis-Event-Id`. Le sondage ajoute jusqu'à une seconde de latence.
