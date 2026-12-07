"""Secrets Manager loading + a log filter that blanks any loaded secret value."""
import functools
import json
import logging

_values = set()


class Redact(logging.Filter):
    def filter(self, record):
        msg = record.getMessage()
        for v in _values:
            msg = msg.replace(v, "***")
        record.msg, record.args = msg, ()
        return True


def setup_logging():
    root = logging.getLogger()
    if not root.handlers:
        logging.basicConfig()
    root.setLevel(logging.INFO)
    for h in root.handlers:  # handler filters also see records from child loggers
        if not any(isinstance(f, Redact) for f in h.filters):
            h.addFilter(Redact())


def register(secret: dict):
    _values.update(str(v) for v in secret.values() if len(str(v)) >= 4)


@functools.lru_cache(maxsize=None)  # one fetch per cold start
def load(name: str) -> dict:
    import boto3

    secret = json.loads(boto3.client("secretsmanager").get_secret_value(SecretId=name)["SecretString"])
    register(secret)
    return secret
