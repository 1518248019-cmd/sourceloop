import pytest
import app as sl


@pytest.fixture(autouse=True)
def fresh_state():
    """Module-level caches and counters must not leak between tests."""
    sl.SOURCE_CACHE.clear()
    sl.ACTIVE['checks'] = 0
    sl.RECENT_BY_CLIENT.clear()
    sl.RECENT_ALL.clear()
    yield
    sl.SOURCE_CACHE.clear()
