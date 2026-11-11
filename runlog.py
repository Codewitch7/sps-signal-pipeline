"""Stage level run logging. Wrap any stage in StageRun and it is timed, counted, logged and alerted."""
import json
import traceback

from alerting import send_alert


class StageRun:
    def __init__(self, wh, run_id, stage):
        self.wh = wh
        self.run_id = str(run_id)
        self.stage = stage
        self.counts = {}
        self.partial = False
        self.row_id = None

    def add(self, key, n=1):
        self.counts[key] = self.counts.get(key, 0) + n

    def mark_partial(self):
        self.partial = True

    def __enter__(self):
        rows = self.wh.query(
            "insert into sps.run_log (run_id, stage, status) values (%s, %s, 'running') returning id",
            (self.run_id, self.stage),
        )
        self.row_id = rows[0]["id"]
        return self

    def __exit__(self, exc_type, exc, tb):
        if exc_type is None:
            status, error = ("partial" if self.partial else "success"), None
        else:
            status = "failed"
            error = "".join(traceback.format_exception_only(exc_type, exc)).strip()
        self.wh.execute(
            "update sps.run_log set status = %s, finished_at = now(), counts = %s, error = %s where id = %s",
            (status, json.dumps(self.counts), error, self.row_id),
        )
        if status == "failed":
            send_alert(f"stage '{self.stage}' failed: {error}")
        elif status == "partial":
            send_alert(f"stage '{self.stage}' finished with failures {self.counts}. Check sps.dead_letter.", level="warn")
        return False
