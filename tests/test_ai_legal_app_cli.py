"""Command-building and validation for the desktop launcher (no GUI, no portal)."""
import json
from pathlib import Path

import pytest

import ai_legal_app as app


@pytest.fixture(scope="module")
def sros():
    directory = app.load_sro_directory()
    assert directory, "official SRO master JSON should load"
    return directory


def test_trichy_joint_1_is_in_the_official_master(sros):
    hit = app.resolve_sro("Trichy Joint 1", sros)
    assert hit is not None
    assert hit.name == "Trichy Joint 1"
    assert hit.sro_id == "20445:1"


def test_sro_search_is_case_insensitive_and_unique(sros):
    hits = app.find_sros("trichy joint 1", sros)
    assert len(hits) == 1
    assert app.resolve_sro("TRICHY JOINT 1", sros).sro_id == "20445:1"


def test_validate_rejects_bad_inputs(sros, tmp_path):
    errs, spec = app.validate_inputs("", "2022", "Trichy Joint 1", directory=sros)
    assert spec is None and any("Document" in e for e in errs)

    errs, spec = app.validate_inputs("8396", "22", "Trichy Joint 1", directory=sros)
    assert spec is None and any("Year" in e for e in errs)

    errs, spec = app.validate_inputs("8396", "2022", "Not A Real SRO", directory=sros)
    assert spec is None and any("SRO" in e for e in errs)

    errs, spec = app.validate_inputs("8396", "2022", "Trichy Joint 1", max_searches="0", directory=sros)
    assert spec is None and any("searches" in e.lower() for e in errs)

    errs, spec = app.validate_inputs(
        "8396", "2022", "Trichy Joint 1", resume_run=str(tmp_path / "missing_run"), directory=sros,
    )
    assert spec is None and any("Resume" in e or "does not exist" in e for e in errs)


def test_validate_and_build_command_for_8396_resume(sros, tmp_path):
    resume = tmp_path / "run_20261130_Doc_8396_2022_Trichy_Joint_1_countfirst"
    resume.mkdir()
    errs, spec = app.validate_inputs(
        "8396",
        "2022",
        "Trichy Joint 1",
        plot="",
        max_searches="30",
        resume_run=str(resume),
        directory=sros,
    )
    assert errs == []
    assert spec is not None
    assert spec.sro_name == "Trichy Joint 1"
    assert spec.sro_id == "20445:1"
    assert spec.max_searches == 30
    cmd = app.build_command(spec, python_exe="python", repo_root=app.REPO_ROOT)
    assert cmd[:3] == ["python", "-u", str(app.REPO_ROOT / "run_scrutiny_pipeline.py")]
    # Flag names must match run_scrutiny_pipeline.py argparse
    assert cmd[cmd.index("--doc") + 1] == "8396"
    assert cmd[cmd.index("--year") + 1] == "2022"
    assert cmd[cmd.index("--sro") + 1] == "Trichy Joint 1"
    assert cmd[cmd.index("--sro_id") + 1] == "20445:1"
    assert cmd[cmd.index("--ec-max-searches") + 1] == "30"
    assert cmd[cmd.index("--resume_run") + 1] == str(resume.resolve())
    assert "--no_browser" in cmd
    assert "--plot" not in cmd  # omitted when blank
    assert cmd[cmd.index("--fetch-mode") + 1] == "auto"
    assert spec.fetch_mode == "auto"


def test_plot_is_passed_only_when_set(sros):
    errs, spec = app.validate_inputs("8396", "2022", "Trichy Joint 1", plot="C-1319", directory=sros)
    assert not errs and spec is not None
    cmd = app.build_command(spec, python_exe="python")
    assert cmd[cmd.index("--plot") + 1] == "C-1319"


def test_list_run_folders_newest_first(tmp_path):
    out = tmp_path / "output"
    out.mkdir()
    a = out / "run_20261101_Doc_1_2020_X"
    b = out / "run_20261130_Doc_8396_2022_Trichy_Joint_1_countfirst"
    a.mkdir()
    b.mkdir()
    # Make b newer
    import os, time
    os.utime(a, (1, 1))
    os.utime(b, (2, 2))
    (out / "not_a_run").mkdir()
    names = [p.name for p in app.list_run_folders(output_dir=out)]
    assert names == [b.name, a.name]


def test_folder_to_open_prefers_final_output(tmp_path):
    run = tmp_path / "run_x"
    run.mkdir()
    assert app.folder_to_open(str(run)) == str(run)
    final = run / "FINAL_OUTPUT"
    final.mkdir()
    assert app.folder_to_open(str(run)) == str(final)


def test_detect_run_folder_from_log(tmp_path):
    run = tmp_path / "run_sandbox"
    run.mkdir()
    log = f"Target Deed    : Doc 8396/2022\nRun Sandbox    : {run}\n====\n"
    assert app.detect_run_folder_from_log(log) == str(run)


def test_default_max_searches_when_blank(sros):
    errs, spec = app.validate_inputs("1579", "2021", "Trichy Joint 1", max_searches="", directory=sros)
    assert not errs and spec.max_searches == 30
