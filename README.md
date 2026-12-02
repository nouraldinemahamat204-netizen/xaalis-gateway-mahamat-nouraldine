# Xaalis Gateway

Passerelle de paiement multi-operateurs (projet fintech, ISM).

- **Nom** :MAHAMAT
- **Prénom** : Nouraldine
- **Classe** : M2 DATA-IA, ISM Dakar

## Demarrage en une commande

```bash
docker compose up --build
```

- API : http://localhost:8000 (`/healthz`, `/readyz`, `/docs`)
- Simulateur d'operateurs : http://localhost:8100
- Marchand de demo : http://localhost:8200

## Developpement local

```bash
uv sync
uv run ruff check . && uv run ruff format --check .
uv run mypy
uv run pytest
```

## Essayer le lot 1 (marchands et cles d'API)

```bash
# 1. Jeton administrateur (12 h)
docker compose exec api python -m xaalis.admin_token

# 2. Creer un marchand : la cle secrete (sk_test_...) n'est affichee qu'UNE fois
curl -X POST http://localhost:8000/v1/admin/merchants \
  -H "Authorization: Bearer <JWT>" -H "Content-Type: application/json" \
  -d '{"name": "Ma Boutique"}'

# 3. Rotation : l'ancienne cle reste valide 24 h
curl -X POST http://localhost:8000/v1/api-keys/rotate -H "Authorization: Bearer sk_test_..."
```

## Variables d'environnement

Voir `.env.example` (aucun secret reel dans le depot).

## Etat d'avancement

- [x] Squelette Docker / CI / Alembic
- [x] Ledger en partie double (migration + service + tests)
- [x] Marchands et cles d'API (hachees, rotation 24 h, JWT admin, erreurs RFC 9457)
- [ ] Intents, machine a etats, idempotence
- [ ] Operateurs simules, routage, disjoncteur
- [ ] Webhooks (outbox), remboursements
- [ ] Rapprochement, T+1, payouts
- [ ] SSE, GraphQL
