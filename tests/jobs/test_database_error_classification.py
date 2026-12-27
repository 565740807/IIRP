import asyncio
import json
from types import SimpleNamespace

import pytest
from iirp.api.app import db_error
from iirp.db import busy_statement
from sqlalchemy.exc import OperationalError

from tests.zh import zh


def test_statement_timeout_does_not_claim_database_connection_is_lost():
    response = asyncio.run(db_error(None, OperationalError("redacted", {}, SimpleNamespace(sqlstate="57014"))))
    assert response.status_code == 503
    assert response.headers["retry-after"] == "3"
    message = json.loads(response.body)
    assert message["code"] == "database_timeout"
    assert "响应超时" in zh(message["detail"])
    assert "恢复连接" not in zh(message["detail"])


@pytest.mark.parametrize("sqlstate,line", [
    ("55P03", "55P03 SELECT request_scope"),
    # These keep their traceback: the call site and deadlock DETAIL locate the cause.
    ("57014", None), ("40P01", None), ("40001", None), ("23505", None),
])
def test_only_a_lock_timeout_is_one_line(sqlstate, line):
    statement = "SELECT request_scope.id FROM request_scope WHERE id = %(id)s FOR UPDATE"
    error = OperationalError(statement, {}, SimpleNamespace(sqlstate=sqlstate))
    assert busy_statement(error) == line
