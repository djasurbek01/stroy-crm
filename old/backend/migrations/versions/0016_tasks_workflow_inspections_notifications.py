"""task workflow, stage dependencies and acceptance, inspections, in-app notifications

Revision ID: 0016
Revises: 0015
"""
from alembic import op
import sqlalchemy as sa


revision = '0016'
down_revision = '0015'
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table('site_tasks', schema=None) as batch_op:
        batch_op.add_column(sa.Column('status', sa.String(length=18), server_default='new', nullable=False))
        batch_op.add_column(sa.Column('priority', sa.String(length=8), server_default='normal', nullable=False))
        batch_op.add_column(sa.Column('assignee_id', sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column('start_date', sa.Date(), nullable=True))
        batch_op.add_column(sa.Column('reason', sa.String(length=300), server_default='', nullable=False))
        batch_op.add_column(sa.Column('requires_review', sa.Boolean(), server_default='0', nullable=False))
        batch_op.add_column(sa.Column('stage_id', sa.Integer(), nullable=True))
        batch_op.create_foreign_key('fk_site_tasks_assignee', 'users', ['assignee_id'], ['id'])
        batch_op.create_foreign_key('fk_site_tasks_stage', 'work_stages', ['stage_id'], ['id'])

    with op.batch_alter_table('work_stages', schema=None) as batch_op:
        batch_op.add_column(sa.Column('depends_on_id', sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column('delay_reason', sa.String(length=300), server_default='', nullable=False))
        batch_op.add_column(sa.Column('accepted_at', sa.DateTime(), nullable=True))
        batch_op.add_column(sa.Column('responsible_id', sa.Integer(), nullable=True))
        batch_op.create_foreign_key('fk_work_stages_depends', 'work_stages', ['depends_on_id'], ['id'])
        batch_op.create_foreign_key('fk_work_stages_responsible', 'users', ['responsible_id'], ['id'])

    op.create_table('notifications',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('organization_id', sa.Integer(), nullable=False),
    sa.Column('user_id', sa.Integer(), nullable=False),
    sa.Column('project_id', sa.Integer(), nullable=True),
    sa.Column('text', sa.String(length=300), nullable=False),
    sa.Column('link', sa.String(length=200), server_default='', nullable=False),
    sa.Column('dedupe_key', sa.String(length=120), nullable=True),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.Column('read_at', sa.DateTime(), nullable=True),
    sa.ForeignKeyConstraint(['organization_id'], ['organizations.id'], ),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], ),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('user_id', 'dedupe_key', name='uq_notification_user_dedupe')
    )
    with op.batch_alter_table('notifications', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_notifications_created_at'), ['created_at'], unique=False)
        batch_op.create_index(batch_op.f('ix_notifications_organization_id'), ['organization_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_notifications_user_id'), ['user_id'], unique=False)

    op.create_table('inspections',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('organization_id', sa.Integer(), nullable=False),
    sa.Column('project_id', sa.Integer(), nullable=False),
    sa.Column('stage_id', sa.Integer(), nullable=False),
    sa.Column('status', sa.String(length=10), server_default='requested', nullable=False),
    sa.Column('requested_by', sa.String(length=120), server_default='', nullable=False),
    sa.Column('inspector', sa.String(length=120), server_default='', nullable=False),
    sa.Column('scheduled_date', sa.Date(), nullable=True),
    sa.Column('inspected_at', sa.DateTime(), nullable=True),
    sa.Column('notes', sa.String(length=1000), server_default='', nullable=False),
    sa.Column('fix_by', sa.Date(), nullable=True),
    sa.Column('previous_id', sa.Integer(), nullable=True),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.ForeignKeyConstraint(['organization_id'], ['organizations.id'], ),
    sa.ForeignKeyConstraint(['previous_id'], ['inspections.id'], ),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], ),
    sa.ForeignKeyConstraint(['stage_id'], ['work_stages.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('inspections', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_inspections_organization_id'), ['organization_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_inspections_project_id'), ['project_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_inspections_stage_id'), ['stage_id'], unique=False)

    op.create_table('inspection_remarks',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('organization_id', sa.Integer(), nullable=False),
    sa.Column('inspection_id', sa.Integer(), nullable=False),
    sa.Column('text', sa.String(length=500), nullable=False),
    sa.Column('report_id', sa.Integer(), nullable=True),
    sa.Column('task_id', sa.Integer(), nullable=True),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.ForeignKeyConstraint(['inspection_id'], ['inspections.id'], ),
    sa.ForeignKeyConstraint(['organization_id'], ['organizations.id'], ),
    sa.ForeignKeyConstraint(['report_id'], ['site_reports.id'], ),
    sa.ForeignKeyConstraint(['task_id'], ['site_tasks.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('inspection_remarks', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_inspection_remarks_inspection_id'), ['inspection_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_inspection_remarks_organization_id'), ['organization_id'], unique=False)


def downgrade() -> None:
    op.drop_table('inspection_remarks')
    op.drop_table('inspections')
    op.drop_table('notifications')
    with op.batch_alter_table('work_stages', schema=None) as batch_op:
        batch_op.drop_constraint('fk_work_stages_responsible', type_='foreignkey')
        batch_op.drop_constraint('fk_work_stages_depends', type_='foreignkey')
        batch_op.drop_column('responsible_id')
        batch_op.drop_column('accepted_at')
        batch_op.drop_column('delay_reason')
        batch_op.drop_column('depends_on_id')
    with op.batch_alter_table('site_tasks', schema=None) as batch_op:
        batch_op.drop_constraint('fk_site_tasks_stage', type_='foreignkey')
        batch_op.drop_constraint('fk_site_tasks_assignee', type_='foreignkey')
        batch_op.drop_column('stage_id')
        batch_op.drop_column('requires_review')
        batch_op.drop_column('reason')
        batch_op.drop_column('start_date')
        batch_op.drop_column('assignee_id')
        batch_op.drop_column('priority')
        batch_op.drop_column('status')
