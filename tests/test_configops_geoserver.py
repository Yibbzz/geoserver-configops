"""configops's GeoServer client without a GeoServer: the requests it makes and how it reads answers."""

import json

import pytest

from configops.geoserver import GeoServer, GeoServerError


class Response:
    def __init__(self, status=200, data=None, text=""):
        self.status_code, self._data = status, data
        self.text = text or (json.dumps(data) if data is not None else "")

    def json(self):
        return self._data


class FakeGeoServer:
    """Answers from a dict of path -> JSON; records every request."""

    def __init__(self, objects=None, fail=None):
        self.objects, self.fail, self.calls, self.auth = objects or {}, fail or {}, [], None

    def request(self, method, url, params=None, timeout=None, headers=None, json=None, data=None):
        path = url.split("/rest/", 1)[1]
        self.calls.append((method, path, params, json if json is not None else data, (headers or {}).get("Content-Type")))
        if (method, path) in self.fail:
            return Response(*self.fail[(method, path)])
        if method == "GET":
            key = path.removesuffix(".json")
            return Response(200, self.objects[key]) if key in self.objects else Response(404, text="not found")
        return Response(201 if method == "POST" else 200)


def client(**kw):
    fake = FakeGeoServer(**kw)
    return GeoServer("http://gs:8080/geoserver-cloud/", "admin", "pw", session=fake), fake


def test_upsert_creates_then_updates():
    gs, fake = client()
    assert gs.upsert_workspace("uk") == "created"
    assert fake.calls[-1][:2] == ("POST", "workspaces")
    fake.objects["workspaces/uk"] = {"workspace": {"name": "uk"}}
    assert gs.upsert_workspace("uk") == "updated"
    assert fake.calls[-1][:2] == ("PUT", "workspaces/uk")
    assert fake.auth == ("admin", "pw")


def test_names_are_one_path_segment():
    gs, fake = client()
    gs.layer("my ws", "a/b")
    assert fake.calls[-1][1] == "workspaces/my%20ws/layers/a%2Fb.json"


def test_missing_objects_are_none_and_deletes_report_it():
    gs, fake = client(fail={("DELETE", "styles/gone"): (404, None, "no such style")})
    assert gs.style("gone") is None
    assert gs.delete_style("gone") is False
    assert fake.calls[-1][2] == {"purge": "true", "recurse": "true"}


def test_errors_name_the_request_and_geoservers_reason():
    gs, _ = client(fail={("POST", "workspaces"): (500, None, "Workspace   named\n uk already exists")})
    with pytest.raises(GeoServerError, match=r"POST workspaces with HTTP 500: Workspace named uk already exists") as e:
        gs.upsert_workspace("uk")
    assert e.value.status == 500


def test_jndi_store_has_no_password():
    gs, fake = client()
    gs.upsert_jndi_datastore("uk", "postgis", "java:comp/env/jdbc/mypostgis", "data_layers")
    body = fake.calls[-1][3]["dataStore"]
    entries = {e["@key"]: e["$"] for e in body["connectionParameters"]["entry"]}
    assert entries == {"dbtype": "postgis", "jndiReferenceName": "java:comp/env/jdbc/mypostgis",
                       "schema": "data_layers", "Expose primary keys": "true"}


def test_feature_types_recalculate_their_bounding_boxes():
    gs, fake = client()
    fake.objects["workspaces/uk/datastores/postgis/featuretypes/roads"] = {"featureType": {"name": "roads"}}
    gs.upsert_featuretype("uk", "postgis", "roads", "os_open_roads_road_link", srs="EPSG:27700")
    put = [c for c in fake.calls if c[0] == "PUT"]
    assert put[0][3]["featureType"]["nativeName"] == "os_open_roads_road_link"
    assert put[0][3]["featureType"]["projectionPolicy"] == "FORCE_DECLARED"
    assert put[-1][2] == {"recalculate": "nativebbox,latlonbbox"}


