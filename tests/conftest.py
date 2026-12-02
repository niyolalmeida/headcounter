import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def unit(seed: int, dim: int = 512) -> np.ndarray:
    v = np.random.default_rng(seed).normal(size=dim).astype(np.float32)
    return v / np.linalg.norm(v)


def login_dashboard(client, username="admin", password="secret"):
    """Sign the test client in with a real session cookie. Replaces HTTP Basic."""
    import headcounter.api as api
    from headcounter.auth import set_password

    client.get("/healthz")  # startup applies the schema and may seed the first admin
    set_password(api.db(), username, password, rounds=4)
    response = client.post(
        "/login",
        data={"username": username, "password": password},
        follow_redirects=False,
    )
    assert response.status_code == 303, response.text
    client.auth = None
    return client


def near(v: np.ndarray, noise: float, seed: int) -> np.ndarray:
    """A noisy copy of v (same person, different frame)."""
    n = np.random.default_rng(seed).normal(size=v.shape).astype(np.float32)
    w = v + noise * n / np.linalg.norm(n)
    return w / np.linalg.norm(w)


@pytest.fixture
def textured_image():
    rng = np.random.default_rng(0)
    return rng.integers(0, 255, size=(720, 1280, 3), dtype=np.uint8)
