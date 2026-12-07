from collections.abc import Callable
from dataclasses import asdict
from urllib.parse import urlsplit

from pydantic import ValidationError

from .classification import relocation_context
from .provider import Hint, ProviderConfig, build_provider
from .store import Store


def config_for(store: Store) -> ProviderConfig:
    entry = store.private_setting("owner-provider-configuration")
    if entry:
        try:
            return ProviderConfig.model_validate(entry)
        except ValidationError:
            # Keep existing databases usable while the owner reviews a legacy endpoint.
            pass
    return ProviderConfig()


def public_config(config: ProviderConfig) -> dict:
    return {"provider": config.provider, "model": config.model, "host": urlsplit(config.base_url or "").hostname,
            "credential_environment_variable": config.api_key_env, "labels_allowed": config.allow_remote_labels}


def configure(store: Store, ask: Callable[[str], str] = input) -> dict:
    previous = config_for(store)
    choice = ask("Provider (offline, openai-compatible, groq, gemini, ollama; Enter keeps current): ").strip() or previous.provider
    if choice == "offline":
        config = ProviderConfig()
    else:
        defaults = {"openai-compatible": "https://api.openai.com/v1", "groq": "https://api.groq.com/openai/v1",
                    "gemini": "https://generativelanguage.googleapis.com/v1beta/openai", "ollama": "http://127.0.0.1:11434/v1"}
        if choice not in defaults:
            raise ValueError("Choose a supported inference provider")
        default = defaults[choice]
        base = ask(f"Provider base URL (Enter uses {default}): ").strip() or default
        model = ask("Model name: ").strip()
        credential = {"api.openai.com": "OPENAI_API_KEY", "api.groq.com": "GROQ_API_KEY", "generativelanguage.googleapis.com": "GEMINI_API_KEY"}
        hint = credential.get(urlsplit(base).hostname or "", "")
        env = ask(f"Credential environment variable name, without its value (Enter uses {hint or 'none'}): ").strip() or hint or None
        remote = urlsplit(base).hostname not in {"127.0.0.1", "::1", "localhost"}
        disclosure = not remote or ask("Allow this provider to receive short field labels without candidate data [y/N]? ").strip().lower() == "y"
        config = ProviderConfig(provider=choice, model=model, base_url=base, api_key_env=env, allow_remote_labels=disclosure)
    store.set_private_setting("owner-provider-configuration", config.model_dump(mode="json"))
    return public_config(config)


def probe_provider(config: ProviderConfig, *, network: bool = False) -> dict:
    metadata = public_config(config)
    if config.provider != "offline" and not network:
        return {**metadata, "state": "NETWORK_OPT_IN_REQUIRED", "call_performed": False}
    backend = build_provider(config)
    assert backend is not None
    scenarios = [
        ("unfamiliar-email", "Electronic correspondence mailbox", "email"),
        ("ambiguous-context", "Reference number provided by the committee", "text"),
        ("unfamiliar-phone", "Direct telephone line", "tel"),
    ]
    if config.provider != "offline":
        scenarios = scenarios[:1]  # A diagnostic is deliberately a single short metered call by default.
    records = []
    for field_id, label, kind in scenarios:
        response = backend.classify(Hint(field_id=field_id, label=label, kind=kind, choices=()))
        records.append({"scenario": field_id, "typed_response": response is not None,
                        "matching_field": bool(response and response.field_id == field_id),
                        "review_requested": response.human_review_required if response else None,
                        "fact_claim_supplied": bool(response and (response.proposed_answer or response.candidate_fact_refs))})
    same = relocation_context("Would you be willing to relocate to Bengaluru for a six-month internship?")
    equivalent = relocation_context("Could you relocate to Bengaluru for a 6-month internship?")
    changed = relocation_context("Could you relocate to Pune for a 6-month internship?")
    return {**metadata, "state": "TYPED_RESPONSE" if any(item["matching_field"] for item in records) else "UNAVAILABLE",
            "usage": asdict(backend.usage), "cases": records, "candidate_data_transmitted": False,
            "local_context_guard": bool(same and same == equivalent and same != changed)}
