"""Store a character's currently selected 3D model and player visibility."""

import sqlalchemy as sa

from sw_bot.database.base import DeclarativeBase
from sw_bot.database.models._shared import SCHEMA_AUTH, SCHEMA_CORE


class CharacterModel(DeclarativeBase):  # pylint: disable=too-few-public-methods
    """Keep one private GLB per character, independently of the image gallery."""

    __tablename__ = "character_models"
    __table_args__ = (
        sa.CheckConstraint("byte_size BETWEEN 1 AND 83886080", name="character_models_size_valid"),
        sa.CheckConstraint("revision > 0", name="character_models_revision_positive"),
        {"schema": SCHEMA_CORE},
    )

    character_id = sa.Column(
        sa.BigInteger,
        sa.ForeignKey(f"{SCHEMA_CORE}.characters.character_id", ondelete="CASCADE"),
        primary_key=True,
    )
    storage_key = sa.Column(sa.String(32), nullable=False, unique=True)
    sha256 = sa.Column(sa.String(64), nullable=False)
    byte_size = sa.Column(sa.Integer, nullable=False)
    file_name = sa.Column(sa.String(255), nullable=False)
    enabled = sa.Column(sa.Boolean, nullable=False)
    revision = sa.Column(sa.Integer, nullable=False)


class CharacterModelUpload(DeclarativeBase):  # pylint: disable=too-few-public-methods
    """Keep one resumable upload per administrator."""

    __tablename__ = "character_model_uploads"
    __table_args__ = {"schema": SCHEMA_CORE}

    user_id = sa.Column(
        sa.BigInteger, sa.ForeignKey(f"{SCHEMA_AUTH}.telegram_users.user_id", ondelete="CASCADE"), primary_key=True
    )
    character_id = sa.Column(
        sa.BigInteger, sa.ForeignKey(f"{SCHEMA_CORE}.characters.character_id", ondelete="CASCADE"), nullable=False
    )
    upload_id = sa.Column(sa.String(36), nullable=False)
    file_name = sa.Column(sa.String(255), nullable=False)
    byte_size = sa.Column(sa.Integer, nullable=False)
    revision = sa.Column(sa.Integer, nullable=False)
    next_part = sa.Column(sa.Integer, nullable=False)
    completed = sa.Column(sa.Boolean, nullable=False)
    updated_at = sa.Column(sa.DateTime(timezone=True), nullable=False)


class CharacterModelUploadPart(DeclarativeBase):  # pylint: disable=too-few-public-methods
    """Stage bounded raw parts until every byte can be validated as a GLB."""

    __tablename__ = "character_model_upload_parts"
    __table_args__ = (
        sa.CheckConstraint("length(content) BETWEEN 1 AND 1048576", name="character_model_upload_parts_size_valid"),
        {"schema": SCHEMA_CORE},
    )

    user_id = sa.Column(
        sa.BigInteger,
        sa.ForeignKey(f"{SCHEMA_CORE}.character_model_uploads.user_id", ondelete="CASCADE"),
        primary_key=True,
    )
    part_index = sa.Column(sa.Integer, primary_key=True)
    content = sa.Column(sa.LargeBinary, nullable=False)
