"""Tier 2: CLI command tests for ``inventory assets``.

We exercise the typer command surface end-to-end with ``CliRunner``, but
mock the Snipe-IT HTTP layer via pytest-httpx. This catches integration
regressions between the CLI flow and the snipeit-python-api package
without standing up a real Snipe-IT.
"""

from __future__ import annotations

import base64
import json
import re

import pytest
from typer.testing import CliRunner

from inventory.main import app

from .conftest import TEST_URL, asset_payload, strip_ansi

pytestmark = pytest.mark.unit


# ── Lookup-flag validation ───────────────────────────────────────────────────


def test_get_requires_a_lookup_flag(
    runner: CliRunner, fake_env, reset_state, config_file
) -> None:
    result = runner.invoke(app, ["--config", str(config_file), "assets", "get"])
    assert result.exit_code == 1
    assert "Provide one of --id, --tag, or --serial" in result.stderr


def test_get_rejects_multiple_lookup_flags(
    runner: CliRunner, fake_env, reset_state, config_file
) -> None:
    result = runner.invoke(
        app,
        [
            "--config", str(config_file),
            "assets", "get",
            "--id", "1",
            "--tag", "LFC-1",
        ],
    )
    assert result.exit_code == 1
    assert "Provide only one of --id, --tag, or --serial" in result.stderr


# ── assets get ───────────────────────────────────────────────────────────────


def test_get_by_id_success_table_output(
    runner: CliRunner, fake_env, reset_state, config_file, httpx_mock
) -> None:
    httpx_mock.add_response(
        method="GET",
        url=f"{TEST_URL}/api/v1/hardware/1",
        json=asset_payload(asset_id=1, asset_tag="LFC-1042", name="Demo Laptop"),
    )
    result = runner.invoke(
        app,
        ["--config", str(config_file), "assets", "get", "--id", "1"],
    )
    assert result.exit_code == 0, result.stderr
    # Table output renders to stdout — assert key fields are present.
    assert "LFC-1042" in result.stdout
    assert "Demo Laptop" in result.stdout
    assert "Refurbished" in result.stdout  # status_label.name from default payload


def test_get_by_tag_uses_bytag_endpoint(
    runner: CliRunner, fake_env, reset_state, config_file, httpx_mock
) -> None:
    httpx_mock.add_response(
        method="GET",
        url=f"{TEST_URL}/api/v1/hardware/bytag/LFC-99",
        json=asset_payload(asset_id=99, asset_tag="LFC-99"),
    )
    result = runner.invoke(
        app,
        ["--config", str(config_file), "assets", "get", "--tag", "LFC-99"],
    )
    assert result.exit_code == 0, result.stderr
    assert "LFC-99" in result.stdout


def test_get_json_output_machine_readable(
    runner: CliRunner, fake_env, reset_state, config_file, httpx_mock
) -> None:
    httpx_mock.add_response(
        method="GET",
        url=f"{TEST_URL}/api/v1/hardware/1",
        json=asset_payload(
            asset_id=1,
            asset_tag="LFC-1",
            name="JSON Asset",
            custom_fields={
                "CPU": {"field": "_snipeit_cpu_1", "value": "i5-10400"},
                "CPU PassMark Score": {"field": "_snipeit_cpu_passmark_score_2", "value": "8000"},
                "RAM (GB)": {"field": "_snipeit_ram_gb_3", "value": "16"},
                "Storage (GB)": {"field": "_snipeit_storage_gb_4", "value": "512"},
                "Sale Price": {"field": "_snipeit_sale_price_5", "value": "175"},
                "Touchscreen": {"field": "_snipeit_touchscreen_6", "value": "0"},
            },
        ),
    )
    result = runner.invoke(
        app,
        ["--config", str(config_file), "--json", "assets", "get", "--id", "1"],
    )
    assert result.exit_code == 0, result.stderr
    payload = json.loads(strip_ansi(result.stdout))
    assert payload["id"] == 1
    assert payload["asset_tag"] == "LFC-1"
    assert payload["cpu"] == "i5-10400"
    assert payload["passmark"] == "8000"
    assert payload["ram"] == "16"
    assert payload["sale_price"] == "175"