def test_new_styles_are_posted_as_their_file():
    gs, fake = client()
    assert gs.upsert_style("roads", "<sld/>", ".sld", ws="uk") == "created"
    method, path, params, body, ctype = fake.calls[-1]
    assert (method, path, params, body, ctype) == ("POST", "workspaces/uk/styles", {"name": "roads", "raw": "true"},
                                                   b"<sld/>", "application/vnd.ogc.sld+xml")


def test_layer_updates_send_only_what_is_set():
    gs, fake = client()
    gs.update_layer("uk", "roads", queryable=False)
    assert fake.calls[-1][3] == {"layer": {"queryable": False}}
    calls = len(fake.calls)
    gs.update_layer("uk", "roads")
    assert len(fake.calls) == calls  # nothing to change, no request


def test_layer_group_modes_and_order():
    gs, fake = client()
    gs.upsert_layergroup("base", [("layer", "uk:counties", None), ("layer", "uk:roads", "os-road-link")], ws="uk", mode="opaque")
    group = fake.calls[-1][3]["layerGroup"]
    assert group["mode"] == "OPAQUE_CONTAINER"
    assert [p["name"] for p in group["publishables"]["published"]] == ["uk:counties", "uk:roads"]
    assert group["styles"]["style"] == ["", {"name": "os-road-link"}]


def test_collection_names_one_or_many():
    gs, fake = client()
    fake.objects["workspaces"] = {"workspaces": {"workspace": [{"name": "a"}, {"name": "b"}]}}
    assert gs.names("workspaces", "workspace") == ["a", "b"]
    fake.objects["workspaces"] = {"workspaces": {"workspace": {"name": "a"}}}
    assert gs.names("workspaces", "workspace") == ["a"]
    fake.objects["workspaces"] = {"workspaces": ""}  # what GeoServer sends for none
    assert gs.names("workspaces", "workspace") == []


def test_wait_retries_until_geoserver_answers(monkeypatch):
    import configops.geoserver as module
    monkeypatch.setattr(module.time, "sleep", lambda s: None)
    gs, fake = client(fail={("GET", "about/version.json"): (503, None, "starting")})
    answers = iter([503, 503, 200, 200])  # REST starting, starting, up; then GeoWebCache up

    def request(method, url, **kw):
        fake.calls.append((method, url))
        status = next(answers)
        return Response(status, {"about": {}} if status == 200 else None, "starting" if status != 200 else "")

    fake.request = request
    gs.wait(60, every=1)
    assert len(fake.calls) == 4  # REST twice refused, then REST and GeoWebCache answer


def test_wait_gives_up_and_never_retries_a_wrong_password(monkeypatch):
    import configops.geoserver as module
    monkeypatch.setattr(module.time, "sleep", lambda s: None)
    gs, _ = client(fail={("GET", "about/version.json"): (401, None, "bad login")})
    with pytest.raises(GeoServerError) as e:
        gs.wait(600)
    assert e.value.status == 401
    gs, _ = client(fail={("GET", "about/version.json"): (503, None, "starting")})
    with pytest.raises(GeoServerError):
        gs.wait(0)


def test_wait_also_waits_for_the_tile_cache_service(monkeypatch):
    """GeoServer Cloud's GeoWebCache is its own service; the gateway answers 502 until it is up."""
    import configops.geoserver as module
    monkeypatch.setattr(module.time, "sleep", lambda s: None)
    gs, fake = client()
    gwc = iter([502, 502, 200])
    calls = []

    def request(method, url, **kw):
        calls.append(url)
        if "/gwc/rest/" in url:
            status = next(gwc)
            return Response(status, [] if status == 200 else None, "" if status == 200 else "Bad Gateway")
        return Response(200, {"about": {}})

    fake.request = request
    gs.wait(60, every=1)
    assert sum("/gwc/rest/" in u for u in calls) == 3


