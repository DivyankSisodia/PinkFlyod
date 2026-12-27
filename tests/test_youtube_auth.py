import stat

import pytest

from shorts_studio import youtube_auth
from shorts_studio.config import Settings


class FakeCredentials:
    def __init__(self, text: str):
        self._text = text
        self.refresh_token = "fake-refresh-token"

    def to_json(self) -> str:
        return self._text


def test_scopes_cover_data_and_analytics_readonly():
    assert "https://www.googleapis.com/auth/youtube.readonly" in youtube_auth.SCOPES
    assert "https://www.googleapis.com/auth/yt-analytics.readonly" in youtube_auth.SCOPES


def test_save_token_writes_owner_only_file(tmp_path):
    settings = Settings(data_dir=tmp_path / "data")
    path = youtube_auth.save_token(FakeCredentials('{"token": "x"}'), youtube_auth.token_path(settings))
    assert path.read_text(encoding="utf-8") == '{"token": "x"}'
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_missing_client_secret_explains_where_it_goes(tmp_path):
    settings = Settings(data_dir=tmp_path / "data")
    settings.data_dir.mkdir(parents=True)
    with pytest.raises(youtube_auth.YouTubeAuthError, match="youtube_client_secret.json"):
        youtube_auth.mint_credentials(settings)


def test_load_credentials_without_token_is_none(tmp_path):
    settings = Settings(data_dir=tmp_path / "data")
    settings.data_dir.mkdir(parents=True)
    assert youtube_auth.load_credentials(settings) is None
