"""The engine must survive a database that drops idle connections (Neon and other managed hosts do)."""
from backend.database import engine


def test_the_engine_checks_a_pooled_connection_before_handing_it_out():
    # Neon suspends its compute after a few idle minutes and closes every connection. The pool still
    # holds those dead connections, so without pool_pre_ping the first request after a quiet period
    # is a 500 and only the next one works.
    assert engine.pool._pre_ping is True
