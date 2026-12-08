"""Contrat OpenAPI : toute erreur est un Problem Details (application/problem+json)."""

from typing import Any

from fastapi import FastAPI
from fastapi.openapi.utils import get_openapi

from xaalis.core.errors import PROBLEM_MEDIA_TYPE

_PROBLEM = {
    "description": "Erreur au format RFC 9457",
    "content": {PROBLEM_MEDIA_TYPE: {"schema": {"$ref": "#/components/schemas/ProblemOut"}}},
}


def install_openapi(app: FastAPI) -> None:
    def build() -> dict[str, Any]:
        if app.openapi_schema:
            return app.openapi_schema
        schema = get_openapi(
            title=app.title, version=app.version, summary=app.summary, routes=app.routes
        )
        for path in schema["paths"].values():
            for operation in path.values():
                responses = operation["responses"]
                responses["default"] = _PROBLEM
                if "422" in responses:
                    responses["422"] = _PROBLEM
        components = schema["components"]["schemas"]
        components.pop("HTTPValidationError", None)
        components.pop("ValidationError", None)
        app.openapi_schema = schema
        return schema

    app.openapi = build  # type: ignore[method-assign]
