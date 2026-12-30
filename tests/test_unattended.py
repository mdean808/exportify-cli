import json
import time

import pytest
import spotipy
from click.testing import CliRunner
from spotipy.oauth2 import SpotifyOauthError, SpotifyPKCE

from exportify_cli import cli

SONG = {
    "added_at": "2015-01-01T00:00:00Z",
    "added_by": None,
    "track": {
        "name": "Song",
        "uri": "spotify:track:1",
        "type": "track",
        "artists": [{"name": "Artist", "uri": "spotify:artist:1"}],
        "album": {"id": "a1", "name": "Album", "release_date": "2014"},
        "external_ids": {"isrc": "X"},
    },
}


class FakeSpotify:
    def __init__(self, pages):
        self.pages = pages

    def me(self):
        return {"id": "me"}

    def current_user_saved_tracks(self, limit=20):
        return {"items": [SONG], "total": 1, "next": None}

    def current_user_playlists(self):
        playlists = [
            {"id": pid, "name": pid, "owner": {"id": pid.split("-")[0]}}
            for pid in self.pages
        ]
        return {"items": [None, *playlists], "total": len(playlists), "next": None}

    def playlist_tracks(self, playlist_id):
        page = self.pages[playlist_id]
        if isinstance(page, Exception):
            raise page
        return page


def export_all(tmp_path, monkeypatch, pages):
    config = tmp_path / "config.toml"
    config.write_text('[spotify]\nclient_id = "abc"\nredirect_uri = "http://x"\n')
    monkeypatch.setattr(cli, "init_spotify_client", lambda *_: FakeSpotify(pages))
    out = tmp_path / "out"
    args = ["--all", "--no-bar", "-c", str(config), "-o", str(out)]
    result = CliRunner().invoke(cli.main, [*args, "--fields", "name,album,date,isrc"])
    return result, {path.name for path in out.iterdir()}


SONGS = {"items": [SONG], "total": 1, "next": None}
NOT_FOUND = spotipy.SpotifyException(404, -1, "Resource not found")


def test_withheld_playlist_is_skipped_without_failing(tmp_path, monkeypatch):
    pages = {"spotify-discover": NOT_FOUND, "me-mix": SONGS}
    result, files = export_all(tmp_path, monkeypatch, pages)
    assert result.exit_code == 0, result.output
    assert files == {"Liked Songs [liked_songs].csv", "me-mix [me-mix].csv"}
    assert "not shared by Spotify): spotify-discover" in result.output


@pytest.mark.parametrize(
    "page",
    [
        NOT_FOUND,
        {"total": 1, "next": None},
        {"items": [{"added_at": "2015"}], "total": 1, "next": None},
    ],
    ids=["own playlist refused", "no items field", "no track field"],
)
def test_failed_playlist_is_reported_and_the_rest_exported(tmp_path, monkeypatch, page):
    pages = {"me-broken": page, "me-mix": SONGS}
    result, files = export_all(tmp_path, monkeypatch, pages)
    assert result.exit_code == 2
    assert files == {"Liked Songs [liked_songs].csv", "me-mix [me-mix].csv"}


def test_expired_sign_in_exits_when_nobody_can_sign_in(tmp_path, monkeypatch, caplog):
    def expired(*_):
        raise SpotifyOauthError("Refresh token revoked", error="invalid_grant")

    cache = tmp_path / "token.cache"
    scope = "user-library-read playlist-read-private playlist-read-collaborative"
    token = {"scope": scope, "expires_at": time.time() - 1, "refresh_token": "x"}
    cache.write_text(json.dumps(token))
    monkeypatch.setattr(SpotifyPKCE, "refresh_access_token", expired)
    monkeypatch.setattr("sys.stdin.isatty", lambda: False, raising=False)
    config = {"spotify": {"client_id": "abc", "redirect_uri": "http://127.0.0.1:1"}}
    with pytest.raises(SystemExit) as exit_info:
        cli.init_spotify_client(config, cache)
    assert exit_info.value.code == 1
    assert "sign-in has expired" in caplog.text
