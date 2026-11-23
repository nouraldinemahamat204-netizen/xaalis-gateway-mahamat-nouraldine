"""Regles XG-01, XG-04, XG-05, XG-06. Aucun float : uniquement des entiers (XOF)."""

MIN_AMOUNT = 100
MAX_AMOUNT = 2_000_000
FEE_RATE_NUM = 18  # 1,8 % = 18 / 1000
FEE_RATE_DEN = 1000
MIN_FEE = 100
MAX_FEE = 5_000

# Cout operateur en pour-mille (XG-06) : 0,9 % / 1,0 % / 0,8 %
OPERATOR_COST_PERMILLE = {"gopay": 9, "teranga": 10, "ndiaga": 8}


def commission(amount: int) -> int:
    """1,8 % arrondi a l'unite superieure, borne a [100 ; 5 000]."""
    raw = -(-amount * FEE_RATE_NUM // FEE_RATE_DEN)  # ceil en entiers
    return min(max(raw, MIN_FEE), MAX_FEE)


def net(amount: int) -> int:
    return amount - commission(amount)


def operator_cost(amount: int, operator: str) -> int:
    permille = OPERATOR_COST_PERMILLE[operator]
    return -(-amount * permille // 1000)
