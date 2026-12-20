"""Shared fixtures."""

import pytest


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    """Allow Home Assistant to load the custom integration under test."""
    yield


@pytest.fixture(autouse=True)
def allow_local_sockets(socket_enabled):
    """The tests talk to a fake printer on 127.0.0.1, so real sockets are needed."""
    yield
