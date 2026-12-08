"""Charge de démonstration sur le parcours création puis confirmation d'un paiement test."""

import os
import random
from uuid import uuid4

from locust import HttpUser, between, task

DEMO_SECRET_KEY = os.getenv("DEMO_SECRET_KEY", "sk_test_de000001_demoKeyNotASecret")


class PaymentFlowUser(HttpUser):
    """Utilisateur virtuel qui crée et confirme des intents de paiement fictifs."""

    wait_time = between(1, 2)

    def on_start(self) -> None:
        self.client.headers.update({"Authorization": f"Bearer {DEMO_SECRET_KEY}"})

    @task
    def create_and_confirm_payment(self) -> None:
        request_id = uuid4().hex
        # Un payeur different a chaque fois : sinon les limites XG-13/XG-14 faussent la mesure.
        phone = f"+22177{random.randint(0, 9_999_999):07d}"  # noqa: S311
        with self.client.post(
            "/v1/payment-intents",
            headers={"Idempotency-Key": f"load-create-{request_id}"},
            json={"amount": 10_000, "currency": "XOF", "payer_phone": phone},
            name="POST /v1/payment-intents",
            catch_response=True,
        ) as response:
            if response.status_code != 201:
                response.failure(f"Création intent: HTTP {response.status_code}")
                return
            intent_id = response.json()["id"]
            response.success()

        with self.client.post(
            f"/v1/payment-intents/{intent_id}/confirm",
            headers={"Idempotency-Key": f"load-confirm-{request_id}"},
            name="POST /v1/payment-intents/:id/confirm",
            catch_response=True,
        ) as response:
            if response.status_code != 202:
                response.failure(f"Confirmation paiement: HTTP {response.status_code}")
            else:
                response.success()
