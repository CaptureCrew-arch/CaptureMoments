import re
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app import create_app
from app.repositories.local_repo import create_local_repositories


def extract_csrf_token(response_data: bytes) -> str:
    html = response_data.decode("utf-8", errors="ignore")
    match = re.search(
        r'name=["\']csrf_token["\'][^>]*value=["\']([^"\']+)["\']',
        html,
    )
    if not match:
        match = re.search(
            r'value=["\']([^"\']+)["\'][^>]*name=["\']csrf_token["\']',
            html,
        )
    assert match, "Expected CSRF token hidden input in HTML response"
    return match.group(1)


@pytest.fixture
def app():
    repos = create_local_repositories()
    flask_app = create_app(app_env="testing", repos_override=repos)
    flask_app.config["RATELIMIT_ENABLED"] = False
    return flask_app


@pytest.fixture
def client(app):
    return app.test_client()


@pytest.fixture
def rate_limited_app():
    repos = create_local_repositories()
    flask_app = create_app(app_env="testing", repos_override=repos)
    flask_app.config["RATELIMIT_ENABLED"] = True
    return flask_app
