from __future__ import annotations

import os
import shutil
from pathlib import Path

import pytest

os.environ["ARTHANETRA_AUTO_UPDATE"] = "false"  # no test may fetch anything by itself

from arthanetra.config import PROJECT_ROOT, Settings
from arthanetra.service import Arthanetra, ImportRequest
from tests.factory import build, standard


def make_settings(folder: Path, **changes) -> Settings:
    values = {"var_dir": folder, "seed_dir": PROJECT_ROOT / "data", "admin_password": "test-password",
              "semantic_enabled": False, "ocr_enabled": False, "llm_backend": "none", "parser_workers": 2,
              "download_pause_seconds": 0, "starter_url": ""}
    return Settings(_env_file=None, **{**values, **changes})


@pytest.fixture
def app(tmp_path):
    service = Arthanetra(make_settings(tmp_path / "var"))
    yield service
    service.close()


def add(service: Arthanetra, report, symbol: str = "INFY", filing_type: str = "annual_report", **request):
    return service.import_bytes(build(report), ImportRequest(symbol, filing_type, file_name="test.pdf", **request))


NOTES = [
    ("Liquidity risk", "Management monitors liquidity risk every week and keeps deposits that cover three months "
     "of payments. The treasury team reports to the board."),
    ("Employee costs", "Employee costs increased mainly because of wage revisions and new campus hiring in Pune."),
]


@pytest.fixture(scope="session")
def _library(tmp_path_factory):
    folder = tmp_path_factory.mktemp("library")
    service = Arthanetra(make_settings(folder / "var"))
    add(service, standard(notes=NOTES))
    add(service, standard("Tata Consultancy Services Limited", notes=[
        ("Zebra project", "The zebra project opened a delivery centre in Nagpur for quantum research.")]), "TCS")
    service.close()
    return folder / "var"


@pytest.fixture
def library(_library, tmp_path):
    """A fresh copy of a store holding one Infosys and one TCS synthetic report."""
    shutil.copytree(_library, tmp_path / "var")
    service = Arthanetra(make_settings(tmp_path / "var"))
    yield service
    service.close()
