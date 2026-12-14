import pytest


@pytest.fixture(autouse=True)
def isolate_optional_hr_configuration(monkeypatch):
    # A host's provisioned user directory must never become a fixture for the regression suite.
    monkeypatch.delenv("HR_ACCOUNTS_FILE", raising=False)
    monkeypatch.delenv("HR_TEMPLATE_RETENTION_DAYS", raising=False)