def test_get_json_validation_error_is_machine_readable(
    runner: CliRunner, fake_env, reset_state, config_file
) -> None:
    result = runner.invoke(
        app,
        ["--config", str(config_file), "--json", "assets", "get"],
    )

    assert result.exit_code == 1
    assert json.loads(strip_ansi(result.stdout)) == {
        "error": "Provide one of --id, --tag, or --serial."
    }
    assert result.stderr == ""


def test_get_not_found_surfaces_friendly_error(
    runner: CliRunner, fake_env, reset_state, config_file, httpx_mock
) -> None:
    httpx_mock.add_response(
        method="GET",
        url=f"{TEST_URL}/api/v1/hardware/9999",
        status_code=404,
        json={"status": "error", "messages": "Asset not found"},
    )
    result = runner.invoke(
        app,
        ["--config", str(config_file), "assets", "get", "--id", "9999"],
    )
    assert result.exit_code == 1
    assert "Asset not found" in result.stderr


# ── assets create ────────────────────────────────────────────────────────────


def test_create_basic_no_custom_fields(
    runner: CliRunner, fake_env, reset_state, config_file, httpx_mock
) -> None:
    # Resolvers query list endpoints first.
    httpx_mock.add_response(
        method="GET",
        url=re.compile(r"^https://snipe\.example\.test/api/v1/models\b"),
        json={"total": 1, "rows": [{"id": 5, "name": "Latitude 5440"}]},
    )
    httpx_mock.add_response(
        method="GET",
        url=re.compile(r"^https://snipe\.example\.test/api/v1/statuslabels\b"),
        json={"total": 1, "rows": [{"id": 9, "name": "Ready"}]},
    )
    # POST /hardware returns the created asset (envelope shape).
    httpx_mock.add_response(
        method="POST",
        url=f"{TEST_URL}/api/v1/hardware",
        json={"status": "success", "payload": asset_payload(asset_id=42, asset_tag="LFC-42")},
    )

    result = runner.invoke(
        app,
        [
            "--config", str(config_file),
            "assets", "create",
            "--model", "Latitude 5440",
            "--status", "Ready",
        ],
    )
    assert result.exit_code == 0, result.stderr
    assert "Asset created" in result.stdout
    assert "LFC-42" in result.stdout

    # Verify the POST body contained the resolved IDs.
    posts = [r for r in httpx_mock.get_requests() if r.method == "POST"]
    assert len(posts) == 1
    body = json.loads(posts[0].content)
    assert body == {"status_id": 9, "model_id": 5}


def test_create_creates_missing_model_when_requested(
    runner: CliRunner, fake_env, reset_state, config_file, httpx_mock
) -> None:
    httpx_mock.add_response(
        method="GET",
        url=re.compile(r"^https://snipe\.example\.test/api/v1/models\b"),
        json={"total": 0, "rows": []},
    )
    httpx_mock.add_response(
        method="GET",
        url=re.compile(r"^https://snipe\.example\.test/api/v1/categories\b"),
        json={"total": 1, "rows": [{"id": 3, "name": "Laptop"}]},
    )
    httpx_mock.add_response(
        method="GET",
        url=re.compile(r"^https://snipe\.example\.test/api/v1/manufacturers\b"),
        json={"total": 1, "rows": [{"id": 4, "name": "Dell"}]},
    )
    httpx_mock.add_response(
        method="POST",
        url=f"{TEST_URL}/api/v1/models",
        json={"status": "success", "payload": {"id": 11, "name": "Latitude 5450"}},
    )
    httpx_mock.add_response(
        method="GET",
        url=re.compile(r"^https://snipe\.example\.test/api/v1/statuslabels\b"),
        json={"total": 1, "rows": [{"id": 9, "name": "Ready"}]},
    )
    httpx_mock.add_response(
        method="POST",
        url=f"{TEST_URL}/api/v1/hardware",
        json={"status": "success", "payload": asset_payload(asset_id=42, asset_tag="LFC-42")},
    )

    result = runner.invoke(
        app,
        [
            "--config", str(config_file),
            "assets", "create",
            "--model", "Latitude 5450",
            "--status", "Ready",
            "--create-model",
            "--category", "Laptop",
            "--manufacturer", "Dell",
        ],
    )

    assert result.exit_code == 0, result.stderr
    assert "Model created" in result.stdout

    posts = [r for r in httpx_mock.get_requests() if r.method == "POST"]
    assert len(posts) == 2
    model_body = json.loads(posts[0].content)
    assert model_body == {
        "name": "Latitude 5450",
        "category_id": 3,
        "manufacturer_id": 4,
    }
    asset_body = json.loads(posts[1].content)
    assert asset_body == {"status_id": 9, "model_id": 11}


