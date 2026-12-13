import os
import sys
from pathlib import Path

import boto3
import pytest
from moto import mock_aws

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from peaje.api import App  # noqa: E402
from peaje.crypto import PlainCryptoForTests  # noqa: E402
from peaje.pey import MockPey  # noqa: E402
from peaje.service import Service, Settings  # noqa: E402
from peaje.store import Store  # noqa: E402

os.environ.setdefault("AWS_DEFAULT_REGION", "us-east-2")
os.environ.setdefault("AWS_ACCESS_KEY_ID", "testing")
os.environ.setdefault("AWS_SECRET_ACCESS_KEY", "testing")


def create_table(client, name="peaje402"):
    client.create_table(TableName=name, BillingMode="PAY_PER_REQUEST",
                        AttributeDefinitions=[{"AttributeName": "pk", "AttributeType": "S"},
                                              {"AttributeName": "sk", "AttributeType": "S"}],
                        KeySchema=[{"AttributeName": "pk", "KeyType": "HASH"},
                                   {"AttributeName": "sk", "KeyType": "RANGE"}])


@pytest.fixture
def ddb():
    with mock_aws():
        client = boto3.client("dynamodb", region_name="us-east-2")
        create_table(client)
        yield client


@pytest.fixture
def settings():
    return Settings(public_url="https://api.test", environment="simulation", allow_open_registration=True)


@pytest.fixture
def service(ddb, settings):
    MockPey.reset()
    return Service(Store("peaje402", ddb), MockPey(), PlainCryptoForTests(), settings)


@pytest.fixture
def app(service):
    return App(service)
