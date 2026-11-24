# ADR 0002 - Hachage des cles d'API

## Contexte
Les cles secretes (`sk_...`) ne doivent jamais etre stockees en clair (API2, lot 1). Elles sont
verifiees a chaque requete : le cout de verification compte pour la latence (objectif : 200
creations d'intent/s, p95 < 150 ms).

## Decision
- Cle de 256 bits d'entropie (`secrets.token_urlsafe(32)`), format `sk_<env>_<lookup>_<secret>`.
- Empreinte = **HMAC-SHA256(pepper, cle)** ; le pepper vient de l'environnement (`KEY_PEPPER`),
  jamais de la base ni du depot.
- Le `lookup` (8 hex, non secret) retrouve la ligne par index unique ; la comparaison des
  empreintes utilise `hmac.compare_digest` (temps constant). Une cle inconnue est comparee a
  une empreinte factice pour ne pas distinguer « cle inconnue » de « mauvaise cle ».
- Le prefixe d'environnement fait partie de la valeur hachee : changer `sk_test_` en `sk_live_`
  invalide la cle (etancheite test/live, XG-12).

## Alternatives ecartees
- **Argon2id** : concu pour des mots de passe a faible entropie. Ici la cle est aleatoire a 256
  bits, donc un hachage lent n'apporte aucune resistance supplementaire au force brut, mais
  ajouterait des dizaines de millisecondes a chaque requete authentifiee.
- **SHA-256 simple sans pepper** : acceptable pour des cles a haute entropie, mais le pepper
  protege en plus si seule la base fuite.

## Consequences
- Verification en O(1) et quelques microsecondes.
- La perte du pepper invalide toutes les cles : il doit etre sauvegarde hors du depot.
- Rotation : l'ancienne cle recoit `expires_at = now() + 24 h` ; la nouvelle est creee dans la
  meme transaction, apres un verrou `FOR UPDATE` sur l'environnement (rotations serialisees).
