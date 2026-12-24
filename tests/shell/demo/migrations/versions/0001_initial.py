"""Every table at once. A real app's is generated and then frozen; this one can
follow the models, because nobody has a demo database to keep."""

from alembic import op
from demo.models import Base

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    Base.metadata.create_all(op.get_bind())


def downgrade() -> None:
    Base.metadata.drop_all(op.get_bind())
