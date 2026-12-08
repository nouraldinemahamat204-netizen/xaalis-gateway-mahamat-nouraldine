# Test de charge local

Ce guide décrit comment exécuter le scénario Locust fourni dans [`locustfile.py`](locustfile.py). Chaque utilisateur virtuel crée un intent de **10 000 XOF**, puis le confirme. Les paiements et opérateurs sont simulés; ce test ne mesure pas un prestataire mobile money réel et ne doit jamais viser un environnement de production.

## Ce que le scénario mesure

Locust mesure séparément la réponse de `POST /v1/payment-intents` et celle de `POST /v1/payment-intents/{id}/confirm`. La création doit répondre `201` et la confirmation `202`. Les callbacks d’opérateur sont asynchrones; le scénario ne mesure pas le temps complet jusqu’au statut final `succeeded`.

Les utilisateurs Locust partagent le numéro de test `+221771234512`. L’API limite les paiements simultanément en traitement par payeur. Une erreur `429` peut donc signaler une contention induite par ce scénario, et non une saturation générale du serveur. Le profil normal peut également inclure les échecs des opérateurs simulés.

## Prérequis et démarrage

- Docker Desktop avec Docker Compose;
- Python 3.12 et [`uv`](https://docs.astral.sh/uv/);
- une machine de développement, jamais une base ou une clé de production.

Depuis le dossier du projet :

```powershell
docker compose up --build -d
docker compose ps
Invoke-RestMethod http://localhost:8000/healthz
Invoke-RestMethod http://localhost:8000/readyz
uv sync --frozen --group dev
```

Attendre que `api`, `db`, `redis`, `operators`, `merchant-demo` et `worker` soient démarrés et que l’API soit prête. La clé de test par défaut est déjà seedée; Locust la lit depuis `DEMO_SECRET_KEY` ou utilise la valeur locale par défaut du scénario.

## Essai rapide avec l’interface Locust

```powershell
uv run locust -f locustfile.py --host http://localhost:8000
```

Ouvrir [http://localhost:8089](http://localhost:8089), commencer par **1 utilisateur** et un rythme de démarrage de **1 utilisateur/seconde**, puis vérifier les réponses et les erreurs avant d’augmenter progressivement la charge.

## Essai reproductible sans interface

Commencer par un essai court à un utilisateur :

```powershell
uv run locust -f locustfile.py --host http://localhost:8000 --headless --users 1 --spawn-rate 1 --run-time 30s
```

Puis faire l’essai indicatif à cinq utilisateurs pendant deux minutes :

```powershell
New-Item -ItemType Directory -Force results | Out-Null
uv run locust -f locustfile.py --host http://localhost:8000 --headless --users 5 --spawn-rate 1 --run-time 2m --csv results/locust-5u --html results/locust-5u.html
```

Locust affiche à la fin les requêtes/seconde, les temps de réponse (dont la médiane et le 95e percentile), les codes et le nombre d’échecs. Les rapports CSV et HTML sont écrits sous `results/`. Compare les mêmes durées et niveaux d’utilisateurs entre deux exécutions; la latence et les résultats dépendent de la machine et de l’état des services.

### Depuis Linux ou macOS

Les commandes `uv run locust ...` sont identiques. Remplacer la création du dossier PowerShell par :

```bash
mkdir -p results
```

## Lire les résultats

- **`POST /v1/payment-intents`** : rechercher les réponses `201`, la médiane et le 95e percentile.
- **`POST /v1/payment-intents/:id/confirm`** : les réponses acceptées sont `202`; elles signifient que le traitement est lancé, pas que le paiement est déjà réussi.
- **Échecs** : ouvrir l’onglet/rapport des erreurs Locust. Examiner les `429` de contention par payeur et les erreurs issues des opérateurs simulés avant d’interpréter le résultat comme un problème de capacité.
- **RPS et latence** : préciser le nombre d’utilisateurs, le temps d’exécution et la configuration de la machine lorsque tu présentes une mesure. Ce dépôt ne définit pas de seuil de performance contractuel.

## Données et remise en état

Chaque itération crée un nouvel intent et de nouvelles écritures de test. Les enregistrements restent dans PostgreSQL après l’arrêt de Locust. Le simulateur utilise des états en mémoire; un redémarrage de service les réinitialise. Pour arrêter Locust, utiliser `Ctrl+C`. Pour arrêter les services :

```powershell
docker compose down
```

Cette commande conserve le volume PostgreSQL. `docker compose down -v` supprime ce volume et toutes les données locales; ne l’utiliser que si leur effacement est voulu.

## Régénérer le schéma OpenAPI

Le fichier [`openapi.json`](openapi.json) est généré directement depuis l’application FastAPI. Pour le mettre à jour après une modification des routes ou schémas :

```powershell
uv run python -c "import json; from pathlib import Path; from xaalis.main import app; Path('openapi.json').write_text(json.dumps(app.openapi(), ensure_ascii=False, indent=2) + chr(10), encoding='utf-8')"
```
