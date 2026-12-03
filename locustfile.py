"""Sonde de charge basique pour vérifier la disponibilité HTTP de l'API."""

from locust import HttpUser, task


class HealthUser(HttpUser):
    """Utilisateur virtuel qui interroge périodiquement le endpoint de santé."""

    @task
    def health(self) -> None:
        self.client.get("/healthz", name="GET /healthz")
