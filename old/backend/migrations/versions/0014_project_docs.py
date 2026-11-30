"""project documentation with visa chain

Revision ID: 0014
Revises: 0013
"""
from alembic import op
import sqlalchemy as sa


revision = '0014'
down_revision = '0013'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('project_docs',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('organization_id', sa.Integer(), nullable=False),
    sa.Column('project_id', sa.Integer(), nullable=False),
    sa.Column('title', sa.String(length=300), nullable=False),
    sa.Column('section', sa.String(length=60), server_default='', nullable=False),
    sa.Column('filename', sa.String(length=300), nullable=False),
    sa.Column('path', sa.String(length=400), nullable=False),
    sa.Column('size', sa.Integer(), nullable=False),
    sa.Column('version', sa.Integer(), server_default='1', nullable=False),
    sa.Column('status', sa.String(length=12), server_default='on_review', nullable=False),
    sa.Column('released_at', sa.DateTime(), nullable=True),
    sa.Column('released_by', sa.String(length=120), server_default='', nullable=False),
    sa.Column('created_by', sa.String(length=120), server_default='', nullable=False),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.ForeignKeyConstraint(['organization_id'], ['organizations.id'], ),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('project_docs', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_project_docs_organization_id'), ['organization_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_project_docs_project_id'), ['project_id'], unique=False)

    op.create_table('doc_visas',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('organization_id', sa.Integer(), nullable=False),
    sa.Column('doc_id', sa.Integer(), nullable=False),
    sa.Column('version', sa.Integer(), server_default='1', nullable=False),
    sa.Column('position', sa.Integer(), server_default='0', nullable=False),
    sa.Column('label', sa.String(length=120), nullable=False),
    sa.Column('side', sa.String(length=10), server_default='staff', nullable=False),
    sa.Column('user_id', sa.Integer(), nullable=True),
    sa.Column('decision', sa.String(length=10), server_default='pending', nullable=False),
    sa.Column('comment', sa.String(length=1000), server_default='', nullable=False),
    sa.Column('decided_by', sa.String(length=120), server_default='', nullable=False),
    sa.Column('decided_at', sa.DateTime(), nullable=True),
    sa.ForeignKeyConstraint(['doc_id'], ['project_docs.id'], ),
    sa.ForeignKeyConstraint(['organization_id'], ['organizations.id'], ),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('doc_visas', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_doc_visas_doc_id'), ['doc_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_doc_visas_organization_id'), ['organization_id'], unique=False)


def downgrade() -> None:
    with op.batch_alter_table('doc_visas', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_doc_visas_organization_id'))
        batch_op.drop_index(batch_op.f('ix_doc_visas_doc_id'))

    op.drop_table('doc_visas')
    with op.batch_alter_table('project_docs', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_project_docs_project_id'))
        batch_op.drop_index(batch_op.f('ix_project_docs_organization_id'))

    op.drop_table('project_docs')
