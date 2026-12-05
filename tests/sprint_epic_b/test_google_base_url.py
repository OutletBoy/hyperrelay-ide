"""googleurl: a saved Google address never doubles the api version.

Plan: docs/PLANS/ide-seats-in-the-loop/2026-10-28-googleurl-google-models-reach-google.md.
A Google record saved through Settings carries
``https://generativelanguage.googleapis.com/v1beta``; the google-genai SDK
adds its own version, so handing that string over whole sent every AI Studio
request to ``/v1beta/v1beta/...`` (a 404 worded "Model not found"). The
version is split off into ``api_version``; the host stays explicit, so no
environment setting can redirect a send that names its address. No network:
the client is built with a made-up key and only its options are read.
"""

import pytest
from google import genai

from server.engine_rebuild.google_stream import sdk_client_options

DEFAULT_HOST = "https://generativelanguage.googleapis.com/"


def _options(base_url):
    client = genai.Client(api_key="made-up-key", **sdk_client_options(base_url))
    opts = client._api_client._http_options
    return opts.base_url, opts.api_version


@pytest.mark.parametrize("saved", [
    "https://generativelanguage.googleapis.com/v1beta",
    "https://generativelanguage.googleapis.com/v1beta/",
    "  https://generativelanguage.googleapis.com/v1beta  ",
    "https://generativelanguage.googleapis.com/V1BETA",
])
def test_the_saved_default_address_reaches_v1beta_once(saved):
    assert _options(saved) == (DEFAULT_HOST, "v1beta")


@pytest.mark.parametrize("saved,version", [
    ("https://generativelanguage.googleapis.com/v1", "v1"),
    ("https://generativelanguage.googleapis.com/v1alpha", "v1alpha"),
])
def test_another_version_is_kept_as_the_version(saved, version):
    assert _options(saved) == (DEFAULT_HOST, version)


def test_an_empty_address_keeps_the_sdk_default():
    assert sdk_client_options("") == {}
    assert sdk_client_options(None) == {}
    assert sdk_client_options("   ") == {}


def test_a_custom_host_keeps_its_path_and_version():
    assert _options("https://gw.example/google/v1beta") == ("https://gw.example/google/", "v1beta")


def test_a_custom_host_with_no_version_is_sent_as_saved():
    base, _version = _options("https://gw.example/google")
    assert base.rstrip("/") == "https://gw.example/google"


def test_a_version_like_segment_mid_path_is_left_alone():
    base, _version = _options("https://gw.example/v1beta/proxy")
    assert base.rstrip("/") == "https://gw.example/v1beta/proxy"


def test_a_bare_version_with_no_host_is_not_split():
    # Nothing to keep as a host: sent as saved, never turned into ''.
    assert sdk_client_options("v1beta")["http_options"].base_url == "v1beta"


def test_an_environment_address_cannot_redirect_a_saved_address(monkeypatch):
    monkeypatch.setenv("GOOGLE_GEMINI_BASE_URL", "https://elsewhere.example/")
    assert _options("https://generativelanguage.googleapis.com/v1beta") == (DEFAULT_HOST, "v1beta")
