"""free minutes 20

Бесплатный лимит вырос с 15 до 20 минут в месяц. Тем, у кого стоял старый лимит по умолчанию, поднимаем его;
лимиты, выставленные вручную в админке, не трогаем.

Revision ID: a1f20c0d0e20
Revises: 4315be509b81
Create Date: 2026-12-06 12:00:00
"""
from typing import Sequence, Union

from alembic import op

revision: str = "a1f20c0d0e20"
down_revision: Union[str, Sequence[str], None] = "4315be509b81"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("UPDATE users SET minutes_limit = 20 WHERE minutes_limit = 15")


def downgrade() -> None:
    op.execute("UPDATE users SET minutes_limit = 15 WHERE minutes_limit = 20")
