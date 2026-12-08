# Xaalis Gateway

Passerelle de paiement multi-opérateurs (projet fintech, ISM Dakar).

- **Nom :** MAHAMAT Nouraldine
- **Classe :** M2 DATA-IA, ISM Dakar

## Installation et démarrage

Prérequis : Docker Desktop avec Compose. Depuis la racine du dépôt, cette commande construit les images, démarre PostgreSQL et Redis, applique les migrations, charge les données de démonstration et lance l’API et les services simulés :

```bash
docker compose up --build
```

Les services sont accessibles ici :

| Service | URL | Utilité |
|---|---|---|
| API | http://localhost:8000 | OpenAPI : `/docs`; état : `/healthz` et `/readyz` |
| Simulateur opérateurs | http://localhost:8100 | Opérateurs de paiement simulés |
| Marchand de démonstration | http://localhost:8200 | Réception des webhooks simulés |

Arrêt : `docker compose down`. Les données PostgreSQL restent dans le volume Compose `pgdata`; pour repartir d’une base vide, `docker compose down -v` supprime ce volume.

## Configuration

Les valeurs par défaut de `docker-compose.yml` sont destinées au développement local uniquement. Pour les remplacer, copiez `.env.example` en `.env` et modifiez les valeurs avant le démarrage. Compose lit automatiquement ce fichier.

| Variable | Rôle | Valeur locale par défaut |
|---|---|---|
| `DATABASE_URL` | Connexion PostgreSQL | `postgresql+asyncpg://xaalis:xaalis@db:5432/xaalis` dans Compose |
| `REDIS_URL` | Redis pour la limitation de débit | `redis://redis:6379/0` dans Compose; vide pour le limiteur mémoire |
| `KEY_PEPPER` | Secret de hachage des clés marchands | valeur de développement dans Compose |
| `JWT_SECRET` | Signature des jetons administrateur | valeur de développement dans Compose |
| `OPERATORS_URL` | URL interne du simulateur | `http://operators:8100` |
| `OPERATORS_CALLBACK_BASE` | URL de rappel interne vers l’API | `http://api:8000` |
| `OPERATOR_SECRET` | Secret partagé avec le simulateur | valeur de développement dans Compose |
| `DEMO_SECRET_KEY` | Clé secrète du marchand de démonstration | `sk_test_de000001_demoKeyNotASecret` |
| `DEMO_PUBLISHABLE_KEY` | Clé publique de démonstration | `pk_test_demoPublishableKey` |
| `DEMO_WEBHOOK_SECRET` | Signature des webhooks de démonstration | `whsec_demoNotASecret` |
| `LOG_LEVEL` | Niveau des journaux | `INFO` |

Ne réutilisez pas les secrets ou mots de passe de développement en production et ne commitez pas `.env`.

## Comptes et clés de démonstration

Au démarrage, le service de migration crée le marchand `m_DEMO000000000000000000000`. Pour les appels marchands, utilisez :

- Clé secrète : `sk_test_de000001_demoKeyNotASecret`
- Clé publique : `pk_test_demoPublishableKey`
- Secret de webhook : `whsec_demoNotASecret`

Ces valeurs sont publiques et réservées à la démonstration. Le jeton administrateur se génère à la demande et expire après 12 heures :

```bash
docker compose exec api python -m xaalis.admin_token
```

Utilisez le jeton obtenu comme `Authorization: Bearer <JWT>` pour les routes administrateur. La clé secrète marchande est présentée une seule fois lors de la création d’un nouveau marchand; la rotation conserve l’ancienne clé valide pendant 24 heures.

## Développement, tests et charge

