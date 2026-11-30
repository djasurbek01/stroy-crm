"""work stages (schedule) and customer link on projects

Revision ID: 0011
Revises: 0010
"""
from alembic import op
import sqlalchemy as sa


revision = '0011'
down_revision = '0010'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('work_stages',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('organization_id', sa.Integer(), nullable=False),
    sa.Column('project_id', sa.Integer(), nullable=False),
    sa.Column('name', sa.String(length=200), nullable=False),
    sa.Column('position', sa.Integer(), server_default='0', nullable=False),
    sa.Column('start_date', sa.Date(), nullable=True),
    sa.Column('end_date', sa.Date(), nullable=True),
    sa.Column('percent', sa.Integer(), server_default='0', nullable=False),
    sa.Column('note', sa.String(length=500), server_default='', nullable=False),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.ForeignKeyConstraint(['organization_id'], ['organizations.id'], ),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('work_stages', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_work_stages_organization_id'), ['organization_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_work_stages_project_id'), ['project_id'], unique=False)

    with op.batch_alter_table('projects', schema=None) as batch_op:
        batch_op.add_column(sa.Column('customer_token', sa.String(length=60), nullable=True))
        batch_op.create_unique_constraint('uq_projects_customer_token', ['customer_token'])


def downgrade() -> None:
    with op.batch_alter_table('projects', schema=None) as batch_op:
        batch_op.drop_constraint('uq_projects_customer_token', type_='unique')
        batch_op.drop_column('customer_token')

    with op.batch_alter_table('work_stages', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_work_stages_project_id'))
        batch_op.drop_index(batch_op.f('ix_work_stages_organization_id'))

    op.drop_table('work_stages')
