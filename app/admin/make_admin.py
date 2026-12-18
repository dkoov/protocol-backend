"""Выдать или забрать права админа: `python -m app.admin.make_admin почта [--remove]`."""

import sys

from sqlalchemy import func, select

from app.core.db import SessionLocal
from app.models import User


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__)
        return 2
    email, remove = argv[0].strip().lower(), "--remove" in argv[1:]
    with SessionLocal() as db:
        user = db.scalar(select(User).where(func.lower(User.email) == email))
        if user is None:
            print(f"Пользователь {email} не найден")
            return 1
        if user.password_hash is None and not remove:
            print("У этого аккаунта нет пароля (вход через Яндекс). Задайте его через «Забыли пароль?».")
        user.is_admin = not remove
        db.commit()
        print(f"{email}: админ = {user.is_admin}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
