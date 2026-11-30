"""photo and video reports per stage

Revision ID: 0013
Revises: 0012
"""
from alembic import op
import sqlalchemy as sa


revision = '0013'
down_revision = '0012'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('site_reports',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('organization_id', sa.Integer(), nullable=False),
    sa.Column('project_id', sa.Integer(), nullable=False),
    sa.Column('stage_id', sa.Integer(), nullable=True),
    sa.Column('kind', sa.String(length=10), nullable=False),
    sa.Column('path', sa.String(length=300), nullable=False),
    sa.Column('mime', sa.String(length=60), nullable=False),
    sa.Column('size', sa.Integer(), nullable=False),
    sa.Column('caption', sa.String(length=300), server_default='', nullable=False),
    sa.Column('author', sa.String(length=120), server_default='', nullable=False),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.ForeignKeyConstraint(['organization_id'], ['organizations.id'], ),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], ),
    sa.ForeignKeyConstraint(['stage_id'], ['work_stages.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('site_reports', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_site_reports_organization_id'), ['organization_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_site_reports_project_id'), ['project_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_site_reports_stage_id'), ['stage_id'], unique=False)


def downgrade() -> None:
    with op.batch_alter_table('site_reports', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_site_reports_stage_id'))
        batch_op.drop_index(batch_op.f('ix_site_reports_project_id'))
        batch_op.drop_index(batch_op.f('ix_site_reports_organization_id'))

    op.drop_table('site_reports')
