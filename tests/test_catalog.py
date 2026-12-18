import json

import pytest
from jsonschema import Draft202012Validator

from cutonaut.catalog import GROUPS, catalog
from cutonaut.cli import main
from cutonaut.common import CutonautError
from cutonaut.contracts import AUDIO_FX, VERSIONS, VIDEO_12, capabilities, edit_version, schema_for


def test_catalog_fragments_and_examples_match_every_shipped_version():
    shipped = schema_for("edit_plan")
    for position, version in enumerate(VERSIONS):
        assert shipped["oneOf"][position] == edit_version(version, standalone=False)
        for group, definitions in GROUPS.items():
            listed = catalog(version, group)["operations"]
            for name in definitions:
                if name not in listed:
                    with pytest.raises(CutonautError, match="listed for CEP"):
                        catalog(version, group, name)
                    continue
                row = catalog(version, group, name, include_schema=True, include_example=True)
                Draft202012Validator.check_schema(row["schema"])
                Draft202012Validator(row["schema"]).validate(row["example"])
                assert version in row["protocol_versions"]
    assert {name.removeprefix("visual.") for name in catalog("1.2", "picture")["operations"]
            if name.startswith("visual.")} == set(VIDEO_12)
    assert {name.removeprefix("audio.") for name in catalog("1.2", "sound")["operations"]
            if name.removeprefix("audio.") in AUDIO_FX} == set(AUDIO_FX)


def test_cli_catalog_scope_and_filter_readiness(monkeypatch, capsys):
    monkeypatch.setattr("cutonaut.cli.hardware", lambda: {"filters": []})
    assert main(["catalog", "--json"]) == 0
    assert len(capsys.readouterr().out.encode("utf-8")) < 400
    assert main(["catalog", "picture", "visual.blur", "--schema", "--example", "--check", "--json"]) == 0
    row = json.loads(capsys.readouterr().out)
    assert row["missing_ffmpeg_filters"] == ["gblur"]
    assert row["protocol_versions"] == ["1.1", "1.2"]
    assert "blur" not in capabilities({"filters": []})["features"]["composition"]["video_effects"]
    assert "blur" in capabilities({"filters": ["gblur"]})["features"]["composition"]["video_effects"]
    assert main(["catalog", "delivery", "delivery.stills", "--protocol", "1.1", "--json"]) != 0
    assert json.loads(capsys.readouterr().out)["errors"][0]["code"] == "CATALOG_VERSION"