def test_a_page_that_isnt_geoservers_is_an_error_not_a_crash():
    gs, fake = client()

    class Page:
        status_code, text = 200, "<html>Sign in</html>"

        def json(self):
            raise ValueError("not JSON")

    fake.request = lambda method, url, **kw: Page()
    with pytest.raises(GeoServerError, match="the answer isn't JSON"):
        gs.get("workspaces/uk")


def test_cloud_can_be_said_for_a_server_that_wont_give_its_version(monkeypatch, capsys):
    gs, fake = client()
    gs._version = ""
    assert gs.cloud is False and "won't give its version" in capsys.readouterr().err
    monkeypatch.setenv("CONFIGOPS_GEOSERVER_CLOUD", "true")
    assert gs.cloud is True


def test_the_timeout_can_be_set(monkeypatch):
    from configops.geoserver import timeout

    assert timeout() == 60
    monkeypatch.setenv("CONFIGOPS_TIMEOUT", "300")
    assert timeout() == 300
    monkeypatch.setenv("CONFIGOPS_TIMEOUT", "soon")
    assert timeout() == 60


@pytest.mark.parametrize("url, clear", [
    ("http://maps.example.org/geoserver", True), ("https://maps.example.org/geoserver", False),
    ("http://localhost:8080/geoserver", False), ("http://127.0.0.1:8080/geoserver", False),
    ("http://geoserver:8080/geoserver", False), ("http://gateway.geoserver.svc.cluster.local/geoserver-cloud", False),
])
def test_a_login_over_plain_http_is_noticed(url, clear):
    from configops.geoserver import sends_login_in_the_clear

    assert sends_login_in_the_clear(url) is clear


def test_recalculating_keeps_a_layer_off():
    gs, fake = client()
    fake.objects["workspaces/uk/datastores/postgis/featuretypes/roads"] = {"featureType": {"name": "roads", "enabled": False}}
    gs.recalculate("uk", "postgis", "roads")
    assert fake.calls[-1][3] == {"featureType": {"name": "roads", "enabled": False}}


def test_while_planning_the_same_thing_is_read_once():
    gs, fake = client()
    fake.objects["workspaces/uk"] = {"workspace": {"name": "uk"}}
    with gs.reading():
        assert gs.get("workspaces/uk") == gs.get("workspaces/uk") and gs.get("workspaces/none") is None
        assert gs.get("workspaces/none") is None
        assert [c[1] for c in fake.calls] == ["workspaces/uk.json", "workspaces/none.json"]
        gs.request("PUT", "workspaces/uk", {"workspace": {"name": "uk"}})  # a change: what was read is forgotten
        gs.get("workspaces/uk")
        assert len(fake.calls) == 4
    gs.get("workspaces/uk")
    gs.get("workspaces/uk")
    assert len(fake.calls) == 6  # outside a plan nothing is remembered


def test_bounds_are_worked_out_when_what_the_layer_reads_changes_not_for_a_title():
    path = "workspaces/uk/datastores/postgis/featuretypes/roads"
    gs, fake = client()
    fake.objects[path] = {"featureType": {"name": "roads", "nativeName": "roads", "enabled": True}}
    assert gs.upsert_featuretype("uk", "postgis", "roads", "roads", title="Highways") == "updated"
    assert not [c for c in fake.calls if c[2] and "recalculate" in c[2]]
    gs.upsert_featuretype("uk", "postgis", "roads", "roads_v2")  # another table
    assert [c[2] for c in fake.calls if c[2]] == [{"recalculate": "nativebbox,latlonbbox"}]
    gs, fake = client()
    assert gs.upsert_featuretype("uk", "postgis", "new", "new") == "created"  # a new layer: always (it reads the layer to do so)
    assert [c[0] for c in fake.calls] == ["GET", "POST", "GET"]


