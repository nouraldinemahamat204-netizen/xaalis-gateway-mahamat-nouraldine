"""Noms des comptes du grand livre. Les comptes de l'environnement test sont prefixes `test:`
pour que les soldes test et live restent totalement etanches (XG-12)."""


def account(livemode: bool, name: str, ident: str | None = None) -> str:
    base = name if ident is None else f"{name}:{ident}"
    return base if livemode else f"test:{base}"