def test_create_model_requires_category_and_manufacturer_for_missing_model(
    runner: CliRunner, fake_env, reset_state, config_file, httpx_mock
) -> None:
    httpx_mock.add_response(
        method="GET",
        url=re.compile(r"^https://snipe\.example\.test/api/v1/models\b"),
        json={"total": 0, "rows": []},
    )

    result = runner.invoke(
        app,
        [
            "--config", str(config_file),
            "assets", "create",
            "--model", "Latitude 5450",
            "--status", "Ready",
            "--create-model",
            "--category", "Laptop",
        ],
    )

    assert result.exit_code == 1
    assert "--manufacturer is required" in strip_ansi(result.stderr)
    assert not [r for r in httpx_mock.get_requests() if r.method == "POST"]


def test_create_with_custom_fields_full_flow(
    runner: CliRunner, fake_env, reset_state, config_file, httpx_mock
) -> None:
    """Create + refresh + set_custom_field + save end-to-end.

    Mirrors the v0.4.0 staging contract: the POST returns an asset with
    null/empty custom_fields; refresh() pulls the populated read shape;
    save() PATCHes the staged column-name keys.
    """
    httpx_mock.add_response(
        method="GET",
        url=re.compile(r"^https://snipe\.example\.test/api/v1/models\b"),
        json={"total": 1, "rows": [{"id": 5, "name": "Latitude 5440"}]},
    )
    httpx_mock.add_response(
        method="GET",
        url=re.compile(r"^https://snipe\.example\.test/api/v1/statuslabels\b"),
        json={"total": 1, "rows": [{"id": 9, "name": "Ready"}]},
    )
    httpx_mock.add_response(
        method="POST",
        url=f"{TEST_URL}/api/v1/hardware",
        json={"status": "success", "payload": {"id": 100, "asset_tag": "LFC-100"}},
    )
    # asset.refresh() — fetches /hardware/100 and populates custom_fields.
    httpx_mock.add_response(
        method="GET",
        url=f"{TEST_URL}/api/v1/hardware/100",
        json=asset_payload(asset_id=100, asset_tag="LFC-100"),
    )
    # asset.save() PATCHes the staged custom field columns.
    httpx_mock.add_response(
        method="PATCH",
        url=f"{TEST_URL}/api/v1/hardware/100",
        json={"status": "success", "payload": asset_payload(asset_id=100, asset_tag="LFC-100")},
    )

    result = runner.invoke(
        app,
        [
            "--config", str(config_file),
            "assets", "create",
            "--model", "Latitude 5440",
            "--status", "Ready",
            "--cpu", "i5-10400",
            "--ram", "16",
            "--storage", "512",
            "--touch-screen",
        ],
    )
    assert result.exit_code == 0, result.stderr
    assert "LFC-100" in result.stdout

    patches = [r for r in httpx_mock.get_requests() if r.method == "PATCH"]
    assert len(patches) == 1
    body = json.loads(patches[0].content)
    # Custom-field PATCH uses the underlying _snipeit_<col> keys.
    assert body["_snipeit_cpu_1"] == "i5-10400"
    assert body["_snipeit_ram_gb_3"] == "16"
    assert body["_snipeit_storage_gb_4"] == "512"
    assert body["_snipeit_touchscreen_6"] == "1"


def test_create_partial_success_when_save_fails(
    runner: CliRunner, fake_env, reset_state, config_file, httpx_mock
) -> None:
    """If create succeeds but the post-create save fails, the CLI tells
    the user the asset exists and how to recover — does not crash."""
    httpx_mock.add_response(
        method="GET",
        url=re.compile(r"^https://snipe\.example\.test/api/v1/models\b"),
        json={"total": 1, "rows": [{"id": 5, "name": "Latitude 5440"}]},
    )
    httpx_mock.add_response(
        method="GET",
        url=re.compile(r"^https://snipe\.example\.test/api/v1/statuslabels\b"),
        json={"total": 1, "rows": [{"id": 9, "name": "Ready"}]},
    )
    httpx_mock.add_response(
        method="POST",
        url=f"{TEST_URL}/api/v1/hardware",
        json={"status": "success", "payload": {"id": 200, "asset_tag": "LFC-200"}},
    )
    httpx_mock.add_response(
        method="GET",
        url=f"{TEST_URL}/api/v1/hardware/200",
        json=asset_payload(asset_id=200, asset_tag="LFC-200"),
    )
    # PATCH fails with a server error.
    httpx_mock.add_response(
        method="PATCH",
        url=f"{TEST_URL}/api/v1/hardware/200",
        status_code=500,
        json={"status": "error", "messages": "boom"},
    )

    result = runner.invoke(
        app,
        [
            "--config", str(config_file),
            "assets", "create",
            "--model", "Latitude 5440",
            "--status", "Ready",
            "--cpu", "i5-10400",
        ],
    )
    assert result.exit_code == 1
    # Rich may colour-style numbers/markup, breaking literal substring matches;
    # strip ANSI so we assert against the human-visible content.
    assert "inventory assets update --id 200" in strip_ansi(result.stderr)


