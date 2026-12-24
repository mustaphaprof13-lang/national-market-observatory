import pytest
from pydantic import ValidationError

from app.api.routes.account_recovery import RecoveryEmailRequest


def test_recovery_email_request_normalizes_case_and_whitespace():
    request = RecoveryEmailRequest(email="  Example.User@Example.COM  ")
    assert request.email == "example.user@example.com"


@pytest.mark.parametrize("email", ["", "not-an-email", "user@localhost", "user @example.com"])
def test_recovery_email_request_rejects_invalid_addresses(email):
    with pytest.raises(ValidationError):
        RecoveryEmailRequest(email=email)


def test_recovery_email_request_rejects_unexpected_fields():
    with pytest.raises(ValidationError):
        RecoveryEmailRequest(email="user@example.com", extra="unexpected")
