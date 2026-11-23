"""Identifiants prefixes et triables dans le temps (ULID) : pi_, re_, po_, evt_, we_, m_."""

from ulid import ULID


def new_id(prefix: str) -> str:
    return f"{prefix}_{ULID()}"