# ── assets update ────────────────────────────────────────────────────────────


def test_update_no_changes_warns_and_exits_zero(
    runner: CliRunner, fake_env, reset_state, config_file, httpx_mock
) -> None:
    httpx_mock.add_response(
        method="GET",
        url=f"{TEST_URL}/api/v1/hardware/1",
        json=asset_payload(asset_id=1),
    )
    result = runner.invoke(
        app,
        ["--config", str(config_file), "assets", "update", "--id", "1"],
    )
    assert result.exit_code == 0, result.stderr
    assert "No fields to update" in result.stderr


def test_update_no_changes_json_is_machine_readable(
    runner: CliRunner, fake_env, reset_state, config_file, httpx_mock
) -> None:
    httpx_mock.add_response(
        method="GET",
        url=f"{TEST_URL}/api/v1/hardware/1",
        json=asset_payload(asset_id=1),
    )

    result = runner.invoke(
        app,
        ["--config", str(config_file), "--json", "assets", "update", "--id", "1"],
    )

    assert result.exit_code == 0, result.stderr
    assert json.loads(strip_ansi(result.stdout)) == {
        "status": "warning",
        "message": "No fields to update.",
    }
    assert result.stderr == ""


def test_update_name_and_custom_field_patches_both(
    runner: CliRunner, fake_env, reset_state, config_file, httpx_mock
) -> None:
    httpx_mock.add_response(
        method="GET",
        url=f"{TEST_URL}/api/v1/hardware/1",
        json=asset_payload(asset_id=1, name="Old Name"),
    )
    httpx_mock.add_response(
        method="PATCH",
        url=f"{TEST_URL}/api/v1/hardware/1",
        json={"status": "success", "payload": asset_payload(asset_id=1, name="New Name")},
    )

    result = runner.invoke(
        app,
        [
            "--config", str(config_file),
            "assets", "update",
            "--id", "1",
            "--name", "New Name",
            "--ram", "32",
        ],
    )
    assert result.exit_code == 0, result.stderr

    patches = [r for r in httpx_mock.get_requests() if r.method == "PATCH"]
    assert len(patches) == 1
    body = json.loads(patches[0].content)
    assert body["name"] == "New Name"
    assert body["_snipeit_ram_gb_3"] == "32"


# ── assets price ─────────────────────────────────────────────────────────────


def test_price_uses_existing_passmark_in_inventory(
    runner: CliRunner, fake_env, reset_state, config_file, httpx_mock
) -> None:
    """Source 2 of the PassMark resolution chain: existing value in Snipe-IT."""
    httpx_mock.add_response(
        method="GET",
        url=f"{TEST_URL}/api/v1/hardware/1",
        json=asset_payload(
            asset_id=1,
            asset_tag="LFC-1",
            custom_fields={
                "CPU": {"field": "_snipeit_cpu_1", "value": "i5-10400"},
                "CPU PassMark Score": {"field": "_snipeit_cpu_passmark_score_2", "value": "8000"},
                "RAM (GB)": {"field": "_snipeit_ram_gb_3", "value": "16"},
                "Storage (GB)": {"field": "_snipeit_storage_gb_4", "value": "512"},
                "Sale Price": {"field": "_snipeit_sale_price_5", "value": ""},
                "Touchscreen": {"field": "_snipeit_touchscreen_6", "value": "0"},
            },
        ),
    )
    httpx_mock.add_response(
        method="PATCH",
        url=f"{TEST_URL}/api/v1/hardware/1",
        json={"status": "success", "payload": asset_payload(asset_id=1)},
    )
    result = runner.invoke(
        app,
        ["--config", str(config_file), "assets", "price", "--id", "1"],
    )
    assert result.exit_code == 0, result.stderr
    assert "$175" in result.stdout  # 8 + 3 + 4 = 15 → tier $175

    patches = [r for r in httpx_mock.get_requests() if r.method == "PATCH"]
    assert len(patches) == 1
    body = json.loads(patches[0].content)
    # Price must round-trip back into Snipe-IT under the expected column.
    assert body["_snipeit_sale_price_5"] == "175"
    # The PassMark value (8000) already matches what's on the server, so
    # snipeit-python-api v0.4.0's set_custom_field cancels the noop stage —
    # only sale_price ends up in the PATCH body.
    assert "_snipeit_cpu_passmark_score_2" not in body


