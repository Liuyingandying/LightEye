# -*- coding: utf-8 -*-
"""Provider-adapter serialization and profile isolation (offline fixtures)."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.provider import OdaProvider, credential_ref_for  # noqa: E402
from app.zcode_adapter import MODEL_CAPABILITY_PRESETS, ZCodeProviderAdapter  # noqa: E402
from app.zcode_profiles import ZCodeProfileManager  # noqa: E402

PROVIDER = OdaProvider("example-provider", "openai-chat-completions",
                       "https://provider.example.invalid/v1", "example-model",
                       "keyring:LightEye/provider:example-provider")
FAKE_KEY = "sk-test-DUMMY-KEY-0123456789"
BUILTIN = Path(__file__).parent / "fixtures" / "zcode-builtin.json"


@pytest.fixture(scope="module", autouse=True)
def _builtin_catalog(tmp_path_factory):
    global BUILTIN
    path = tmp_path_factory.mktemp("provider-adapter") / "zcode-builtin.json"
    path.write_text('{"schemaVersion":1,"providers":[]}', encoding="utf-8")
    BUILTIN = path


def _adapter(**kwargs) -> ZCodeProviderAdapter:
    return ZCodeProviderAdapter(PROVIDER, FAKE_KEY, builtin_catalog=BUILTIN, **kwargs)


def test_no_unverified_provider_capability_presets_are_shipped():
    assert MODEL_CAPABILITY_PRESETS == {}


def test_default_model_config_does_not_infer_capabilities():
    rule = _adapter().build_personal_config()["config"][
        "modelConfigRules"]["providerModelRules"][0]
    assert rule["config"]["properties"] == {"contextWindow": 1000000}
    assert rule["config"]["optionSpecs"] == {}


def test_explicit_capabilities_are_serialized_without_claiming_support():
    supplied = {
        "properties": {"supportsJsonSchemaOutput": True},
        "optionSpecs": {"reasoningLevel": {"values": ["low", "medium", "high"]}},
    }
    rule = _adapter(model_capabilities=supplied).build_personal_config()["config"][
        "modelConfigRules"]["providerModelRules"][0]
    assert rule["config"]["properties"] == {
        "contextWindow": 1000000, "supportsJsonSchemaOutput": True}
    assert rule["config"]["optionSpecs"] == supplied["optionSpecs"]


def test_custom_display_name_keeps_configured_identity():
    cfg = _adapter(provider_display_name="Example provider").build_personal_config()["config"]
    rule = cfg["providerConfigRules"]["providerRules"][0]
    assert rule["providerId"] == "example-provider"
    assert rule["providerName"] == "Example provider"
    assert cfg["defaultModelSelection"] == {
        "providerId": "example-provider", "modelId": "example-model"}


def test_custom_profile_group_allowed_and_isolated(tmp_path):
    manager = ZCodeProfileManager(tmp_path)
    profile = manager.prepare_for_run("P37_adapter_probe", PROVIDER, FAKE_KEY)
    assert profile.group == "P37_adapter_probe"
    assert profile.home.parent.name == "P37_adapter_probe"
    assert Path(profile.personal_config).exists()
    info = manager.cleanup("P37_adapter_probe")
    assert info["exists_after"] is False


@pytest.mark.parametrize("bad", ["../evil", "a b", "", "x" * 40])
def test_illegal_profile_group_rejected(tmp_path, bad):
    with pytest.raises(ValueError):
        ZCodeProfileManager(tmp_path).profile(bad)


def test_credential_ref_uses_keyring_when_present():
    class S:
        _keyring_get = staticmethod(lambda: "stored-secret")
    assert credential_ref_for(S()).startswith("keyring:")


def test_credential_ref_falls_back_to_dpapi():
    class S:
        _keyring_get = staticmethod(lambda: None)
    assert credential_ref_for(S()).startswith("dpapi:")


def test_unregistered_capability_hint_is_ignored_and_key_stays_out_of_manifest(tmp_path):
    manager = ZCodeProfileManager(tmp_path)
    profile = manager.prepare_for_run(
        "P37_adapter_probe", PROVIDER, FAKE_KEY,
        preset="unregistered-provider/unverified-model")
    manifest = (tmp_path / "manifests" / "profile_P37_adapter_probe.json").read_text(
        encoding="utf-8")
    config = Path(profile.personal_config).read_text(encoding="utf-8")
    assert FAKE_KEY not in manifest
    assert FAKE_KEY in config
    assert '"optionSpecs": {}' in config
    manager.cleanup("P37_adapter_probe")
