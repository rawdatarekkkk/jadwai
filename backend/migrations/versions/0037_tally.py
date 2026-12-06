"""Tally attendance integration: the university link, staff emails for Tally and the publish history."""
from alembic import op
import sqlalchemy as sa
revision = '0037'
down_revision = '0036'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'tally_link',
        sa.Column('workspace_id', sa.Integer(), sa.ForeignKey('workspace.id'), primary_key=True),
        sa.Column('university', sa.String(100), nullable=False),
        sa.Column('university_name', sa.String(200), nullable=False, server_default=''),
        sa.Column('from_term', sa.String(40), nullable=True),
        sa.Column('token_url', sa.String(300), nullable=True),
        sa.Column('api_base', sa.String(300), nullable=True),
        sa.Column('linked_by', sa.String(36), sa.ForeignKey('app_user.id'), nullable=False),
        sa.Column('linked_at', sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        'tally_staff_email',
        sa.Column('instructor_id', sa.String(36), sa.ForeignKey('record.id', ondelete='CASCADE'), primary_key=True),
        sa.Column('email', sa.String(200), nullable=False),
    )
    op.create_table(
        'tally_publish',
        sa.Column('id', sa.String(36), primary_key=True),
        sa.Column('university', sa.String(100), nullable=False),
        sa.Column('term_code', sa.String(40), nullable=False),
        sa.Column('publish_id', sa.String(100), nullable=False),
        sa.Column('version', sa.Integer(), nullable=True),
        sa.Column('run_id', sa.String(36), sa.ForeignKey('schedule_run.id', ondelete='SET NULL'), nullable=True),
        sa.Column('state', sa.String(20), nullable=False),
        sa.Column('fingerprint', sa.String(200), nullable=True),
        sa.Column('outcome', sa.JSON(), nullable=True),
        sa.Column('rows', sa.JSON(), nullable=False),
        sa.Column('note', sa.Text(), nullable=True),
        sa.Column('created_by', sa.String(36), sa.ForeignKey('app_user.id'), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('applied_at', sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("state IN ('checked','applied','held','approved','declined','failed')", name='tally_publish_state'),
    )
    op.create_index('tally_publish_term', 'tally_publish', ['university', 'term_code', 'created_at'])


def downgrade():
    op.drop_index('tally_publish_term', 'tally_publish')
    op.drop_table('tally_publish')
    op.drop_table('tally_staff_email')
    op.drop_table('tally_link')