def test_price_dry_run_does_not_patch(
    runner: CliRunner, fake_env, reset_state, config_file, httpx_mock
) -> None:
    httpx_mock.add_response(
        method="GET",
        url=f"{TEST_URL}/api/v1/hardware/1",
        json=asset_payload(
            asset_id=1,
            custom_fields={
                "CPU": {"field": "_snipeit_cpu_1", "value": "i5-10400"},
                "CPU PassMark Score": {"field": "_snipeit_cpu_passmark_score_2", "value": "8000"},
                "RAM (GB)": {"field": "_snipeit_ram_gb_3", "value": "16"},
                "Storage (GB)": {"field": "_snipeit_storage_gb_4", "value": "512"},
                "Sale Price": {"field": "_snipeit_sale_price_5", "value": ""},
                "Touchscreen": {"field": "_snipeit_touchscreen_6", "value": "0"},
            },
        ),
    )
    result = runner.invoke(
        app,
        ["--config", str(config_file), "assets", "price", "--id", "1", "--dry-run"],
    )
    assert result.exit_code == 0, result.stderr
    assert "Dry run" in result.stdout
    # No PATCH should have been attempted.
    assert not [r for r in httpx_mock.get_requests() if r.method == "PATCH"]


def test_price_passmark_override_takes_priority(
    runner: CliRunner, fake_env, reset_state, config_file, httpx_mock
) -> None:
    """Source 1 of the PassMark resolution chain: --passmark CLI override."""
    httpx_mock.add_response(
        method="GET",
        url=f"{TEST_URL}/api/v1/hardware/1",
        json=asset_payload(
            asset_id=1,
            custom_fields={
                "CPU": {"field": "_snipeit_cpu_1", "value": "i5-10400"},
                # Existing value should be ignored when --passmark is supplied.
                "CPU PassMark Score": {"field": "_snipeit_cpu_passmark_score_2", "value": "1000"},
                "RAM (GB)": {"field": "_snipeit_ram_gb_3", "value": "16"},
                "Storage (GB)": {"field": "_snipeit_storage_gb_4", "value": "512"},
                "Sale Price": {"field": "_snipeit_sale_price_5", "value": ""},
                "Touchscreen": {"field": "_snipeit_touchscreen_6", "value": "0"},
            },
        ),
    )
    httpx_mock.add_response(
        method="PATCH",
        url=f"{TEST_URL}/api/v1/hardware/1",
        json={"status": "success", "payload": asset_payload(asset_id=1)},
    )
    result = runner.invoke(
        app,
        [
            "--config", str(config_file),
            "assets", "price",
            "--id", "1",
            "--passmark", "20000",
        ],
    )
    assert result.exit_code == 0, result.stderr
    # 20 + 3 + 4 = 27 → tier $250.
    assert "$250" in result.stdout

    patches = [r for r in httpx_mock.get_requests() if r.method == "PATCH"]
    body = json.loads(patches[0].content)
    assert body["_snipeit_cpu_passmark_score_2"] == "20000"


