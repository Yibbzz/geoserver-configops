"""GeoServer's in-memory tile cache (3.0.3): turned on, a layer in it, its tiles served from it; then import to a
clean plan. An older GeoServer leaves both settings out, with the reason.

    E2E_GEOSERVER_URL=http://localhost:59091/geoserver/rest E2E_SERVICES_URL=http://localhost:59091/geoserver \\
      E2E_GWC_URL=http://localhost:59091/geoserver/gwc/rest E2E_DB_PORT=55433 pytest -m e2e
"""

import os

import psycopg2
import pytest
import requests

from configops.cli import main
from configops.geoserver import GeoServer

pytestmark = pytest.mark.e2e

URL = os.environ.get("E2E_GEOSERVER_URL")
if not URL:
    pytest.skip("E2E_GEOSERVER_URL not set", allow_module_level=True)

WS = "configops_memory"
PASSWORD = os.environ.get("E2E_GEOSERVER_PASSWORD", "geoserver")
SERVICES = os.environ.get("E2E_SERVICES_URL")
DB = dict(host=os.environ.get("E2E_DB_HOST", "localhost"), port=int(os.environ.get("E2E_DB_PORT", 55433)),
          dbname="postgres", user="postgres", password=os.environ.get("E2E_DB_PASSWORD", "postgres"))
PROJECT = f"""\
apiVersion: configops/v1alpha1
kind: Project
metadata: {{ name: e2e-memory }}
spec:
  geoserver: {{ url: {URL.removesuffix("/rest")}, credentials: {{ secret: e2egs }} }}
  database: {{ jndi: java:comp/env/jdbc/mypostgis, connection: {{ secret: e2edb }} }}
  workspace: {WS}
"""
FILES = """---
apiVersion: configops/v1alpha1
kind: Layer
metadata: { name: sites }
spec:
  table: { schema: e2e_memory, name: sites }
  cache: { memoryCached: true }
---
apiVersion: configops/v1alpha1
kind: Settings
metadata: { name: global }
spec:
  global:
    memoryCache: { enabled: true, passthrough: false, timeToLive: 120, statsInterval: 60, maxSizeMB: 32 }
"""


def sql(statement):
    conn = psycopg2.connect(**DB)
    with conn, conn.cursor() as cur:
        cur.execute(statement)
    conn.close()


@pytest.fixture(scope="module")
def gs():
    gs = GeoServer(URL.removesuffix("/rest"), "admin", PASSWORD, gwc_url=os.environ.get("E2E_GWC_URL"))
    gs.delete_workspace(WS)
    sql("CREATE EXTENSION IF NOT EXISTS postgis; DROP SCHEMA IF EXISTS e2e_memory CASCADE; CREATE SCHEMA e2e_memory;"
        "CREATE TABLE e2e_memory.sites (id serial PRIMARY KEY, geom geometry(Point, 4326));"
        "INSERT INTO e2e_memory.sites (geom) VALUES (ST_SetSRID(ST_MakePoint(-1, 51), 4326))")
    saved = gs.gwc_request("GET", "memorycache.xml", accept="application/xml")
    yield gs
    gs.delete_workspace(WS)
    if saved.status_code == 200:
        gs.gwc_request("PUT", "memorycache.xml", saved.text)
    sql("DROP SCHEMA IF EXISTS e2e_memory CASCADE")


@pytest.fixture
def project(tmp_path, monkeypatch):
    for key, value in {"E2EGS_USERNAME": "admin", "E2EGS_PASSWORD": PASSWORD, "E2EDB_HOST": DB["host"],
                       "E2EDB_PORT": str(DB["port"]), "E2EDB_DATABASE": "postgres", "E2EDB_USERNAME": DB["user"],
                       "E2EDB_PASSWORD": DB["password"]}.items():
        monkeypatch.setenv(f"CONFIGOPS_{key}", value)
    if os.environ.get("E2E_GWC_URL"):
        monkeypatch.setenv("CONFIGOPS_GWC_URL", os.environ["E2E_GWC_URL"])
    (tmp_path / "project.yaml").write_text(PROJECT + FILES)
    return tmp_path


def configops(capsys, *args):
    code = main(list(args))
    out = capsys.readouterr()
    return code, out.out + out.err


def test_the_memory_cache(gs, project, capsys):
    if gs.release and gs.release < (3, 0, 3):
        assert configops(capsys, "apply", "-C", str(project))[0] == 0
        code, out = configops(capsys, "plan", "-C", str(project))
        assert code == 3, out  # only the ! lines are left
        assert f"! layer sites   (GeoServer {gs.version} can't set cache.memoryCached: it came in GeoServer 3.0.3)" in out, out
        assert f"! settings global   (GeoServer {gs.version} can't set global.memoryCache: it came in GeoServer 3.0.3)" in out, out
        assert gs.tile_layer(f"{WS}:sites"), "still cached"
        return
    code, out = configops(capsys, "apply", "-C", str(project))
    assert code == 0, out
    code, out = configops(capsys, "plan", "-C", str(project))
    assert (code, out.strip()) == (0, "No changes: GeoServer matches the files."), out
    assert gs.tile_layer(f"{WS}:sites")["memoryCached"] is True
    live = gs.gwc_request("GET", "memorycache.xml", accept="application/xml").text
    for text in ("<enabled>true</enabled>", "<passthrough>false</passthrough>", "<timeToLive>120</timeToLive>",
                 "<statsInterval>60</statsInterval>", "<maxSizeMB>32</maxSizeMB>"):
        assert text in live, live

    # Unticked by hand: drift, put right
    gs.put_tile_layer(f"{WS}:sites", ["EPSG:4326", "EPSG:900913"], ["image/png"], {})
    code, out = configops(capsys, "plan", "-C", str(project))
    assert code == 2 and "cache.memoryCached: False -> True" in out, out
    assert configops(capsys, "apply", "-C", str(project))[0] == 0

    # Import writes both back
    imported = project / "imported"
    imported.mkdir()
    (imported / "project.yaml").write_text(PROJECT)
    assert configops(capsys, "import", WS, "--settings", "-C", str(imported))[0] == 0
    written = "".join(p.read_text() for p in imported.glob("*.yaml"))
    assert "memoryCache:" in written and "memoryCached: true" in written, written
    code, out = configops(capsys, "plan", "-C", str(imported))
    assert (code, out.strip()) == (0, "No changes: GeoServer matches the files."), out


@pytest.mark.skipif(not SERVICES, reason="E2E_SERVICES_URL not set")
def test_tiles_come_from_memory(gs, project, capsys):
    """With passthrough off nothing is in the blob store: a second request that hits was answered from memory."""
    if gs.release and gs.release < (3, 0, 3):
        pytest.skip("GeoServer 3.0.3 or later")
    if gs.cloud:
        pytest.skip("GeoServer Cloud's tile service may not have the new settings yet: a hit could come from the blob store")
    assert configops(capsys, "apply", "-C", str(project))[0] == 0

    def tile():
        r = requests.get(f"{SERVICES}/gwc/service/wmts", timeout=60, params={
            "service": "WMTS", "version": "1.0.0", "request": "GetTile", "layer": f"{WS}:sites", "style": "",
            "tilematrixset": "EPSG:4326", "tilematrix": "EPSG:4326:3", "tilerow": 1, "tilecol": 7, "format": "image/png"})
        assert r.headers["content-type"] == "image/png", r.text[:300]
        return r.headers.get("geowebcache-cache-result")

    assert (tile(), tile()) == ("MISS", "HIT")
