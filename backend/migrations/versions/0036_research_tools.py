"""Workspace switch for research tools (the Evaluation page); off by default."""
from alembic import op
import sqlalchemy as sa
revision = '0036'
down_revision = '0035'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('workspace', sa.Column('research_tools', sa.Boolean(), nullable=False, server_default=sa.false()))


def downgrade():
    op.drop_column('workspace', 'research_tools')
