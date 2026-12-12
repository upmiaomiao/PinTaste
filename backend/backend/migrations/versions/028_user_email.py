"""PinTaste standalone accounts: an email login for each work account (op218)."""
from alembic import op
import sqlalchemy as sa

revision = '028_user_email'
down_revision = '027_user_profiles'
branch_labels = None
depends_on = None

INDEX = 'ix_users_email'


def upgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if 'email' not in {column['name'] for column in inspector.get_columns('users')}:
        op.add_column('users', sa.Column('email', sa.String(254), nullable=True))
    if INDEX not in {index['name'] for index in inspector.get_indexes('users')}:
        # Unique on the stored lower-case value; NULL (platform shadow accounts) is allowed many times.
        op.create_index(INDEX, 'users', ['email'], unique=True)


def downgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if INDEX in {index['name'] for index in inspector.get_indexes('users')}:
        op.drop_index(INDEX, table_name='users')
    if 'email' in {column['name'] for column in inspector.get_columns('users')}:
        op.drop_column('users', 'email')
