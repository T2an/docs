"""Tests for the entitlements backends."""

from django.test import override_settings

import pytest
import responses
from responses import matchers

from core import factories
from core.entitlements import EntitlementsUnavailableError, get_entitlements_backend
from core.entitlements.backends.deploycenter import DeployCenterEntitlementsBackend
from core.entitlements.backends.local import LocalEntitlementsBackend

pytestmark = pytest.mark.django_db

ENTITLEMENTS_URL = "https://deploycenter.example.com/api/v1.0/entitlements/"
SIRET = "99999999999999"


@pytest.fixture(name="backend")
def fixture_backend():
    """A DeployCenter backend sending the siret claim."""
    return DeployCenterEntitlementsBackend(
        base_url=ENTITLEMENTS_URL,
        service_id=3,
        api_key="test-key",
        oidc_claims=["siret"],
    )


def test_entitlements_factory():
    """The factory builds the configured backend with its parameters."""
    get_entitlements_backend.cache_clear()
    try:
        with override_settings(
            ENTITLEMENTS_BACKEND=(
                "core.entitlements.backends.deploycenter."
                "DeployCenterEntitlementsBackend"
            ),
            ENTITLEMENTS_BACKEND_PARAMETERS={
                "base_url": ENTITLEMENTS_URL,
                "service_id": 3,
                "api_key": "test-key",
            },
        ):
            backend = get_entitlements_backend()
    finally:
        get_entitlements_backend.cache_clear()

    assert isinstance(backend, DeployCenterEntitlementsBackend)
    assert backend.service_id == 3


def test_entitlements_local():
    """The local backend, the default, lets every user in."""
    user = factories.UserFactory()

    assert LocalEntitlementsBackend().can_access(user) == {"result": True}


@responses.activate
@pytest.mark.parametrize("can_access", [True, False])
def test_entitlements_deploycenter_can_access(backend, can_access):
    """The answer of DeployCenter decides, for the email and claims of the user."""
    user = factories.UserFactory(email="agent@example.com", claims={"siret": SIRET})
    responses.get(
        ENTITLEMENTS_URL,
        match=[
            matchers.query_param_matcher(
                {
                    "account_type": "user",
                    "account_email": "agent@example.com",
                    "service_id": "3",
                    "siret": SIRET,
                }
            ),
            matchers.header_matcher({"X-Service-Auth": "Bearer test-key"}),
        ],
        json={"entitlements": {"can_access": can_access}},
    )

    assert backend.can_access(user) == {"result": can_access}


@responses.activate
def test_entitlements_deploycenter_missing_claim(backend):
    """A claim the user does not have is not sent."""
    user = factories.UserFactory(email="agent@example.com", claims={})
    responses.get(
        ENTITLEMENTS_URL,
        match=[
            matchers.query_param_matcher(
                {
                    "account_type": "user",
                    "account_email": "agent@example.com",
                    "service_id": "3",
                }
            )
        ],
        json={"entitlements": {"can_access": False}},
    )

    assert backend.can_access(user) == {"result": False}


@responses.activate
def test_entitlements_deploycenter_no_entitlements(backend):
    """An answer without entitlements gives no access."""
    user = factories.UserFactory(claims={"siret": SIRET})
    responses.get(ENTITLEMENTS_URL, json={})

    assert backend.can_access(user) == {"result": False}


@responses.activate
@pytest.mark.parametrize(
    "kwargs",
    [{"status": 400, "json": {}}, {"status": 500}, {"body": "not json"}],
)
def test_entitlements_deploycenter_unavailable(backend, kwargs):
    """An error or an unreadable answer makes the entitlements unavailable."""
    user = factories.UserFactory(claims={"siret": SIRET})
    responses.get(ENTITLEMENTS_URL, **kwargs)

    with pytest.raises(EntitlementsUnavailableError):
        backend.can_access(user)


@responses.activate
@pytest.mark.parametrize(
    "body",
    [
        "[]",
        '"ok"',
        '{"entitlements": null}',
        '{"entitlements": {"can_access": "false"}}',
    ],
)
def test_entitlements_deploycenter_unexpected_answer(backend, body):
    """Only an explicit can_access set to true gives access."""
    user = factories.UserFactory(claims={"siret": SIRET})
    responses.get(ENTITLEMENTS_URL, body=body, content_type="application/json")

    assert backend.can_access(user) == {"result": False}
