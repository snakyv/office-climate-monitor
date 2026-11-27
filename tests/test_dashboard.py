from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from office_climate.config import Config
from office_climate.project import Project


@pytest.fixture(scope="module")
def ui_workspace(tmp_path_factory):
    folder = tmp_path_factory.mktemp("dashboard")
    project = Project(folder)
    project.create(Config(days=1, step_minutes=15, repeats=1))
    return folder


@pytest.mark.parametrize(
    "page", ["Overview", "Modeling & quality", "Analytics", "Compression", "Cloud"]
)
def test_dashboard_pages_render(page, ui_workspace, monkeypatch, tmp_path):
    monkeypatch.setenv("OFFICE_CLIMATE_WORKSPACE", str(ui_workspace))
    monkeypatch.setenv("OFFICE_CLIMATE_SETTINGS", str(tmp_path / "connection.json"))
    app = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "app.py"), default_timeout=90)
    app.run()
    app.radio(key="page_choice").set_value(page).run()
    assert not app.exception
    assert not app.error


def test_first_launch_has_working_navigation(tmp_path, monkeypatch):
    monkeypatch.setenv("OFFICE_CLIMATE_WORKSPACE", str(tmp_path))
    app = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "app.py"), default_timeout=30)
    app.run()
    app.button[0].click().run()
    assert app.radio(key="page_choice").value == "Modeling & quality"
    assert not app.exception