def test_a_refusal_right_after_a_security_reload_is_asked_again(monkeypatch):
    import time

    from configops import geoserver

    monkeypatch.setattr(geoserver.time, "sleep", lambda seconds: None)
    gs, fake = client()
    answers = [Response(403, text="<html>Forbidden</html>"), Response(403, text="<html>Forbidden</html>"), Response(201)]
    fake.request = lambda method, url, **kw: answers.pop(0)
    with pytest.raises(GeoServerError):  # an ordinary 403 is an error at once
        gs.request("POST", "security/usergroup/group/staff")
    assert len(answers) == 2
    gs.security_reloaded = time.monotonic()
    assert gs.request("POST", "security/usergroup/group/staff").status_code == 201
    assert answers == []


def test_an_sld_is_sent_as_the_version_it_declares():
    from configops.geoserver import sld_version, style_content_type
    qgis = ('<?xml version="1.0" encoding="UTF-8"?>\n<StyledLayerDescriptor xmlns="http://www.opengis.net/sld" '
            'xmlns:se="http://www.opengis.net/se" version="1.1.0" xsi:schemaLocation="...">')
    assert sld_version(qgis) == "1.1.0"
    assert style_content_type(".sld", qgis) == "application/vnd.ogc.se+xml"
    plain = '<StyledLayerDescriptor version="1.0.0" xmlns="http://www.opengis.net/sld">'
    assert style_content_type(".sld", plain) == "application/vnd.ogc.sld+xml"
    prefixed = "<sld:StyledLayerDescriptor xmlns:sld='http://www.opengis.net/sld' version='1.1.0'>"
    assert sld_version(prefixed) == "1.1.0"
    # the XML declaration's version is not the SLD's
    assert sld_version('<?xml version="1.0"?><StyledLayerDescriptor xmlns="http://www.opengis.net/sld">') is None
    assert style_content_type(".mbstyle", '{"version": 8}') == "application/vnd.geoserver.mbstyle+json"


def test_text_that_reads_as_a_number_stays_text():
    """GeoServer's JSON writes the title "2024" as 2024 and the keyword "true" as true."""
    gs, _ = client(objects={"x": {"featureType": {
        "title": 2024, "abstract": True, "name": 7, "enabled": True, "maxFeatures": 10, "keywords": {"string": [2026, True, "a"]},
        "internationalTitle": {"@class": "map", "cy": 2028}, "description": {"cy": 1}, "nativeBoundingBox": {"minx": 1.5},
        "metadataLinks": {"metadataLink": [{"type": "text/html", "content": 2029}]}}}})
    assert gs.get("x")["featureType"] == {
        "title": "2024", "abstract": "true", "name": "7", "enabled": True, "maxFeatures": 10, "keywords": {"string": ["2026", "true", "a"]},
        "internationalTitle": {"@class": "map", "cy": "2028"}, "description": {"cy": "1"}, "nativeBoundingBox": {"minx": 1.5},
        "metadataLinks": {"metadataLink": [{"type": "text/html", "content": "2029"}]}}


def test_a_number_passed_through_for_a_text_field_is_no_change():
    from configops.server import compare

    assert compare({"title": "2024"}, {"title": 2024}) == [] and compare({"rootLayerTitle": 2024}, {"rootLayerTitle": "2024"}) == []
    assert compare({"title": "2024"}, {"title": 2025}) == [("title", "2024", 2025)]
    assert compare({"verbose": False}, {"verbose": 0.5}) and compare({"numDecimals": 4}, {"numDecimals": 6})


def test_settings_of_a_workspace_that_is_not_there_yet():
    """GeoServer 2.28 answers 500 for them: they aren't asked for until the workspace is made."""
    import types

    from configops.server import plan_settings

    gs, fake = client(fail={("GET", "workspaces/new/settings.json"): (500, None, '"workspace" is null')})
    changes = []
    planner = types.SimpleNamespace(gs=gs, add=lambda *a, **k: changes.append(a))
    plan_settings(planner, gs, types.SimpleNamespace(name="own", spec={"workspace": "new", "contact": {"contactPerson": "x"}}))
    assert [c[:2] for c in changes] == [("+", "settings")]
