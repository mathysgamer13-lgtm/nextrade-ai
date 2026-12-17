"""Plusieurs comptes, et mémoire de l'expérience.

Tout ce qui existe est attribué au compte 1, celui du propriétaire : portefeuille, positions, transactions, réglages,
favoris, notifications. Aucune ligne n'est supprimée.
"""
from alembic import op
import sqlalchemy as sa
from app.db import UTCDateTime

revision = '0002'
down_revision = '0001'
branch_labels = None
depends_on = None

PERSONAL = ('backtests', 'decisions', 'equity_snapshots', 'notifications', 'positions', 'push_subscriptions', 'trades')
NAMING = {"uq": "uq_%(table_name)s_%(column_0_name)s"}
UNIQUE = (('positions', 'symbol', 'uq_positions_user_symbol'), ('trades', 'client_order_id', 'uq_trades_user_order'))


def _postgres() -> bool:
    return op.get_bind().dialect.name == 'postgresql'


def _rls() -> None:
    if _postgres():
        for t in sa.inspect(op.get_bind()).get_table_names():
            op.execute(f'ALTER TABLE "{t}" ENABLE ROW LEVEL SECURITY')


def _swap_unique(table: str, old: list[str] | None, new: list[str], new_name: str, old_name: str | None = None) -> None:
    """Remplace une contrainte d'unicité, dont le nom dépend de la base."""
    if _postgres():
        for c in sa.inspect(op.get_bind()).get_unique_constraints(table):
            if c['column_names'] == old:
                op.drop_constraint(c['name'], table, type_='unique')
        op.create_unique_constraint(new_name, table, new)
    else:
        with op.batch_alter_table(table, naming_convention=NAMING) as b:
            b.drop_constraint(old_name or f'uq_{table}_{old[0]}', type_='unique')
            b.create_unique_constraint(new_name, new)


def _rebuild(table: str, columns: list[sa.Column], pk: list[str], extra: list, copy: str, where: str = '') -> None:
    """Change la clé primaire en recopiant la table, quelle que soit la base."""
    op.create_table(f'{table}_neuf', *columns, sa.PrimaryKeyConstraint(*pk), *extra)
    names = ', '.join(c.name for c in columns)
    op.execute(f'INSERT INTO {table}_neuf ({names}) SELECT {copy} FROM {table} {where}')
    op.drop_table(table)
    op.rename_table(f'{table}_neuf', table)


