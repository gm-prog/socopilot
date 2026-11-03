"""Pytest fixtures."""

from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient

from app.core.dependencies import get_current_user
from app.db.models.user import User
from app.main import app


@pytest.fixture
def tenant_id():
    return uuid4()


@pytest.fixture
def user_id():
    return uuid4()


@pytest.fixture
def auth_user(tenant_id, user_id):
    """A real User instance matching the production get_current_user contract.

    get_current_user returns a SQLAlchemy User (attributes: id, tenant_id,
    email, role, is_active). The dependency override below must return the
    same shape; never an Annotated alias, a payload dict, or a mock dict.
    """
    return User(
        id=user_id,
        tenant_id=tenant_id,
        email="tester@example.com",
        role="admin",
        is_active=True,
    )


@pytest.fixture
async def auth_client(auth_user):
    async def override_user():
        return auth_user

    app.dependency_overrides[get_current_user] = override_user
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        yield client
    app.dependency_overrides.clear()
