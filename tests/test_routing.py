import pytest

from credit_scoring.serving.routing import ABRouter


def test_share_bounds():
    assert ABRouter(0.0).choose("any") == "A"
    assert ABRouter(1.0).choose("any") == "B"
    with pytest.raises(ValueError):
        ABRouter(1.1)


def test_client_assignment_is_stable_and_close_to_share():
    router = ABRouter(0.25)
    clients = [f"client-{index}" for index in range(4000)]
    first = {client: router.choose(client) for client in clients}
    second = {client: router.choose(client) for client in clients}
    assert first == second
    share = sum(variant == "B" for variant in first.values()) / len(clients)
    assert 0.22 < share < 0.28


def test_anonymous_requests_use_seed():
    first = [ABRouter(0.5, seed=7).choose(None) for _ in range(50)]
    second = [ABRouter(0.5, seed=7).choose(None) for _ in range(50)]
    assert first == second
