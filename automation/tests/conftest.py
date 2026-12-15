import pytest
from fastapi.testclient import TestClient
import sys
import os

# Add automation directory to path to allow importing api_server
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

from api_server import app

@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c

@pytest.fixture
def mock_auth():
    """
    Returns headers that simulate an authenticated user/admin.
    Since api_server.py relies on auth.py to decode the JWT from the Authorization header,
    we can mock the JWT verify function for tests if needed. 
    Alternatively, for testing unauthenticated scenarios, we don't use this.
    """
    return {"Authorization": "Bearer fake_token_for_testing"}
