"""Regles XG-03 : numero E.164 senegalais et masquage."""

import re

E164_SN = re.compile(r"^\+2217\d{8}$")


def is_valid_phone(phone: str) -> bool:
    return E164_SN.fullmatch(phone) is not None


def mask_phone(phone: str) -> str:
    """+221771234512 -> '+221 77 *** ** 12' (utilise dans toutes les reponses et tous les logs)."""
    digits = phone[4:]
    return f"+221 {digits[:2]} *** ** {digits[-2:]}"


def phone_prefix(phone: str) -> str:
    """Prefixe a deux chiffres utilise pour le routage (76, 77, 78, 70, 75)."""
    return phone[4:6]
