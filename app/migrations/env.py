"""Environnement d'exécution Alembic de Xeer AI."""
from alembic import context
from sqlalchemy import create_engine, pool, text

from app.migrate import sqlalchemy_url

# Verrou consultatif PostgreSQL : deux instances qui démarrent en même temps
# (révision candidate + instance en place qui redémarre) n'appliquent pas la
# même migration deux fois. Valeur arbitraire mais fixe, propre à Xeer AI.
_PG_LOCK_KEY = 0x58454552  # « XEER »

config = context.config
# Ligne de commande : journalisation décrite dans alembic.ini. Dans l'application,
# aucun fichier n'est fourni et la journalisation JSON existante est conservée.
if config.config_file_name:
    from logging.config import fileConfig

    fileConfig(config.config_file_name, disable_existing_loggers=False)
url = config.get_main_option("sqlalchemy.url") or sqlalchemy_url()


def run_migrations_offline() -> None:
    """`alembic upgrade head --sql` : produit le SQL sans se connecter."""
    context.configure(url=url, target_metadata=None, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    engine = create_engine(url, poolclass=pool.NullPool)
    with engine.connect() as connection:
        is_pg = connection.dialect.name == "postgresql"
        if is_pg:
            # Verrou de session : il survit au commit qui suit.
            connection.execute(text("SELECT pg_advisory_lock(:k)"), {"k": _PG_LOCK_KEY})
            # Un ALTER TABLE attend un verrou exclusif : s'il ne l'obtient pas
            # vite, mieux vaut échouer (la révision candidate ne démarre pas et
            # le trafic reste sur l'ancienne) que bloquer les requêtes de prod
            # en file derrière lui.
            connection.execute(text("SET lock_timeout = '10s'"))
            connection.commit()
        try:
            context.configure(
                connection=connection,
                target_metadata=None,
                # Une transaction par révision : un échec n'annule que la
                # révision fautive, les précédentes restent appliquées.
                transaction_per_migration=True,
            )
            with context.begin_transaction():
                context.run_migrations()
            connection.commit()
        finally:
            if is_pg:
                connection.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": _PG_LOCK_KEY})
                connection.commit()
    engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
