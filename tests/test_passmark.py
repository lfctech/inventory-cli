"""Regression tests for the DebugOS PassMark matcher port."""

from __future__ import annotations

import pytest

from inventory.core import passmark
from inventory.core.passmark import lookup_csv

pytestmark = pytest.mark.unit


def test_procman_i5_8250u_is_a_unique_exact_match() -> None:
    assert lookup_csv("Intel(R) Core(TM) i5-8250U CPU @ 1.60GHz") == {
        "matched_cpu": "Intel Core i5-8250U @ 1.60GHz",
        "score": 5866,
        "confidence": 100,
    }


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("12th Gen Intel(R) Core(TM) i7-1265U", "intel core i7 1265u"),
        ("AMD Ryzen 5 5600X 6-Core Processor", "amd ryzen 5 5600x"),
        ("AMD Ryzen 7 PRO 4750U with Radeon Graphics", "amd ryzen 7 pro 4750u"),
        ("Intel(R) Xeon(R) CPU E5-2670 v2 @ 2.50GHz", "intel xeon e5 2670 v2 2 50ghz"),
    ],
)
def test_normalization_keeps_model_distinctions(raw: str, expected: str) -> None:
    assert passmark._normalize(raw) == expected


@pytest.fixture
def sample_cpus(monkeypatch: pytest.MonkeyPatch) -> None:
    rows = (
        ("Intel Core i5-10400 @ 2.90GHz", 12000),
        ("Intel Core i5-10400F @ 2.90GHz", 12100),
        ("Intel Core i5-10400F @ 2.90GHz CPU", 12090),
        ("AMD Ryzen 5 5600", 19000),
        ("AMD Ryzen 5 5600X", 20000),
        ("Dual AMD Ryzen 5 5600X", 30000),
    )
    monkeypatch.setattr(
        passmark,
        "_load_candidates",
        lambda: tuple(
            passmark._Candidate.from_row(name, score) for name, score in rows
        ),
    )


def test_exact_match_does_not_confuse_suffix_variants(sample_cpus: None) -> None:
    result = lookup_csv("Intel(R) Core i5-10400 CPU @ 2.90GHz")
    assert result is not None
    assert result["matched_cpu"] == "Intel Core i5-10400 @ 2.90GHz"
    assert result["confidence"] == 100


def test_duplicate_exact_matches_require_review(sample_cpus: None) -> None:
    result = lookup_csv("Intel Core i5-10400F @ 2.90GHz")
    assert result is not None
    assert result["confidence"] == 50


def test_exact_cpu_keeps_suffix_and_socket_count(sample_cpus: None) -> None:
    result = lookup_csv("AMD Ryzen 5 5600X 6-Core Processor")
    assert result == {"matched_cpu": "AMD Ryzen 5 5600X", "score": 20000, "confidence": 100}


def test_ambiguous_family_is_not_exact(sample_cpus: None) -> None:
    result = lookup_csv("Intel Core i5")
    assert result is not None
    assert result["confidence"] < 100


def test_tied_fuzzy_matches_score_lower() -> None:
    assert passmark._confidence(90, 90, 2) == 45
    assert passmark._confidence(90, 89, 1) < passmark._confidence(90, 75, 1)
    assert passmark._confidence(75, 20, 1) <= 40


def test_empty_cpu_does_not_suggest_a_match() -> None:
    assert lookup_csv(" CPU (TM) ") is None


def test_matching_keeps_non_latin_model_names() -> None:
    exact = lookup_csv("天玑900")
    assert exact is not None and exact["confidence"] == 100
    for query in ("赛扬900", "900"):
        result = lookup_csv(query)
        assert result is None or result["confidence"] < 100


@pytest.mark.parametrize("query", ["Intel Core i5-10400", "Intel Core i5-10400 @ 3.00GHz"])
def test_clock_discrepancy_prefers_correct_sku_and_requires_confirmation(query: str) -> None:
    result = lookup_csv(query)
    assert result is not None
    assert result["matched_cpu"] == "Intel Core i5-10400 @ 2.90GHz"
    assert result["confidence"] < 100


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("AMD Ryzen 5 3500U with Radeon(TM) Vega Mobile Gfx", "AMD Ryzen 5 3500U"),
        ("AMD Ryzen 5 PRO 2400GE w/ Radeon Vega Graphics", "AMD Ryzen 5 PRO 2400GE"),
        ("AMD Ryzen 3 PRO 3200GE w/ Radeon Vega Graphics", "AMD Ryzen 3 PRO 3200GE"),
        ("AMD A6-9225 RADEON R4, 5 COMPUTE CORES 2C+3G", "AMD A6-9225"),
        ("AMD Ryzen 7 7840U w/ Radeon 780M Graphics", "AMD Ryzen 7 7840U"),
        ("AMD Ryzen 5 7640U w/ Radeon 760M Graphics", "AMD Ryzen 5 7640U"),
        ("AMD A8-6410 APU with AMD Radeon R5 Graphics", "AMD A8-6410 APU"),
        ("AMD A10-5745M APU with Radeon(tm) HD Graphics", "AMD A10-5745M APU"),
    ],
)
def test_graphics_descriptions_preserve_the_exact_cpu(query: str, expected: str) -> None:
    result = lookup_csv(query)
    assert result is not None
    assert result["matched_cpu"] == expected
    assert result["confidence"] == 100


