"""Text that reads as a number or a boolean, which GeoServer's JSON writes as one: apply settles, and import writes it as text.

    E2E_GEOSERVER_URL=http://localhost:59090/geoserver-cloud/rest pytest -m e2e
"""

import os

import pytest

from configops.cli import main
from configops.geoserver import GeoServer

pytestmark = pytest.mark.e2e

URL = os.environ.get("E2E_GEOSERVER_URL")
if not URL:
    pytest.skip("E2E_GEOSERVER_URL not set", allow_module_level=True)

WS = "configops_numbers"
PASSWORD = os.environ.get("E2E_GEOSERVER_PASSWORD", "geoserver")
PROJECT = f"""\
apiVersion: configops/v1alpha1
kind: Project
metadata: {{ name: e2e-numbers }}
spec:
  geoserver: {{ url: {URL.removesuffix("/rest")}, credentials: {{ secret: e2egs }} }}
  workspace: {WS}
"""
FILES = f"""---
apiVersion: configops/v1alpha1
kind: Settings
metadata: {{ name: own }}
spec: {{ workspace: {WS}, contact: {{ addressPostalCode: "53211", contactVoice: "01234", contactPerson: "true" }} }}
---
apiVersion: configops/v1alpha1
kind: Service
metadata: {{ name: own-wms }}
spec: {{ service: wms, workspace: {WS}, title: "2024", abstract: "20.5", fees: "0", keywords: ["2025", "false"], metadataLink: {{ url: "2026" }} }}
"""


def configops(capsys, *args):
    code = main(list(args))
    out = capsys.readouterr()
    return code, out.out + out.err


def test_text_that_reads_as_a_number(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("CONFIGOPS_E2EGS_USERNAME", "admin")
    monkeypatch.setenv("CONFIGOPS_E2EGS_PASSWORD", PASSWORD)
    gs = GeoServer(URL.removesuffix("/rest"), "admin", PASSWORD)
    gs.delete_workspace(WS)
    project, imported = tmp_path / "project", tmp_path / "imported"
    project.mkdir()
    imported.mkdir()
    (project / "project.yaml").write_text(PROJECT + FILES)
    (imported / "project.yaml").write_text(PROJECT)
    try:
        code, out = configops(capsys, "apply", "-C", str(project))
        assert code == 0, out
        code, out = configops(capsys, "plan", "-C", str(project))
        assert (code, out.strip()) == (0, "No changes: GeoServer matches the files."), out

        assert configops(capsys, "import", WS, "--settings", "-C", str(imported))[0] == 0
        code, out = configops(capsys, "plan", "-C", str(imported))
        assert (code, out.strip()) == (0, "No changes: GeoServer matches the files."), out
        written = "".join(p.read_text() for p in imported.glob("*.yaml"))
        assert "addressPostalCode: '53211'" in written and "title: '2024'" in written, written
    finally:
        gs.delete_workspace(WS)
