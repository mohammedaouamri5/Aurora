import datetime
import uuid

from sqlalchemy import DateTime, ForeignKeyConstraint, Index, LargeBinary, PrimaryKeyConstraint, String, Text, UniqueConstraint, Uuid, text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

class Base(DeclarativeBase):
    pass


class Assistants(Base):
    __tablename__ = 'assistants'
    __table_args__ = (
        PrimaryKeyConstraint('assistant_id', name='assistants_pkey'),
    )

    assistant_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, server_default=text('uuid_generate_v4()'))
    assistant_name: Mapped[str] = mapped_column(String(20), nullable=False)
    system_prompt: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, server_default=text('now()'))
    updated_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, server_default=text('now()'))

    conversations: Mapped[list['Conversations']] = relationship('Conversations', back_populates='assistant')


class Users(Base):
    __tablename__ = 'users'
    __table_args__ = (
        PrimaryKeyConstraint('user_id', name='users_pkey'),
        UniqueConstraint('email', name='users_email_key')
    )

    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, server_default=text('uuid_generate_v4()'))
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    email: Mapped[str] = mapped_column(String(255), nullable=False)
    password: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, server_default=text('now()'))
    updated_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, server_default=text('now()'))

    conversations: Mapped[list['Conversations']] = relationship('Conversations', back_populates='user')
    files: Mapped[list['Files']] = relationship('Files', back_populates='owner')


class Conversations(Base):
    __tablename__ = 'conversations'
    __table_args__ = (
        ForeignKeyConstraint(['assistant_id'], ['assistants.assistant_id'], name='conversations_assistant_id_fkey'),
        ForeignKeyConstraint(['user_id'], ['users.user_id'], ondelete='CASCADE', name='conversations_user_id_fkey'),
        PrimaryKeyConstraint('conversation_id', name='conversations_pkey'),
        Index('idx_conversations_created_at', 'created_at'),
        Index('idx_conversations_user_created', 'user_id', 'created_at'),
        Index('idx_conversations_user_id', 'user_id')
    )

    conversation_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, server_default=text('uuid_generate_v4()'))
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, server_default=text('now()'))
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    assistant_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False, server_default=text("'New Chat'::character varying"))
    updated_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, server_default=text('now()'))

    assistant: Mapped['Assistants'] = relationship('Assistants', back_populates='conversations')
    user: Mapped['Users'] = relationship('Users', back_populates='conversations')


class Files(Base):
    __tablename__ = 'files'
    __table_args__ = (
        ForeignKeyConstraint(['owner_id'], ['users.user_id'], ondelete='CASCADE', name='files_owner_id_fkey'),
        PrimaryKeyConstraint('file_id', name='files_pkey'),
        Index('idx_files_owner_id', 'owner_id')
    )

    file_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, server_default=text('uuid_generate_v4()'))
    owner_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    file_name: Mapped[str] = mapped_column(String(255), nullable=False)
    metadata_: Mapped[str] = mapped_column('metadata', Text, nullable=False, server_default=text("''::text"))
    created_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, server_default=text('now()'))
    updated_at: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False, server_default=text('now()'))

    owner: Mapped['Users'] = relationship('Users', back_populates='files')