def test_virtual_machine_type_has_no_cpu_suggestion() -> None:
    assert lookup_csv(" ".join(["pc-q35-11.0"] * 4)) is None


@pytest.mark.parametrize("query", [
    "Intel Core i5-10400K @ 2.90GHz", "i5-8250U", "8250U",
    "Intel Core i7-10400", "AMD Ryzen 5 PRO 5600X",
])
def test_missing_model_does_not_offer_a_different_cpu(sample_cpus: None, query: str) -> None:
    assert lookup_csv(query) is None


@pytest.mark.parametrize("query", ["10400F", "Intel Core i5-10400F @ 2900 MHz 6 cores 12 threads"])
def test_partial_name_still_suggests_the_same_model(sample_cpus: None, query: str) -> None:
    result = lookup_csv(query)
    assert result is not None
    assert "i5-10400F" in result["matched_cpu"]
    assert result["confidence"] < 100


@pytest.mark.parametrize("sku", ["7730U", "3700U"])
@pytest.mark.parametrize("missing_pro", [False, True])
def test_missing_ryzen_edition_rejects_its_sibling(monkeypatch, sku: str, missing_pro: bool) -> None:
    standard = f"AMD Ryzen 7 {sku}"
    pro = f"AMD Ryzen 7 PRO {sku}"
    missing, available = (pro, standard) if missing_pro else (standard, pro)
    row = passmark._Candidate.from_row(available, 12000)
    monkeypatch.setattr(passmark, "_load_candidates", lambda: (row,))
    assert lookup_csv(f"{missing} with Radeon Graphics") is None
    assert lookup_csv(available) == {"matched_cpu": available, "score": 12000, "confidence": 100}


def test_xeon_firmware_zero_before_clock_keeps_the_original_sku() -> None:
    result = lookup_csv("Intel(R) Xeon(R) CPU E5-2690 0 @ 2.90GHz")
    assert result == {"matched_cpu": "Intel Xeon E5-2690 @ 2.90GHz", "score": 9740, "confidence": 100}

@pytest.mark.parametrize(("name", "expected"), [
    ("Intel(R) Core(TM)2 Duo CPU E8400 @ 3.00GHz", "Intel Core2 Duo E8400 @ 3.00GHz"),
    ("Intel Core 2 Quad Q6600 @ 2.40GHz", "Intel Core2 Quad Q6600 @ 2.40GHz"),
])
def test_core2_family_spelling(name: str, expected: str) -> None:
    result = lookup_csv(name)
    assert result is not None and result["matched_cpu"] == expected and result["confidence"] == 100


@pytest.mark.parametrize(("name", "score"), [("Rockchip RK3328", 319), ("rockchip,rk3328", 761)])
def test_literal_spelling_selects_which_duplicate_to_confirm(name: str, score: int) -> None:
    assert lookup_csv(name) == {"matched_cpu": name, "score": score, "confidence": 50}


@pytest.mark.parametrize(
    ("query", "model", "score", "confidence"),
    [
        ("Intel Xeon Gold 5415+", "Intel Xeon Gold 5415+", 24951, 100),
        ("AMD Ryzen 5 3500U with Radeon Vega 8 Graphics", "AMD Ryzen 5 3500U", 6943, 100),
        ("Intel Core i5-8250U with Intel UHD Graphics 620", "Intel Core i5-8250U @ 1.60GHz", 5866, 83),
        ("AMD Ryzen AI 9 HX 370 w/ Radeon 890M", "AMD Ryzen AI 9 HX 370", 35200, 100),
        ("Intel(R) Core(TM) i5 CPU M 460 @ 2.53GHz", "Intel Core i5-460M @ 2.53GHz", 1296, 100),
        ("Dual AMD EPYC 9654 Processor", "[Dual CPU] AMD EPYC 9654", 147224, 83),
        ("Apple M1 Pro 8-Core Processor", "Apple M1 Pro 8 Core 3200 MHz", 17186, 83),
    ],
)
def test_shared_debugos_matcher_regressions(
    query: str, model: str, score: int, confidence: int
) -> None:
    assert lookup_csv(query) == {
        "matched_cpu": model,
        "score": score,
        "confidence": confidence,
    }