def upgrade() -> None:
    with op.batch_alter_table('users') as b:
        b.add_column(sa.Column('name', sa.String(80), server_default='', nullable=False))
        b.add_column(sa.Column('role', sa.String(10), server_default='owner', nullable=False))
        b.add_column(sa.Column('google_sub', sa.String(64), nullable=True))
        b.add_column(sa.Column('last_login_at', UTCDateTime(), nullable=True))
        b.create_unique_constraint('uq_users_google_sub', ['google_sub'])

    op.create_table('invitations', sa.Column('email', sa.String(254), nullable=False), sa.Column('created_at', UTCDateTime(), nullable=False),
                    sa.Column('used_at', UTCDateTime(), nullable=True), sa.PrimaryKeyConstraint('email'))

    with op.batch_alter_table('portfolio') as b:
        b.add_column(sa.Column('ai_enabled', sa.Boolean(), server_default=sa.false(), nullable=False))
        b.add_column(sa.Column('halted', sa.Boolean(), server_default=sa.false(), nullable=False))
        b.add_column(sa.Column('halt_reason', sa.String(300), server_default='', nullable=False))
        b.add_column(sa.Column('halted_at', UTCDateTime(), nullable=True))
    for c in ('ai_enabled', 'halted', 'halt_reason', 'halted_at'):
        op.execute(f'UPDATE portfolio SET {c} = (SELECT {c} FROM engine_state WHERE id = 1) WHERE id = 1 AND EXISTS (SELECT 1 FROM engine_state WHERE id = 1)')

    for t in PERSONAL:
        with op.batch_alter_table(t) as b:
            b.add_column(sa.Column('user_id', sa.Integer(), server_default='1', nullable=False))
            b.create_index(f'ix_{t}_user_id', ['user_id'])
    for t, col, name in UNIQUE:
        _swap_unique(t, [col], ['user_id', col], name)

    uid = lambda: sa.Column('user_id', sa.Integer(), server_default='1', nullable=False)  # noqa: E731
    _rebuild('settings', [uid(), sa.Column('key', sa.String(40), nullable=False), sa.Column('value', sa.JSON(), nullable=False)], ['user_id', 'key'], [], '1, key, value')
    _rebuild('favorites', [uid(), sa.Column('symbol', sa.String(32), nullable=False), sa.Column('created_at', UTCDateTime(), nullable=False)], ['user_id', 'symbol'],
             [sa.ForeignKeyConstraint(['symbol'], ['assets.symbol'], ondelete='CASCADE')], '1, symbol, created_at')

    with op.batch_alter_table('memory_events') as b:
        b.add_column(sa.Column('user_id', sa.Integer(), nullable=True))
        b.create_index('ix_memory_events_user_id', ['user_id'])
    # Les choix du propriétaire lui restent personnels ; l'apprentissage et les incidents sont communs.
    op.execute("UPDATE memory_events SET user_id = 1 WHERE kind = 'trade' OR title LIKE 'IA %' OR title LIKE 'Coupe-circuit%' OR title LIKE 'Réglages%' OR title LIKE 'Portefeuille%'")

    op.create_table(
        'experiences', sa.Column('id', sa.Integer(), nullable=False), sa.Column('symbol', sa.String(32), nullable=False), sa.Column('market', sa.String(16), nullable=False),
        sa.Column('grp', sa.String(12), nullable=False), sa.Column('strategy', sa.String(32), nullable=False), sa.Column('regime', sa.String(12), nullable=False),
        sa.Column('bar_ts', UTCDateTime(), nullable=False), sa.Column('source', sa.String(8), nullable=False), sa.Column('ret', sa.Float(), nullable=False),
        sa.Column('at', UTCDateTime(), nullable=False), sa.PrimaryKeyConstraint('id'), sa.UniqueConstraint('symbol', 'strategy', 'bar_ts', name='uq_experience_signal'))
    op.create_index('ix_experiences_at', 'experiences', ['at'])
    op.create_index('ix_experiences_grp', 'experiences', ['grp'])

    op.create_table(
        'lessons', sa.Column('id', sa.Integer(), nullable=False), sa.Column('trade_id', sa.Integer(), nullable=False), sa.Column('at', UTCDateTime(), nullable=False),
        sa.Column('symbol', sa.String(32), nullable=False), sa.Column('market', sa.String(16), nullable=False), sa.Column('grp', sa.String(12), nullable=False),
        sa.Column('strategy', sa.String(32), nullable=False), sa.Column('regime', sa.String(12), nullable=False), sa.Column('won', sa.Boolean(), nullable=False),
        sa.Column('pnl_eur', sa.Float(), nullable=False), sa.Column('ret', sa.Float(), nullable=False), sa.Column('best', sa.Float(), nullable=True),
        sa.Column('worst', sa.Float(), nullable=True), sa.Column('hours', sa.Float(), nullable=False), sa.Column('tag', sa.String(24), nullable=False),
        sa.Column('title', sa.String(200), nullable=False), sa.Column('detail', sa.Text(), nullable=False), sa.Column('action', sa.Text(), nullable=False),
        sa.Column('exit_price', sa.Float(), nullable=False), sa.Column('entry_price', sa.Float(), nullable=False), sa.Column('review_at', UTCDateTime(), nullable=True),
        sa.Column('after', sa.Float(), nullable=True), sa.Column('user_id', sa.Integer(), server_default='1', nullable=False),
        sa.PrimaryKeyConstraint('id'), sa.UniqueConstraint('trade_id', name='uq_lessons_trade'))
    for c in ('at', 'symbol', 'user_id'):
        op.create_index(f'ix_lessons_{c}', 'lessons', [c])
    _rls()


def downgrade() -> None:
    """Retour à un seul compte : seules les données du propriétaire sont gardées."""
    op.drop_table('lessons')
    op.drop_table('experiences')
    for c in ('ai_enabled', 'halted', 'halt_reason', 'halted_at'):
        op.execute(f'UPDATE engine_state SET {c} = (SELECT {c} FROM portfolio WHERE id = 1) WHERE EXISTS (SELECT 1 FROM portfolio WHERE id = 1)')
    op.execute('DELETE FROM memory_events WHERE user_id IS NOT NULL AND user_id <> 1')
    for t in PERSONAL:
        op.execute(f'DELETE FROM {t} WHERE user_id <> 1')
    op.execute('DELETE FROM portfolio WHERE id <> 1')
    op.execute('DELETE FROM user_sessions WHERE user_id <> 1')
    op.execute('DELETE FROM users WHERE id <> 1')
    _rebuild('favorites', [sa.Column('symbol', sa.String(32), nullable=False), sa.Column('created_at', UTCDateTime(), nullable=False)], ['symbol'],
             [sa.ForeignKeyConstraint(['symbol'], ['assets.symbol'], ondelete='CASCADE')], 'symbol, created_at', 'WHERE user_id = 1')
    _rebuild('settings', [sa.Column('key', sa.String(40), nullable=False), sa.Column('value', sa.JSON(), nullable=False)], ['key'], [], 'key, value', 'WHERE user_id = 1')
    for t, col, name in UNIQUE:
        _swap_unique(t, ['user_id', col], [col], f'uq_{t}_{col}', name)
    with op.batch_alter_table('memory_events') as b:
        b.drop_index('ix_memory_events_user_id')
        b.drop_column('user_id')
    for t in PERSONAL:
        with op.batch_alter_table(t) as b:
            b.drop_index(f'ix_{t}_user_id')
            b.drop_column('user_id')
    with op.batch_alter_table('portfolio') as b:
        for c in ('halted_at', 'halt_reason', 'halted', 'ai_enabled'):
            b.drop_column(c)
    op.drop_table('invitations')
    with op.batch_alter_table('users') as b:
        b.drop_constraint('uq_users_google_sub', type_='unique')
        for c in ('last_login_at', 'google_sub', 'role', 'name'):
            b.drop_column(c)
    _rls()
