# ADR 0004 : verrous pessimistes et règle de bascule

- Statut : accepté

## Contexte
Des remboursements concurrents ne doivent jamais dépasser le paiement, et une bascule d'opérateur ne doit jamais débiter deux fois.

## Décision
- Isolation `READ COMMITTED` et `SELECT … FOR UPDATE`, toujours dans l'ordre : environnement du marchand, puis intent.
- Verrou consultatif par payeur pour la limite de 3 paiements en cours (XG-14).
- Bascule uniquement après un refus certain (connexion impossible, 503, 4xx). En cas d'issue incertaine (timeout), l'intent passe en `processing` et attend le callback ou l'expiration.
- Disjoncteur par opérateur en mémoire : ouvert après 5 échecs consécutifs, essai après 30 s.

## Alternatives écartées
`SERIALIZABLE` : impose de rejouer les transactions en échec.

## Conséquences
Les mouvements de fonds d'un même marchand sont sérialisés. Le disjoncteur n'est pas partagé entre plusieurs processus.
