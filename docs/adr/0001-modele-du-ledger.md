# ADR 0001 - Modele du ledger

## Contexte
Tout mouvement d'argent doit etre comptabilise sans qu'aucun solde ne soit stocke dans une
colonne modifiable (lot 4, XG-16).

## Decision
- Deux tables : `ledger_transactions` et `ledger_entries`.
- Montant signe en `bigint` (XOF entier) : debit > 0, credit < 0. Somme d'une transaction = 0.
- Immuabilite imposee en base par des triggers `BEFORE UPDATE OR DELETE` et `BEFORE TRUNCATE`.
- Equilibre impose par un `CONSTRAINT TRIGGER ... DEFERRABLE INITIALLY DEFERRED` : verifie au
  COMMIT, donc toutes les ecritures d'une transaction peuvent etre inserees une par une.
- Le code applicatif valide aussi l'equilibre (double barriere) avant l'insertion.
- Les erreurs se corrigent par ecriture d'extourne, jamais par modification.

## Consequences
- Un solde = `-SUM(amount)` sur le compte (comptes createurs). Cout O(n) : un instantane
  materialise pourra etre ajoute si necessaire, avec preuve de coherence.
- Le trigger differe ajoute un cout par ecriture, acceptable pour l'exactitude garantie.
