"""The only file that talks to the database driver.

To move this pipeline to Snowflake later, you replace this file and adjust a few SQL dialect
points (ON CONFLICT becomes MERGE). The rest of the pipeline does not change.
"""
import logging

import psycopg2
import psycopg2.extras

log = logging.getLogger("sps")


class Warehouse:
    def __init__(self, url):
        self.url = url
        self.conn = None
        self._connect()

    def _connect(self):
        self.conn = psycopg2.connect(self.url, connect_timeout=15)
        self.conn.autocommit = True

    def _run(self, sql, params, fetch):
        for attempt in (1, 2):
            try:
                with self.conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                    cur.execute(sql, params)
                    return cur.fetchall() if fetch and cur.description else []
            except (psycopg2.OperationalError, psycopg2.InterfaceError) as exc:
                if attempt == 2:
                    raise
                log.warning("Database connection dropped (%s). Reconnecting once.", exc)
                self._connect()

    def query(self, sql, params=None):
        return self._run(sql, params, True)

    def execute(self, sql, params=None):
        self._run(sql, params, False)

    def close(self):
        if self.conn and not self.conn.closed:
            self.conn.close()
