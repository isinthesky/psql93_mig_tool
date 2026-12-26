from types import SimpleNamespace

import psycopg
import pytest

from tests.database.fake_pg import FakePgConnection
from tools.bench import inspect_partitions


@pytest.mark.unit
def test_probes_continue_after_a_table_is_inaccessible(monkeypatch, capsys, sample_profile_data):
    def respond(query, _params):
        if "partition_table_info" in query:
            return [
                ("blocked", 3, 4, 0, 0),
                ("normal", 2, 3, 1, 8192),
                ('Mixed "Name"', 1, 2, 0, 0),
            ]
        if "blocked" in query:
            raise psycopg.errors.InsufficientPrivilege("access denied")
        if "normal" in query:
            return [(1,)]
        if '"public"."Mixed ""Name"""' in query:
            return []
        raise AssertionError(query)

    conn = FakePgConnection(respond)

    def connect(*, autocommit=False, **_kwargs):
        conn.autocommit = autocommit
        return conn

    profile = SimpleNamespace(**sample_profile_data)
    monkeypatch.setattr(inspect_partitions, "load_profile_bms93_to_bms30", lambda: profile)
    monkeypatch.setattr(psycopg, "connect", connect)
    monkeypatch.setenv("PROBE", "3")
    monkeypatch.setenv("LIMIT", "3")

    inspect_partitions.main()

    output = capsys.readouterr().out
    assert "blocked: ERROR access denied" in output
    assert "normal: has_any=True" in output
    assert 'Mixed "Name": has_any=False' in output
    assert conn.closed
