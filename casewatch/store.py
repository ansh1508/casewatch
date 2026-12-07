"""Watchlists: DynamoDB for Lambda (no state between calls), a JSON file for running on your own computer."""
import json
import os
from datetime import datetime, timezone
from pathlib import Path


class DynamoStore:
    def __init__(self, table=None):
        import boto3

        self.table = boto3.resource("dynamodb").Table(table or os.environ["TABLE_NAME"])

    def add(self, cnr, ref=None):
        # Keep last_state if the case is already watched.
        expr, values = "SET added_at = if_not_exists(added_at, :t)", {":t": _now()}
        if ref:
            expr, values[":r"] = expr + ", #ref = :r", ref
        self.table.update_item(
            Key={"cnr": cnr}, UpdateExpression=expr, ExpressionAttributeValues=values,
            **({"ExpressionAttributeNames": {"#ref": "ref"}} if ref else {}),
        )

    def remove(self, cnr):
        self.table.delete_item(Key={"cnr": cnr})  # no-op if not watched

    def all(self):
        kwargs = {}
        while True:
            page = self.table.scan(**kwargs)
            for item in page["Items"]:
                if "last_state" in item:
                    item["last_state"] = json.loads(item["last_state"])
                yield item
            if "LastEvaluatedKey" not in page:
                return
            kwargs["ExclusiveStartKey"] = page["LastEvaluatedKey"]

    def save_state(self, cnr, state):
        self.table.update_item(
            Key={"cnr": cnr},
            UpdateExpression="SET last_state = :s, checked_at = :t",
            ExpressionAttributeValues={":s": json.dumps(state, sort_keys=True), ":t": _now()},
        )

    def set_reminded(self, cnr, hearing_date):
        self.table.update_item(Key={"cnr": cnr}, UpdateExpression="SET reminded = :d",
                               ExpressionAttributeValues={":d": hearing_date})


class FileStore:
    """Same interface as DynamoStore, in one JSON file. It holds case details with names: keep it out of git."""

    def __init__(self, path=None):
        self.path = Path(path or os.environ.get("CASEWATCH_WATCHLIST") or Path.home() / ".casewatch" / "watchlist.json")

    def _read(self):
        return json.loads(self.path.read_text(encoding="utf-8")) if self.path.exists() else {}

    def _write(self, data):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, self.path)  # a crash mid-write never leaves half a file

    def _set(self, cnr, **fields):
        data = self._read()
        if cnr in data:  # removed while a check was running: don't bring it back
            data[cnr].update(fields)
            self._write(data)

    def add(self, cnr, ref=None):
        data = self._read()
        item = data.setdefault(cnr, {"cnr": cnr, "added_at": _now()})
        if ref:
            item["ref"] = ref
        self._write(data)

    def remove(self, cnr):
        data = self._read()
        if data.pop(cnr, None):
            self._write(data)
            return True
        return False

    def all(self):
        return list(self._read().values())

    def save_state(self, cnr, state):
        self._set(cnr, last_state=state, checked_at=_now())

    def set_reminded(self, cnr, hearing_date):
        self._set(cnr, reminded=hearing_date)


def _now():
    return datetime.now(timezone.utc).isoformat()