@pytest.mark.parametrize(
    ("query", "wrong_variant"),
    [
        ("Mediatek Dimensity 9200+ (MT6985)", "Mediatek Dimensity 9200 (MT6985)"),
        ("Intel Xeon Gold 5415", "Intel Xeon Gold 5415+"),
    ],
)
def test_missing_plus_variant_does_not_suggest_its_sibling(
    monkeypatch: pytest.MonkeyPatch, query: str, wrong_variant: str
) -> None:
    row = passmark._Candidate.from_row(wrong_variant, 10000)
    monkeypatch.setattr(passmark, "_load_candidates", lambda: (row,))
    assert lookup_csv(query) is None


@pytest.mark.parametrize(
    ("query", "wrong_variant"),
    [
        ("Dual AMD EPYC 9654 Processor", "AMD EPYC 9654"),
        ("Apple M1 Pro 8-Core Processor", "Apple M1 Pro 10 Core 3200 MHz"),
        ("M1 Pro 8-Core Processor", "Apple M1 Pro 10 Core 3200 MHz"),
        ("CPU Apple M1 Pro 8-Core Processor", "Apple M1 Pro 10 Core 3200 MHz"),
        ("Quad AMD Opteron 6378 Processor", "AMD Opteron 6378"),
    ],
)
def test_missing_explicit_socket_or_core_variant_does_not_suggest_its_sibling(
    monkeypatch: pytest.MonkeyPatch, query: str, wrong_variant: str
) -> None:
    row = passmark._Candidate.from_row(wrong_variant, 10000)
    monkeypatch.setattr(passmark, "_load_candidates", lambda: (row,))
    assert lookup_csv(query) is None


@pytest.mark.parametrize("name", ["Intel Pentium Dual CPU E2180", "Dual Core Intel Pentium E2180"])
def test_dual_core_description_does_not_require_dual_sockets(name: str) -> None:
    assert "dual" not in passmark._identifiers(name)


@pytest.mark.parametrize(
    ("query", "model", "score"),
    [
        ("Intel Core i5-8250U with UHD Graphics 620", "Intel Core i5-8250U @ 1.60GHz", 5866),
        ("M1 Pro 8-Core Processor", "Apple M1 Pro 8 Core 3200 MHz", 17186),
        ("CPU Apple M1 Pro 8-Core Processor", "Apple M1 Pro 8 Core 3200 MHz", 17186),
        ("Quad AMD Opteron 6378 Processor", "[Quad CPU] AMD Opteron 6378", 13236),
    ],
)
def test_qualifier_aliases_offer_only_the_correct_catalog_model(
    query: str, model: str, score: int
) -> None:
    result = lookup_csv(query)
    assert result is not None
    assert result["matched_cpu"] == model
    assert result["score"] == score
    assert result["confidence"] < 100


@pytest.mark.parametrize("query", ["Intel Xeon Gold 5415 +", "Intel Xeon Gold 5415\N{FULLWIDTH PLUS SIGN}"])
def test_plus_suffix_aliases_keep_a_genuine_catalog_match(query: str) -> None:
    assert lookup_csv(query) == {
        "matched_cpu": "Intel Xeon Gold 5415+",
        "score": 24951,
        "confidence": 100,
    }


@pytest.mark.parametrize(
    "query", ["Mediatek Dimensity 9200 + (MT6985)", "Mediatek Dimensity 9200\N{FULLWIDTH PLUS SIGN} (MT6985)"]
)
def test_plus_suffix_aliases_do_not_match_a_bare_model(query: str) -> None:
    assert lookup_csv(query) is None


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("ZHAOXIN Z3-6540M@2.1 + GHz", "ZHAOXIN Z3-6540M@2.1+GHz"),
        ("AMD A6-9225 RADEON R4, 5 COMPUTE CORES 2C \N{FULLWIDTH PLUS SIGN} 3G", "AMD A6-9225"),
    ],
)
def test_plus_aliases_ignore_clocks_and_compute_core_counts(name: str, expected: str) -> None:
    result = lookup_csv(name)
    assert result is not None
    assert result["matched_cpu"] == expected
    assert result["confidence"] == 100
