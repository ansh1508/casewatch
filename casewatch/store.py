"""Watchlist in DynamoDB. Lambda keeps no state between calls, so everything lives here."""
import json
import os
from datetime import datetime, timezone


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


def _now():
    return datetime.now(timezone.utc).isoformat()