def test_price_missing_ram_in_asset_errors_out(
    runner: CliRunner, fake_env, reset_state, config_file, httpx_mock
) -> None:
    httpx_mock.add_response(
        method="GET",
        url=f"{TEST_URL}/api/v1/hardware/1",
        json=asset_payload(
            asset_id=1,
            custom_fields={
                "CPU": {"field": "_snipeit_cpu_1", "value": "i5-10400"},
                "CPU PassMark Score": {"field": "_snipeit_cpu_passmark_score_2", "value": "8000"},
                "RAM (GB)": {"field": "_snipeit_ram_gb_3", "value": ""},
                "Storage (GB)": {"field": "_snipeit_storage_gb_4", "value": "512"},
                "Sale Price": {"field": "_snipeit_sale_price_5", "value": ""},
                "Touchscreen": {"field": "_snipeit_touchscreen_6", "value": "0"},
            },
        ),
    )
    result = runner.invoke(
        app,
        ["--config", str(config_file), "assets", "price", "--id", "1"],
    )
    assert result.exit_code == 1
    assert "no RAM value" in result.stderr.lower() or "ram" in result.stderr.lower()


@pytest.mark.parametrize(
    ("cpu_name", "confidence"),
    [
        ("Unknown-Super-CPU-3000", None),
        ("Mediatek Dimensity 9200+ (MT6985)", None),
        ("Mediatek Dimensity 9200 + (MT6985)", None),
        ("Mediatek Dimensity 9200\N{FULLWIDTH PLUS SIGN} (MT6985)", None),
        ("Unknown-Super-CPU-3000", 91),
    ],
)
def test_price_unresolved_passmark_errors_out(
    runner: CliRunner, fake_env, reset_state, config_file, httpx_mock, monkeypatch,
    cpu_name: str, confidence: int | None,
) -> None:
    # Even a suggestion above the old 80% threshold must not be written on decline.
    if confidence is not None:
        monkeypatch.setattr(
            "inventory.commands.assets.lookup_csv",
            lambda _: {"score": 8000, "matched_cpu": "Some CPU", "confidence": confidence},
        )
    httpx_mock.add_response(
        method="GET",
        url=f"{TEST_URL}/api/v1/hardware/1",
        json=asset_payload(
            asset_id=1,
            custom_fields={
                "CPU": {"field": "_snipeit_cpu_1", "value": cpu_name},
                "CPU PassMark Score": {"field": "_snipeit_cpu_passmark_score_2", "value": ""},
                "RAM (GB)": {"field": "_snipeit_ram_gb_3", "value": "16"},
                "Storage (GB)": {"field": "_snipeit_storage_gb_4", "value": "512"},
                "Sale Price": {"field": "_snipeit_sale_price_5", "value": ""},
                "Touchscreen": {"field": "_snipeit_touchscreen_6", "value": "0"},
            },
        ),
    )
    result = runner.invoke(
        app,
        ["--config", str(config_file), "assets", "price", "--id", "1"],
        input="n\n",
    )
    assert result.exit_code == 1
    assert "could not resolve passmark score" in result.stderr.lower()
    assert ("Accept this match?" in result.output) == (confidence is not None)
    assert not any(r.method == "PATCH" for r in httpx_mock.get_requests())


def test_price_procman_cpu_auto_accepts_without_renaming(
    runner: CliRunner, fake_env, reset_state, config_file, httpx_mock
) -> None:
    cpu_name = "Intel(R) Core(TM) i5-8250U CPU @ 1.60GHz"
    asset = asset_payload(
        asset_id=1,
        asset_tag="LFC-1",
        custom_fields={
            "CPU": {"field": "_snipeit_cpu_1", "value": cpu_name},
            "CPU PassMark Score": {"field": "_snipeit_cpu_passmark_score_2", "value": ""},
            "RAM (GB)": {"field": "_snipeit_ram_gb_3", "value": "16"},
            "Storage (GB)": {"field": "_snipeit_storage_gb_4", "value": "512"},
            "Sale Price": {"field": "_snipeit_sale_price_5", "value": ""},
            "Touchscreen": {"field": "_snipeit_touchscreen_6", "value": "0"},
        },
    )
    url = f"{TEST_URL}/api/v1/hardware/1"
    httpx_mock.add_response(method="GET", url=url, json=asset)
    httpx_mock.add_response(method="PATCH", url=url, json={"status": "success", "payload": asset})

    result = runner.invoke(
        app, ["--config", str(config_file), "--json", "assets", "price", "--id", "1"]
    )

    assert result.exit_code == 0, result.output
    payload = json.loads(strip_ansi(result.stdout))
    assert payload["passmark_source"] == "csv_auto"
    assert payload["passmark_score"] == 5866
    assert "Accept this match?" not in result.stderr
    patch = next(r for r in httpx_mock.get_requests() if r.method == "PATCH")
    body = json.loads(patch.content)
    assert body["_snipeit_cpu_passmark_score_2"] == "5866"
    assert "_snipeit_cpu_1" not in body


