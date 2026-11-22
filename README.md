# Xaalis Gateway

Passerelle de paiement multi-operateurs (projet fintech, ISM).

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

## Variables d'environnement

Voir `.env.example` (aucun secret reel dans le depot).

## Etat d'avancement

- [x] Squelette Docker / CI / Alembic
- [x] Ledger en partie double (migration + service + tests)
- [ ] Marchands et cles d'API
- [ ] Intents, machine a etats, idempotence
- [ ] Operateurs simules, routage, disjoncteur
- [ ] Webhooks (outbox), remboursements
- [ ] Rapprochement, T+1, payouts
- [ ] SSE, GraphQL
