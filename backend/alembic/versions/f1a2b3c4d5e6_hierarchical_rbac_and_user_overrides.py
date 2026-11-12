"""Hierarchical RBAC (role.parent) + per-actor permission overrides; drop user_role

Revision ID: f1a2b3c4d5e6
Revises: e7d9c483584f
Create Date: 2026-09-12

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'f1a2b3c4d5e6'
down_revision: Union[str, Sequence[str], None] = 'e7d9c483584f'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Single role per user + inheritance replaces the many-to-many.
    op.drop_table('user_role')

    # Hierarchical RBAC: self-referential parent for role inheritance.
    op.add_column('roles', sa.Column('parent_id', sa.Integer(), nullable=True))
    op.create_foreign_key('fk_roles_parent_id', 'roles', 'roles', ['parent_id'], ['id'])

    # Fine-grained per-actor override: allow=True grants, allow=False denies.
    op.create_table('user_permission',
    sa.Column('user_id', sa.Integer(), nullable=False),
    sa.Column('permission_id', sa.Integer(), nullable=False),
    sa.Column('allow', sa.Boolean(), nullable=False, server_default=sa.true()),
    sa.ForeignKeyConstraint(['permission_id'], ['permissions.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('user_id', 'permission_id')
    )


def downgrade() -> None:
    op.drop_table('user_permission')
    op.drop_constraint('fk_roles_parent_id', 'roles', type_='foreignkey')
    op.drop_column('roles', 'parent_id')
    op.create_table('user_role',
    sa.Column('user_id', sa.Integer(), nullable=False),
    sa.Column('role_id', sa.Integer(), nullable=False),
    sa.ForeignKeyConstraint(['role_id'], ['roles.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('user_id', 'role_id')
    )