def test_price_json_prompt_does_not_corrupt_stdout(
    runner: CliRunner, fake_env, reset_state, config_file, httpx_mock, monkeypatch
) -> None:
    httpx_mock.add_response(
        method="GET",
        url=f"{TEST_URL}/api/v1/hardware/1",
        json=asset_payload(
            asset_id=1,
            asset_tag="LFC-1",
            custom_fields={
                "CPU": {"field": "_snipeit_cpu_1", "value": "Unknown-Super-CPU-3000"},
                "CPU PassMark Score": {"field": "_snipeit_cpu_passmark_score_2", "value": ""},
                "RAM (GB)": {"field": "_snipeit_ram_gb_3", "value": "16"},
                "Storage (GB)": {"field": "_snipeit_storage_gb_4", "value": "512"},
                "Sale Price": {"field": "_snipeit_sale_price_5", "value": ""},
                "Touchscreen": {"field": "_snipeit_touchscreen_6", "value": "0"},
            },
        ),
    )
    monkeypatch.setattr(
        "inventory.commands.assets.lookup_csv",
        lambda _: {"score": 8000, "matched_cpu": "Some CPU", "confidence": 1},
    )

    result = runner.invoke(
        app,
        ["--config", str(config_file), "--json", "assets", "price", "--id", "1", "--dry-run"],
        input="y\n",
    )

    assert result.exit_code == 0, result.stderr
    payload = json.loads(strip_ansi(result.stdout))
    assert payload["passmark_source"] == "csv_confirmed"
    assert "Accept this match?" in strip_ansi(result.stderr)


# ── version subcommand ───────────────────────────────────────────────────────


def test_version_command(runner: CliRunner) -> None:
    result = runner.invoke(app, ["version"])
    assert result.exit_code == 0
    assert result.stdout.startswith("inventory ")


def test_version_flag(runner: CliRunner) -> None:
    result = runner.invoke(app, ["--version"])
    assert result.exit_code == 0
    assert result.stdout.startswith("inventory ")


# ── files download: filename recovery ────────────────────────────────────────


def test_download_recovers_filename_from_list_files(
    runner: CliRunner, fake_env, reset_state, config_file, httpx_mock, tmp_path, monkeypatch
) -> None:
    """When --output is omitted, download probes list_files to recover the original filename."""
    monkeypatch.chdir(tmp_path)

    httpx_mock.add_response(
        method="GET",
        url=f"{TEST_URL}/api/v1/hardware/1",
        json=asset_payload(asset_id=1),
    )
    httpx_mock.add_response(
        method="GET",
        url=f"{TEST_URL}/api/v1/hardware/1/files",
        json={"total": 1, "rows": [{"id": 42, "filename": "report.pdf"}]},
    )
    httpx_mock.add_response(
        method="GET",
        url=f"{TEST_URL}/api/v1/hardware/1/files/42",
        content=b"%PDF-fake",
    )

    result = runner.invoke(
        app,
        ["--config", str(config_file), "assets", "files", "download", "--id", "1", "--file-id", "42"],
    )
    assert result.exit_code == 0, result.stderr
    assert "report.pdf" in result.stdout or "report.pdf" in result.stderr


def test_download_falls_back_to_synthetic_name_when_list_fails(
    runner: CliRunner, fake_env, reset_state, config_file, httpx_mock, tmp_path, monkeypatch
) -> None:
    """When list_files fails, download uses a synthetic <file_id>_download name."""
    monkeypatch.chdir(tmp_path)

    httpx_mock.add_response(
        method="GET",
        url=f"{TEST_URL}/api/v1/hardware/1",
        json=asset_payload(asset_id=1),
    )
    httpx_mock.add_response(
        method="GET",
        url=f"{TEST_URL}/api/v1/hardware/1/files",
        json={"total": 0, "rows": []},
    )
    httpx_mock.add_response(
        method="GET",
        url=f"{TEST_URL}/api/v1/hardware/1/files/99",
        content=b"data",
    )

    result = runner.invoke(
        app,
        ["--config", str(config_file), "assets", "files", "download", "--id", "1", "--file-id", "99"],
    )
    assert result.exit_code == 0, result.stderr
    assert "99_download" in result.stdout or "99_download" in result.stderr


