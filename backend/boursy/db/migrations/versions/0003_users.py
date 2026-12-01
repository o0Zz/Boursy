"""users: logins, per-user portfolios and settings, shared server settings

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-01 22:55:00.151394

Existing data belongs to a first admin user, "owner" (id 1). Its password hash stays empty here:
the app sets it at start-up from BOURSY_APP_PASSWORD. The AI section of the settings moves to the new
server settings, shared by every user.
"""

import json
import secrets
from collections.abc import Sequence
from datetime import UTC, datetime

import sqlalchemy as sa
from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OWNER_ID = 1


def _now() -> str:
    return datetime.now(UTC).replace(tzinfo=None).isoformat(sep=" ")  # naive UTC, like the app


def upgrade() -> None:
    op.create_table(
        "server_config",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("data", sa.JSON(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_server_config")),
    )
    op.create_table(
        "users",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("username", sa.String(length=64), nullable=False),
        sa.Column("password_hash", sa.String(length=256), nullable=False),
        sa.Column("session_key", sa.String(length=64), nullable=False),
        sa.Column("is_admin", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_users")),
        sa.UniqueConstraint("username", name=op.f("uq_users_username")),
        sqlite_autoincrement=True,
    )
    bind = op.get_bind()
    bind.execute(
        sa.text(
            "INSERT INTO users (id, username, password_hash, session_key, is_admin, created_at) "
            "VALUES (:id, 'owner', '', :key, 1, :now)"
        ),
        {"id": OWNER_ID, "key": secrets.token_hex(16), "now": _now()},
    )

    # Move the AI settings out of the (single) user settings row.
    for row_id, data in bind.execute(sa.text("SELECT id, data FROM app_config")).fetchall():
        data = json.loads(data) if isinstance(data, str) else dict(data or {})
        ai = data.pop("ai", None)
        bind.execute(
            sa.text("UPDATE app_config SET data = :data WHERE id = :id"),
            {"data": json.dumps(data), "id": row_id},
        )
        if ai is not None:
            bind.execute(
                sa.text("INSERT INTO server_config (id, data, updated_at) VALUES (1, :data, :now)"),
                {"data": json.dumps({"ai": ai}), "now": _now()},
            )

    owner = sa.text(str(OWNER_ID))
    with op.batch_alter_table("app_config", schema=None) as batch_op:
        batch_op.add_column(sa.Column("user_id", sa.Integer(), nullable=False, server_default=owner))
        batch_op.create_unique_constraint(batch_op.f("uq_app_config_user_id"), ["user_id"])
        batch_op.create_foreign_key(
            batch_op.f("fk_app_config_user_id_users"), "users", ["user_id"], ["id"], ondelete="CASCADE"
        )
    with op.batch_alter_table("app_config", schema=None) as batch_op:
        batch_op.alter_column("user_id", server_default=None)

    for table in ("backtest_runs", "notifications"):
        with op.batch_alter_table(table, schema=None) as batch_op:
            batch_op.add_column(sa.Column("user_id", sa.Integer(), nullable=True))
            batch_op.create_index(batch_op.f(f"ix_{table}_user_id"), ["user_id"], unique=False)
            batch_op.create_foreign_key(
                batch_op.f(f"fk_{table}_user_id_users"), "users", ["user_id"], ["id"], ondelete="CASCADE"
            )
        bind.execute(sa.text(f"UPDATE {table} SET user_id = :id"), {"id": OWNER_ID})

    with op.batch_alter_table("portfolios", schema=None) as batch_op:
        batch_op.add_column(sa.Column("user_id", sa.Integer(), nullable=False, server_default=owner))
        batch_op.drop_constraint(batch_op.f("uq_portfolios_mode"), type_="unique")
        batch_op.create_index(batch_op.f("ix_portfolios_user_id"), ["user_id"], unique=False)
        batch_op.create_unique_constraint("uq_portfolios_user_id_mode", ["user_id", "mode"])
        batch_op.create_foreign_key(
            batch_op.f("fk_portfolios_user_id_users"), "users", ["user_id"], ["id"], ondelete="CASCADE"
        )
    with op.batch_alter_table("portfolios", schema=None) as batch_op:
        batch_op.alter_column("user_id", server_default=None)


def downgrade() -> None:
    """Back to one user: only the first admin's portfolios and settings are kept."""
    bind = op.get_bind()
    keep = bind.execute(sa.text("SELECT id FROM users WHERE is_admin = 1 ORDER BY id LIMIT 1")).scalar()
    others = "SELECT id FROM portfolios WHERE user_id IS NOT :keep"
    for table in ("trades", "proposals", "equity_snapshots", "cash_movements", "positions"):
        bind.execute(sa.text(f"DELETE FROM {table} WHERE portfolio_id IN ({others})"), {"keep": keep})
    bind.execute(sa.text("DELETE FROM portfolios WHERE user_id IS NOT :keep"), {"keep": keep})
    bind.execute(sa.text("DELETE FROM app_config WHERE user_id IS NOT :keep"), {"keep": keep})
    for table in ("notifications", "backtest_runs"):
        bind.execute(
            sa.text(f"DELETE FROM {table} WHERE user_id IS NOT NULL AND user_id IS NOT :keep"), {"keep": keep}
        )

    server = bind.execute(sa.text("SELECT data FROM server_config WHERE id = 1")).scalar()
    ai = (json.loads(server) if isinstance(server, str) else dict(server or {})).get("ai") if server else None
    if ai is not None:
        for row_id, data in bind.execute(sa.text("SELECT id, data FROM app_config")).fetchall():
            data = json.loads(data) if isinstance(data, str) else dict(data or {})
            data["ai"] = ai
            bind.execute(
                sa.text("UPDATE app_config SET data = :data WHERE id = :id"),
                {"data": json.dumps(data), "id": row_id},
            )

    with op.batch_alter_table("portfolios", schema=None) as batch_op:
        batch_op.drop_constraint(batch_op.f("fk_portfolios_user_id_users"), type_="foreignkey")
        batch_op.drop_constraint("uq_portfolios_user_id_mode", type_="unique")
        batch_op.drop_index(batch_op.f("ix_portfolios_user_id"))
        batch_op.create_unique_constraint(batch_op.f("uq_portfolios_mode"), ["mode"])
        batch_op.drop_column("user_id")

    for table in ("notifications", "backtest_runs"):
        with op.batch_alter_table(table, schema=None) as batch_op:
            batch_op.drop_constraint(batch_op.f(f"fk_{table}_user_id_users"), type_="foreignkey")
            batch_op.drop_index(batch_op.f(f"ix_{table}_user_id"))
            batch_op.drop_column("user_id")

    with op.batch_alter_table("app_config", schema=None) as batch_op:
        batch_op.drop_constraint(batch_op.f("fk_app_config_user_id_users"), type_="foreignkey")
        batch_op.drop_constraint(batch_op.f("uq_app_config_user_id"), type_="unique")
        batch_op.drop_column("user_id")

    op.drop_table("users")
    op.drop_table("server_config")
