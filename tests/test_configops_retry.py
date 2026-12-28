"""A server's Retry-After is followed only so far: a service down for maintenance can ask for an hour."""

from types import SimpleNamespace

from configops.geoserver import RETRY_AFTER_MAX, http_session


def test_a_long_retry_after_is_capped():
    retry = http_session().get_adapter("https://example.org").max_retries
    for asked, waits in (("3600", RETRY_AFTER_MAX), ("5", 5), (None, None)):
        headers = {} if asked is None else {"Retry-After": asked}
        assert retry.get_retry_after(SimpleNamespace(headers=headers)) == waits
    assert retry.increment("GET", "/", response=SimpleNamespace(
        status=503, headers={}, get_redirect_location=lambda: None)).get_retry_after(
        SimpleNamespace(headers={"Retry-After": "3600"})) == RETRY_AFTER_MAX  # the next try's too