# ── files upload: file-existence validation ──────────────────────────────────


def test_upload_rejects_nonexistent_file(
    runner: CliRunner, fake_env, reset_state, config_file, httpx_mock
) -> None:
    """Upload exits with an error before hitting the API if a file doesn't exist."""
    result = runner.invoke(
        app,
        ["--config", str(config_file), "assets", "files", "upload", "--id", "1", "/no/such/file.txt"],
    )
    assert result.exit_code == 1
    assert "not found" in result.stderr.lower() or "not found" in strip_ansi(result.stderr).lower()
    # No requests should have been made (file check happens before API calls).
    assert not httpx_mock.get_requests()


def test_file_delete_json_prompt_does_not_corrupt_stdout(
    runner: CliRunner, fake_env, reset_state, config_file, httpx_mock
) -> None:
    httpx_mock.add_response(
        method="GET",
        url=f"{TEST_URL}/api/v1/hardware/1",
        json=asset_payload(asset_id=1),
    )
    httpx_mock.add_response(
        method="DELETE",
        url=f"{TEST_URL}/api/v1/hardware/1/files/42/delete",
        json={"status": "success"},
    )

    result = runner.invoke(
        app,
        [
            "--config", str(config_file),
            "--json",
            "assets",
            "files",
            "delete",
            "--id", "1",
            "--file-id", "42",
        ],
        input="y\n",
    )

    assert result.exit_code == 0, result.stderr
    assert json.loads(strip_ansi(result.stdout)) == {"status": "success"}
    assert "delete file 42" in strip_ansi(result.stderr)


@pytest.mark.parametrize("response_format", ["json", "pdf"])
def test_label_by_serial_saves_exact_pdf(
    runner: CliRunner,
    fake_env,
    reset_state,
    config_file,
    httpx_mock,
    tmp_path,
    response_format: str,
) -> None:
    pdf = b"%PDF-1.7\n\x00\xfflabel fixture\n%%EOF\n"
    httpx_mock.add_response(
        method="GET",
        url=f"{TEST_URL}/api/v1/hardware/byserial/7YPNP32",
        json={
            "total": 1,
            "rows": [asset_payload(asset_id=1015, asset_tag="001639", serial="7YPNP32")],
        },
    )
    response = (
        {"json": {"status": "success", "payload": {"pdf": base64.b64encode(pdf).decode("ascii")}}}
        if response_format == "json"
        else {"content": pdf, "headers": {"Content-Type": "application/pdf"}}
    )
    httpx_mock.add_response(
        method="POST",
        url=f"{TEST_URL}/api/v1/hardware/labels",
        **response,
    )
    output = tmp_path / "nested" / "label.pdf"
    result = runner.invoke(
        app,
        [
            "--config",
            str(config_file),
            "assets",
            "label",
            "--serial",
            "7YPNP32",
            "--output",
            str(output),
        ],
    )
    assert result.exit_code == 0, result.stderr
    assert output.read_bytes() == pdf
    request = httpx_mock.get_requests()[-1]
    assert json.loads(request.content) == {"asset_tags": ["001639"]}
    assert request.headers["Accept"] == "application/pdf, application/json"


@pytest.mark.parametrize(
    "status,body",
    [
        (500, {"message": "Server Error"}),
        (200, {"status": "error", "payload": None}),
        (200, {"status": "success", "payload": {"pdf": "SGVsbG8="}}),
    ],
)
def test_label_errors_fail_without_overwriting(
    runner: CliRunner,
    fake_env,
    reset_state,
    config_file,
    httpx_mock,
    tmp_path,
    status: int,
    body: dict,
) -> None:
    httpx_mock.add_response(
        method="GET",
        url=f"{TEST_URL}/api/v1/hardware/1",
        json=asset_payload(asset_id=1),
    )
    httpx_mock.add_response(
        method="POST",
        url=f"{TEST_URL}/api/v1/hardware/labels",
        status_code=status,
        json=body,
    )
    output = tmp_path / "label.pdf"
    output.write_bytes(b"previous label")
    result = runner.invoke(
        app,
        [
            "--config",
            str(config_file),
            "assets",
            "label",
            "--id",
            "1",
            "--output",
            str(output),
        ],
    )
    assert result.exit_code == 1
    assert "Error:" in result.stderr
    assert output.read_bytes() == b"previous label"