Avec Python 3.12 et [uv](https://docs.astral.sh/uv/) :

```bash
uv sync --frozen --group dev
uv run ruff check .
uv run ruff format --check .
uv run mypy
```

Les tests utilisent PostgreSQL (pas SQLite). La suite CI utilise Testcontainers; en local, Docker doit être accessible à Python. Si PostgreSQL tourne déjà via Compose, créez une base dédiée, migrez-la puis lancez pytest :

```bash
docker compose up -d db
docker compose exec -T db createdb -U xaalis xaalis_test
```

PowerShell :

```powershell
$env:DATABASE_URL = "postgresql+asyncpg://xaalis:xaalis@localhost:5432/xaalis_test"
uv run alembic upgrade head
uv run pytest
Remove-Item Env:DATABASE_URL
```

Sous Linux/macOS, après la création de la base ci-dessus :

```bash
DATABASE_URL=postgresql+asyncpg://xaalis:xaalis@localhost:5432/xaalis_test uv run alembic upgrade head
DATABASE_URL=postgresql+asyncpg://xaalis:xaalis@localhost:5432/xaalis_test uv run pytest
```

Un scénario de charge Locust crée puis confirme des intents avec le marchand et l’opérateur simulés. Il produit des paiements de test dans la base et n’est pas prévu pour un environnement de production :

```bash
uv run locust -f locustfile.py --host http://localhost:8000
```

Ouvrez http://localhost:8089 pour choisir le nombre d’utilisateurs et le rythme. Pour un essai reproductible sans interface, lancez par exemple :

```bash
uv run locust -f locustfile.py --host http://localhost:8000 --headless --users 5 --spawn-rate 1 --run-time 2m
```

La clé de test par défaut correspond au seed local. Pour une autre clé, définissez `DEMO_SECRET_KEY` dans l’environnement avant de lancer Locust. Les paiements de test créés restent dans PostgreSQL; lancez la charge uniquement sur une base de développement contrôlée.

Couverture exigée en CI : 85 % (`uv run pytest --cov-fail-under=85`).

Contrat d'API (Schemathesis), sur une passerelle et un simulateur déjà démarrés, avec une base de développement :

```bash
sh scripts/contract.sh
```

Avec les limites de débit par défaut, beaucoup de requêtes recevraient 429 : relevez `RATE_LIMIT_KEY_PER_MINUTE` et `RATE_LIMIT_PAYER_PER_MINUTE` sur l'API testée (voir `.github/workflows/ci.yml`). Le schéma exporté est dans [openapi.json](openapi.json) et la mesure de charge dans [docs/load-test.md](docs/load-test.md).

## Architecture

Voir [ARCHITECTURE.md](ARCHITECTURE.md) pour les modules, leurs dépendances et le flux de paiement.

## Référence API et test de charge

- Schéma OpenAPI exporté : [openapi.json](openapi.json), aussi servi par l’API à `/openapi.json`.
- Procédure du test de charge Locust : [load-test.md](load-test.md).

## Livrables de démonstration

- Vidéo de démonstration (5 minutes maximum) : [voir la vidéo sur Google Drive](https://drive.google.com/file/d/1sb-Xebm-uqgAtXJDXZeLlusv3i2rt4q9/view?usp=sharing).
- Déclaration d’usage de l’intelligence artificielle : [AI_USAGE.md](AI_USAGE.md).

## Limites connues

- Les opérateurs et le marchand de démonstration sont des simulateurs; aucun paiement réel n’est exécuté.
- Les secrets par défaut, les comptes de démonstration et les données seedées ne sont pas adaptés à la production.
- Le worker de rapprochement est une boucle de fond simple; la haute disponibilité et la montée en charge multi-instance ne sont pas couvertes.
- Le scénario Locust couvre la création et la confirmation de paiements simulés; il ne représente pas une capacité de production.
- Les tests d’intégration nécessitent PostgreSQL et les tests Testcontainers nécessitent un moteur Docker accessible.
- Pas de déploiement cloud, de gestion de secrets externe ni de tests de charge de production inclus.
- Les routes signées (remboursement, virement) ne sont couvertes par Schemathesis que jusqu'au refus de signature ; leur logique est testée par pytest.
- La protection SSRF ne couvre pas le DNS rebinding (voir ADR 0005).

## État fonctionnel

Marchands et clés API, ledger en partie double, intents et idempotence, routage et disjoncteur, webhooks, remboursements, rapprochement, payouts, SSE et GraphQL. Les détails des décisions de conception sont dans [docs/adr](docs/adr/).
