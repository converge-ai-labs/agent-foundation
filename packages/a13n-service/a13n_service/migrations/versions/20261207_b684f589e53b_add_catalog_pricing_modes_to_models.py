"""add catalog pricing modes to models

Revision ID: b684f589e53b
Revises: 179040f25bf8
"""

import sqlalchemy as sa
from alembic import op

revision = "b684f589e53b"
down_revision = "179040f25bf8"
branch_labels = None
depends_on = None


# Freeze the provider types supported at this revision, independent of future catalog changes.
_METERED = (
    "'alibaba_model_studio', 'anthropic', 'aws_bedrock', 'azure_openai', 'cerebras', 'cloudflare_ai_gateway', "
    "'deepseek', 'fireworks', 'google_gemini', 'google_vertex', 'minimax', 'moonshot', 'openai', 'openrouter', "
    "'sambanova', 'together', 'typesafe', 'vercel', 'xai', 'zhipu'"
)
_CHECK = "ck_models_pricing_mode"


def upgrade() -> None:
    # Run at coordinated cutover, with old writers drained. Commit the metadata-only change
    # before backfill so the exclusive table lock does not span the row updates.
    with op.get_context().autocommit_block():
        op.add_column(
            "models",
            sa.Column("pricing_mode", sa.String(length=7), nullable=False, server_default="catalog"),
            if_not_exists=True,
        )
    op.execute("UPDATE models SET pricing_mode = 'custom' WHERE pricing_mode = 'catalog' AND pricing IS NOT NULL")
    op.execute(
        "UPDATE models AS m SET pricing_mode = 'none' FROM model_providers AS p "
        "WHERE m.provider_id = p.id AND m.pricing_mode = 'catalog' AND m.pricing IS NULL "
        f"AND p.type NOT IN ({_METERED})"
    )
    with op.get_context().autocommit_block():
        if _CHECK not in {c["name"] for c in sa.inspect(op.get_bind()).get_check_constraints("models")}:
            op.create_check_constraint(
                op.f(_CHECK),
                "models",
                "(pricing_mode = 'custom' AND pricing IS NOT NULL) OR "
                "(pricing_mode IN ('catalog', 'none') AND pricing IS NULL)",
                postgresql_not_valid=True,
            )
    # Validate under SHARE UPDATE EXCLUSIVE. Drop the default in its own short transaction.
    with op.get_context().autocommit_block():
        op.execute(f"ALTER TABLE models VALIDATE CONSTRAINT {_CHECK}")
        op.alter_column("models", "pricing_mode", server_default=None)


def downgrade() -> None:
    op.drop_constraint(op.f(_CHECK), "models", type_="check")
    op.drop_column("models", "pricing_mode")
