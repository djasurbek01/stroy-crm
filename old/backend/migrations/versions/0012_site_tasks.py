"""site tasks and orders shared with the customer

Revision ID: 0012
Revises: 0011
"""
from alembic import op
import sqlalchemy as sa


revision = '0012'
down_revision = '0011'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('site_tasks',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('organization_id', sa.Integer(), nullable=False),
    sa.Column('project_id', sa.Integer(), nullable=False),
    sa.Column('kind', sa.String(length=10), server_default='task', nullable=False),
    sa.Column('side', sa.String(length=12), server_default='contractor', nullable=False),
    sa.Column('source', sa.String(length=10), server_default='staff', nullable=False),
    sa.Column('title', sa.String(length=300), nullable=False),
    sa.Column('note', sa.String(length=1000), server_default='', nullable=False),
    sa.Column('author', sa.String(length=120), server_default='', nullable=False),
    sa.Column('due_date', sa.Date(), nullable=True),
    sa.Column('done_at', sa.DateTime(), nullable=True),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.ForeignKeyConstraint(['organization_id'], ['organizations.id'], ),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('site_tasks', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_site_tasks_organization_id'), ['organization_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_site_tasks_project_id'), ['project_id'], unique=False)


def downgrade() -> None:
    with op.batch_alter_table('site_tasks', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_site_tasks_project_id'))
        batch_op.drop_index(batch_op.f('ix_site_tasks_organization_id'))

    op.drop_table('site_tasks')
