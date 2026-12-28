"""GeoServer's in-memory tile cache (3.0.3), without a GeoServer: `global.memoryCache` and `cache.memoryCached`."""

import types

import pytest

from configops import standard
from configops.geoserver import GeoServer
from configops.importer import cache_setting
from configops.loader import load
from configops.plan import live_cache, wanted_cache

FILES = """\
apiVersion: configops/v1alpha1
kind: Project
metadata: { name: p }
spec:
  geoserver: { url: http://gs:8080/geoserver, credentials: { secret: gs } }
  database: { jndi: java:comp/env/jdbc/x, connection: { secret: db } }
  workspace: uk
---
apiVersion: configops/v1alpha1
kind: Layer
metadata: { name: roads }
spec: { table: { schema: s, name: roads }, cache: { memoryCached: true } }
---
apiVersion: configops/v1alpha1
kind: LayerGroup
metadata: { name: all }
spec: { layers: [roads], cache: { gutter: 5, memoryCached: true } }
---
apiVersion: configops/v1alpha1
kind: Settings
metadata: { name: global }
spec: { global: { memoryCache: { enabled: true } } }
"""


class FakeGwc:
    """The memorycache endpoint, which as the real one puts what a PUT leaves out back to its default."""

    def __init__(self, xml="<memoryCache/>", version="3.0.3"):
        self.xml, self.version, self.puts = xml, version, 0
        self.series, self.release = GeoServer.series.fget(self), GeoServer.release.fget(self)

    def gwc_request(self, method, path, body=None, accept=None):
        assert path == "memorycache.xml"
        if self.xml is None:
            return types.SimpleNamespace(status_code=404, text="")
        if method == "PUT":
            self.xml, self.puts = body, self.puts + 1
        return types.SimpleNamespace(status_code=200, text=self.xml)


class Planner:
    def __init__(self, gs, files=None):
        self.gs, self.files, self.changes = gs, files, []

    def add(self, action, kind, target, fields=(), note=None, run=None):
        self.changes.append(types.SimpleNamespace(action=action, target=target, fields=fields, note=note, run=run))


def plan(gs, wanted):
    planner = Planner(gs)
    standard.plan(planner, {"memoryCache": wanted})
    return planner.changes


def test_turned_on_then_nothing_to_do():
    gs = FakeGwc()
    wanted = {"enabled": True, "passthrough": False, "timeToLive": 120, "statsInterval": 0, "maxSizeMB": 32}
    change, = plan(gs, wanted)
    assert ("global.memoryCache.maxSizeMB", 64, 32) in change.fields and len(change.fields) == 5
    change.run()
    assert plan(gs, wanted) == [] and standard.live_memory_cache(gs.xml) == wanted
    assert plan(FakeGwc(), {"enabled": False, "timeToLive": 300}) == []  # GeoWebCache's defaults, which it leaves out


def test_what_the_files_leave_out_is_kept():
    gs = FakeGwc('<memoryCache><enabled>true</enabled><timeToLive>60</timeToLive>'
                 '<backend class="heapKeyValueStore"><maxSizeMB>128</maxSizeMB></backend></memoryCache>')
    change, = plan(gs, {"statsInterval": 0})
    change.run()
    assert standard.live_memory_cache(gs.xml) == {"enabled": True, "passthrough": True, "timeToLive": 60, "statsInterval": 0,
                                                  "maxSizeMB": 128}


def test_an_extensions_backend_is_kept():
    backend = '<backend class="hazelcastClientKeyValueStore"><addresses>hz:5701</addresses></backend>'
    gs = FakeGwc(f"<memoryCache>{backend}</memoryCache>")
    left_out, change = plan(gs, {"enabled": True, "maxSizeMB": 32})
    assert left_out.action == "!" and "uses hazelcastClientKeyValueStore" in left_out.note
    change.run()
    assert backend in gs.xml and "maxSizeMB" not in gs.xml and "<enabled>true</enabled>" in gs.xml


def test_a_geoserver_without_the_endpoint():
    change, = plan(FakeGwc(xml=None), {"enabled": True})
    assert change.action == "!" and "no REST endpoint" in change.note
    assert standard.import_memory_cache(FakeGwc(xml=None)) == {}


def test_import_writes_what_differs_from_the_defaults():
    assert standard.import_memory_cache(FakeGwc()) == {}
    xml = "<memoryCache><enabled>true</enabled><timeToLive>300</timeToLive></memoryCache>"
    assert standard.import_memory_cache(FakeGwc(xml)) == {"enabled": True}
    assert standard.import_memory_cache(FakeGwc(xml, "3.0.2")) == {}


@pytest.mark.parametrize("version, left_out", [("2.28.6", 3), ("3.0.2-CLOUD", 3), ("3.0.3", 0), ("3.0.3-CLOUD", 0), ("3.0.10", 0),
                                               ("3.0-SNAPSHOT", 0), ("3.1.0", 0), ("", 0)])
def test_left_out_before_3_0_3(tmp_path, version, left_out):
    (tmp_path / "project.yaml").write_text(FILES)
    planner = Planner(FakeGwc(version=version), load(tmp_path))
    standard.leave_out_unsupported(planner)
    assert len(planner.changes) == left_out
    roads, group = planner.files.named("Layer")["roads"].spec, planner.files.named("LayerGroup")["all"].spec
    if left_out:
        assert planner.changes[0].note.endswith("it came in GeoServer 3.0.3")
        assert roads["cache"] is True and group["cache"] == {"gutter": 5}  # still cached
    else:
        assert roads["cache"] == {"memoryCached": True}


def test_a_layers_setting_compared_sent_and_imported():
    live = {"gridSubsets": [{"gridSetName": "EPSG:4326"}, {"gridSetName": "EPSG:900913"}], "mimeFormats": ["image/png"]}
    for setting in (True, False):
        wanted = wanted_cache({"memoryCached": setting})
        assert (live_cache(live, wanted) == wanted) is (setting is False)  # GeoServer leaves it out until it is set
        assert live_cache({**live, "memoryCached": setting}, wanted) == wanted
    assert cache_setting({**live, "memoryCached": True})["memoryCached"] is True
    assert cache_setting({**live, "memoryCached": False}) is True

    sent = []
    gs = GeoServer("http://gs", "admin", "x")
    gs.gwc_request = lambda method, path, body=None: sent.append(body) or types.SimpleNamespace(status_code=200)
    gs.default_meta_tiles = lambda: [4, 4]
    gs.put_tile_layer("uk:roads", ["EPSG:4326"], ["image/png"], {"memoryCached": True})
    gs.put_tile_layer("uk:roads", ["EPSG:4326"], ["image/png"], {})
    assert "<memoryCached>true</memoryCached>" in sent[0] and "memoryCached" not in sent[1]
