"""Routage (lot 3, XG-06) : operateurs eligibles selon le prefixe, tries du moins cher au plus cher,
puis, a cout egal, par meilleur taux de succes sur les 5 dernieres minutes."""

from collections.abc import Mapping, Sequence
from fractions import Fraction

from xaalis.payments.domain import phone_prefix
from xaalis.payments.fees import OPERATOR_COST_PERMILLE

PREFIX_OPERATORS: dict[str, tuple[str, ...]] = {
    "77": ("gopay", "ndiaga"),
    "78": ("gopay",),
    "76": ("teranga",),
    "70": ("teranga",),
    "75": ("ndiaga",),
}


def eligible_operators(phone: str) -> list[str]:
    return list(PREFIX_OPERATORS.get(phone_prefix(phone), ()))


def rank_operators(operators: Sequence[str], success_rates: Mapping[str, Fraction]) -> list[str]:
    """Le cout est proportionnel au montant : le classement ne depend donc pas du montant.
    Fractions exactes (pas de float) ; operateur sans historique = taux 1."""
    return sorted(
        operators,
        key=lambda op: (OPERATOR_COST_PERMILLE[op], -success_rates.get(op, Fraction(1)), op),
    )
