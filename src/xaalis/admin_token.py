"""Affiche un JWT administrateur (12 h) pour la demo :

docker compose exec api python -m xaalis.admin_token
"""

from xaalis.core.auth import create_admin_token


def main() -> None:
    print(create_admin_token())


if __name__ == "__main__":
    main()
