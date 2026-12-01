"""core.secrets.get — env first, then the .env file."""
from src.core import secrets


def test_env_wins_then_file_then_default(tmp_path, monkeypatch):
    env = tmp_path / ".env"
    env.write_text('A_KEY = "from-file"\nB_KEY=plain\n', encoding="utf-8")
    monkeypatch.setattr(secrets, "_FILES", (tmp_path / "missing.env", env))
    monkeypatch.setenv("A_KEY", "from-env")
    monkeypatch.delenv("B_KEY", raising=False)
    assert secrets.get("A_KEY") == "from-env"
    assert secrets.get("B_KEY") == "plain"
    assert secrets.get("C_KEY") is None
    assert secrets.get("C_KEY", "d") == "d"
    monkeypatch.delenv("A_KEY")
    assert secrets.get("A_KEY") == "from-file"     # quotes stripped

