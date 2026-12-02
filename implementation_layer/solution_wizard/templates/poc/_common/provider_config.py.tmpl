"""Load independent provider credentials and settings for each PoC stage, and check
the package and keys of a service outside GAIK (external_service)."""

import os
import re
import sys
from urllib.parse import urlsplit

from gaik.software_components.llm import get_llm_config
from gaik.software_components.llm.providers import resolve_provider

# Settings in this PoC's own config that name a provider address.
_ADDRESS_SETTINGS = ("base_url", "azure_endpoint", "azure_audio_endpoint")
_LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}
#: A transcription model or deployment name (gpt-4o-transcribe, whisper-1), as opposed to
#: the chat model that enhances the transcript.
_AUDIO_MODEL = re.compile(r"transcribe|whisper", re.IGNORECASE)
#: An env: reference names a setting, never a credential: its value would be sent and
#: printed as a model name or address (the scaffolder refuses the same names).
_CREDENTIAL_NAME = re.compile(
    r"KEY|TOKEN|SECRET|PASSW|CREDENTIAL|DATABASE|DSN|PRIVATE|CERT", re.IGNORECASE
)


def _local_host(url: str, governance: dict) -> bool:
    """Whether the URL names this machine or a host in governance.local_endpoints.

    config.yaml's governance.local_endpoints is the blueprint's models.local_endpoints.
    """
    declared = governance.get("local_endpoints") or []
    hosts = _LOCAL_HOSTS | {str(h).strip().lower() for h in declared if str(h).strip()}
    try:
        host = (urlsplit(str(url or "")).hostname or "").lower()
    except ValueError:
        return False
    return bool(host) and host in hosts


def _is_local(stage: str, provider: str, settings: dict, governance: dict) -> bool:
    """Whether the stage's model runs on a host the blueprint counts as local."""
    if stage == "transcription" and settings.get("transcription_model") == "whisper_local":
        return True
    if provider not in {"openai_compatible", "litellm"}:
        return False
    return _local_host(settings.get("base_url"), governance)


def external_model_forbidden(config: dict) -> bool:
    """Whether the blueprint's governance flags allow no external model API."""
    governance = config.get("governance") or {}
    return governance.get("external_model_api_allowed") is False or bool(
        governance.get("local_processing_required")
    )


def _allowed_hosts(config: dict, settings: dict) -> list[str]:
    """Hosts gaik may send this stage's key to beyond its own provider hosts.

    These are a stage address on this machine and the self-hosted servers the approved
    blueprint lists in models.local_endpoints, over http too. Any other address goes
    through gaik's own check: name it in GAIK_ALLOWED_ENDPOINT_HOSTS.
    """
    listed = settings.get("allowed_endpoint_hosts") or []
    hosts = listed.split(",") if isinstance(listed, str) else list(listed)
    governance = config.get("governance") or {}
    hosts.extend(f"http://{entry}" for entry in governance.get("local_endpoints") or [])
    for key in _ADDRESS_SETTINGS:
        host = urlsplit(str(settings.get(key) or "")).hostname or ""
        if host and host.lower() in _LOCAL_HOSTS:
            hosts.append(host)
    return hosts


#: The unset env: variables a warning has already named.
_UNSET_WARNED: set[str] = set()


def _resolve_env_values(node):
    """Replace ``ENV:NAME`` / ``env:NAME`` string values with the variable's value.

    The scaffolded config.yaml holds literal model and deployment names; an agent
    sometimes writes ``env:ANSWER_DEPLOYMENT`` instead, which nothing resolves, so the
    literal text went to the model API as the deployment name and the run died with a
    404 (UC03, 5 Oct 2026). A variable that is set is used; one that is not set is
    dropped with a warning, so the provider's own default applies.
    """
    if isinstance(node, dict):
        out = {}
        for key, value in node.items():
            if isinstance(value, str) and value.strip()[:4].lower() == "env:":
                name = value.strip()[4:].strip()
                if _CREDENTIAL_NAME.search(name):
                    raise ValueError(
                        f"{key} = {value!r} names a credential; env: names a setting such as "
                        "a deployment or an endpoint. Keep keys in the provider's own variables."
                    )
                resolved = (os.environ.get(name) or "").strip()
                if resolved:
                    out[key] = resolved
                elif name not in _UNSET_WARNED:
                    # Every stage reads the whole config: say it once.
                    _UNSET_WARNED.add(name)
                    print(
                        f"WARNING: {key} = {value!r} names the environment variable {name}, "
                        "which is not set here; using the provider default.",
                        file=sys.stderr,
                    )
                continue
            out[key] = _resolve_env_values(value)
        return out
    if isinstance(node, list):
        return [_resolve_env_values(item) for item in node]
    return node


def _stage_provider(config: dict, stage: str, settings: dict, *, warn: bool = True) -> str:
    provider = settings.get("provider")
    stages = config.get("stages")
    if not provider and not stages:
        # An older config.yaml without stages: its top-level provider or use_azure names
        # the provider for every stage.
        provider = config.get("provider")
        if not provider and "use_azure" in config:
            provider = "azure" if config["use_azure"] else "openai"
    if not provider:
        # A stage without a provider: the top-level provider is used only when the blueprint
        # asked for it (models.allow_provider_fallback), and the run says so.
        if not config.get("allow_provider_fallback"):
            raise ValueError(
                f"No provider is set for the {stage} stage. Set stages.{stage}.provider in "
                "config.yaml, or allow_provider_fallback: true to use the top-level provider."
            )
        provider = config.get("provider") or "azure"
        if warn:
            print(
                f"WARNING: no provider is set for the {stage} stage; using {provider} "
                "because allow_provider_fallback is true.",
                file=sys.stderr,
            )
    provider = "azure" if str(provider).strip().lower() == "azure_openai" else provider
    return resolve_provider(provider)


#: Settings that belong to the provider that was asked for, not to Azure: a model or
#: deployment name of another provider's catalog does not exist on the Azure resource.
_PROVIDER_SPECIFIC = (
    "model",
    "embedding_model",
    "transcription_model",
    "base_url",
    "api_key",
    "model_family",
)


def _azure_instead(config: dict, provider: str, error: Exception) -> bool:
    """The sandbox holds only the Azure credentials. A stage whose provider has no key
    there (the agent often records ``openai`` for a case that names no provider) cannot
    run; when Azure is available it can run on Azure instead. Only in the sandbox, whose
    Job sets WIZARD_RUN_ID: anywhere else the user chose the provider, and a missing key
    is theirs to set, not a reason to send the data to another one. Never when the
    blueprint allows no external model API: Azure is one."""
    return (
        bool(os.environ.get("WIZARD_RUN_ID"))
        and provider != "azure"
        and not external_model_forbidden(config)
        and "not found in environment" in str(error)
        and bool(os.environ.get("AZURE_API_KEY") and os.environ.get("AZURE_ENDPOINT"))
    )


def _on_azure(stage: str, provider: str, settings: dict) -> dict:
    dropped = sorted(key for key in settings if key in _PROVIDER_SPECIFIC)
    print(
        f"WARNING: stage {stage}: provider {provider!r} has no credentials here; "
        "using Azure OpenAI instead"
        + (f" (dropped {', '.join(dropped)}: they name {provider} models)" if dropped else "")
        + "."
    )
    kept = {key: value for key, value in settings.items() if key not in _PROVIDER_SPECIFIC}
    return get_llm_config("azure", **kept)


#: gaik's error for a credential or setting it found neither passed nor in the
#: environment (gaik/software_components/llm/config.py).
_MISSING_SETTING = re.compile(
    r"(?P<variable>(?P<name>[A-Z][A-Z0-9_]*)(?: \([^)]*\))?) not found in environment; "
    r"provide '(?P<field>\w+)' explicitly"
)
#: The run prints the first 200 characters of an error (poc_output.short_error).
_PRINTED_ERROR_LENGTH = 200
#: Hosted providers a user often brings a key for, and the variables that hold it.
_KEY_VARIABLES = {
    "openai": ("OPENAI_API_KEY",),
    "azure": ("AZURE_API_KEY",),
    "aitta": ("AITTA_API_KEY", "AITTA_API_TOKEN", "AITTA_TOKEN"),
    "google": ("GOOGLE_API_KEY", "GEMINI_API_KEY"),
    "anthropic": ("ANTHROPIC_API_KEY",),
}
#: The settings that name a stage's models, where they are not just ``model``: a
#: transcription stage's ``model`` is the chat model that enhances the transcript.
_MODEL_SETTINGS = {
    "embedding": "embedding_model",
    "transcription": "transcription_model and model",
}


def _switch_candidate(config: dict, stage: str, provider: str) -> tuple[str, str] | None:
    """Another hosted provider whose key is set and that can serve this stage, if any.

    Only from one hosted provider to another, and never when the blueprint allows no
    external model API. Never Azure: with its key and endpoint set, _azure_instead has
    already moved the stage there. An OPENAI_API_KEY next to OPENAI_BASE_URL belongs to
    a compatible server, not to OpenAI.
    """
    if provider not in _KEY_VARIABLES or external_model_forbidden(config):
        return None
    for name, variables in _KEY_VARIABLES.items():
        if name in {provider, "azure"}:
            continue
        if stage == "transcription" and name != "openai":
            continue
        if stage == "embedding" and name == "anthropic":
            continue
        if name == "openai" and os.environ.get("OPENAI_BASE_URL", "").strip():
            continue
        variable = next((v for v in variables if os.environ.get(v, "").strip()), None)
        if variable:
            return name, variable
    return None


def _missing_key_message(config: dict, stage: str, provider: str, error: Exception) -> str | None:
    """A short line that says config.yaml picks the stage's provider, or None for any
    error other than gaik's missing-setting one.

    gaik's own message names only the variable, so a user with another provider's key
    in .env (an OpenAI key for an Azure PoC) does not learn where the provider is chosen.
    A setting other than a key (a base URL, a model) can also go in the stage's entry.
    The switch hint names only this stage (another stage on the same provider may not
    be one the new provider serves) and its own model setting, needs a config.yaml with
    stages, and is added only within the part of the error a run prints.
    """
    match = _MISSING_SETTING.fullmatch(str(error))
    if match is None:
        return None
    where = "set it in .env"
    if match["field"] != "api_key":
        where += f" or {match['field']} in that stage"
    candidate = _switch_candidate(config, stage, provider) if config.get("stages") else None
    hint = ""
    if candidate:
        name, variable = candidate
        models = _MODEL_SETTINGS.get(stage, "model")
        separator = ", " if " and " in models else " and "
        hint = f" {variable} is set: to use {name}, edit this stage's provider{separator}{models}."
    # The full text names gaik's alternatives (AITTA_API_TOKEN / AITTA_TOKEN) and the
    # stage setting; each is shortened only where it would leave no room for the hint.
    def line(variable: str, remedy: str) -> str:
        return (
            f"{variable} is not set for the {stage} stage "
            f"(provider {provider!r} in config.yaml); {remedy}."
        )

    wordings = [
        (match["variable"], where),
        (match["name"], where),
        (match["name"], "set it in .env"),
    ]
    for variable, remedy in wordings:
        if len(line(variable, remedy) + hint) <= _PRINTED_ERROR_LENGTH:
            return line(variable, remedy) + hint
    return line(*wordings[0])


#: Settings that name the chat endpoint a model or deployment name belongs to.
_CHAT_ADDRESS_SETTINGS = ("base_url", "azure_endpoint")
#: Settings that describe a borrowed chat model: a custom Azure deployment name needs its
#: model_family for gaik to build valid request options.
_CHAT_MODEL_SETTINGS = ("model", "model_family")


def _same_chat_endpoint(
    config: dict, stage: str, settings: dict, other: dict, provider: str
) -> bool:
    """Whether ``other``'s stage settings name the same provider and chat endpoint."""
    try:
        if _stage_provider(config, stage, other, warn=False) != provider:
            return False
    except ValueError:
        return False
    return all(settings.get(key) == other.get(key) for key in _CHAT_ADDRESS_SETTINGS)


def get_stage_config(config: dict, stage: str) -> dict:
    config = _resolve_env_values(config)
    settings = dict((config.get("stages") or {}).get(stage) or {})
    provider = _stage_provider(config, stage, settings)
    settings.pop("provider", None)
    if stage == "transcription" and provider not in {"openai", "azure"}:
        raise ValueError("Audio requires an OpenAI/Azure provider in stages.transcription.")
    if stage == "transcription" and provider == "azure" and settings.get("base_url") and not (
        settings.get("azure_audio_endpoint") or settings.get("azure_endpoint")
    ):
        raise ValueError("Set azure_endpoint or azure_audio_endpoint explicitly for Azure audio.")
    if stage == "embedding" and provider in {"anthropic", "anthropic_foundry"}:
        raise ValueError("Native Anthropic has no embeddings; configure stages.embedding.")
    if stage == "transcription":
        # `model` is the chat model gaik uses to enhance the transcript. An audio deployment
        # written there instead of `transcription_model` (e.g. gpt-4o-transcribe) is sent to
        # chat completions and fails with a 400, so it moves. Only a name that reads as an
        # audio model moves: a scaffolded stage carries the shared chat model in `model`,
        # and gaik's default (AZURE_/OPENAI_TRANSCRIPTION_MODEL) then names the audio model.
        model = settings.get("model")
        if (
            isinstance(model, str)
            and _AUDIO_MODEL.search(model)
            and not settings.get("transcription_model")
        ):
            settings["transcription_model"] = settings.pop("model")
        if not settings.get("model"):
            # The enhancement then uses the extraction stage's chat model, when that
            # stage names the same provider and chat endpoint.
            if config.get("stages"):
                extraction = config["stages"].get("extraction") or {}
                borrowed = {k: extraction[k] for k in _CHAT_MODEL_SETTINGS if extraction.get(k)}
            else:
                extraction = {}
                borrowed = {"model": (config.get("models") or {}).get("extraction")}
            if borrowed.get("model") and _same_chat_endpoint(
                config, "extraction", settings, extraction, provider
            ):
                settings.update(borrowed)
    if stage not in (config.get("stages") or {}):
        models = config.get("models") or {}
        if stage == "transcription":
            settings.setdefault("transcription_model", models.get("transcription"))
        elif stage == "embedding":
            settings["embedding_model"] = models.get("embedding")
        else:
            settings["model"] = models.get(stage) or models.get("extraction")
    settings = {key: value for key, value in settings.items() if value is not None}
    # The blueprint's governance flags, checked before any credential is read.
    governance = config.get("governance") or {}
    if external_model_forbidden(config) and not _is_local(stage, provider, settings, governance):
        raise ValueError(
            f"The blueprint allows no external model API, but the {stage} stage uses "
            f"{provider}. Point it at a local endpoint, or change the blueprint's governance "
            "flags with the owner's agreement."
        )
    hosts = _allowed_hosts(config, settings)
    if hosts:
        settings["allowed_endpoint_hosts"] = hosts
    if (
        stage == "transcription"
        and settings.get("transcription_model") == "whisper_local"
        and external_model_forbidden(config)
    ):
        # Self-hosted Whisper with no external model API: transcript enhancement is off,
        # so the stage reads no OpenAI/Azure credentials (see local_transcriber_options).
        return {**settings, "provider": provider, "use_azure": provider == "azure"}
    try:
        result = get_llm_config(provider, **settings)
    except ValueError as exc:
        # Self-hosted Whisper takes LOCAL_TRANSCRIBER_* constructor arguments; OpenAI/Azure
        # credentials are then needed only for optional transcript enhancement.
        if stage == "transcription" and settings.get("transcription_model") == "whisper_local":
            result = {**settings, "provider": provider, "use_azure": provider == "azure"}
        elif _azure_instead(config, provider, exc):
            result = _on_azure(stage, provider, settings)
        else:
            message = _missing_key_message(config, stage, provider, exc)
            if message:
                raise ValueError(message) from exc
            raise
    if stage == "embedding" and not result.get("embedding_model"):
        raise ValueError("Configure an embedding model served by stages.embedding.provider.")
    return result


#: The variables gaik reads a transcription stage's chat credentials from.
_CREDENTIAL_VARIABLES = {
    "azure": "AZURE_API_KEY and AZURE_ENDPOINT",
    "openai": "OPENAI_API_KEY",
}


def local_transcriber_options(
    config: dict, audio_config: dict, *, enhanced_transcript: bool | None = None
) -> dict:
    """Transcriber arguments for self-hosted Whisper (transcription_model: whisper_local).

    gaik reads no environment for these, so they come from LOCAL_TRANSCRIBER_API_BASE
    and LOCAL_TRANSCRIBER_API_KEY. When the blueprint allows no external model API, the
    endpoint must be on localhost or on a host listed in governance.local_endpoints in
    config.yaml. Returns {} for any other transcription model.

    ``enhanced_transcript`` is the value the Transcriber gets; by default the PoC's, on
    unless the blueprint allows no external model API. Enhancement sends the transcript
    to the stage's OpenAI/Azure chat model, so without its credentials the run stops
    here, before the audio is uploaded, rather than after the transcription.
    """
    if audio_config.get("transcription_model") != "whisper_local":
        return {}
    api_base = os.environ.get("LOCAL_TRANSCRIBER_API_BASE", "").strip()
    api_key = os.environ.get("LOCAL_TRANSCRIBER_API_KEY", "").strip()
    if not api_base or not api_key:
        raise ValueError(
            "transcription_model is whisper_local: set LOCAL_TRANSCRIBER_API_BASE and "
            "LOCAL_TRANSCRIBER_API_KEY in .env to the self-hosted Whisper endpoint."
        )
    if external_model_forbidden(config) and not _local_host(
        api_base, config.get("governance") or {}
    ):
        raise ValueError(
            "The blueprint allows no external model API, but LOCAL_TRANSCRIBER_API_BASE "
            "names a host that is neither localhost nor listed in governance.local_endpoints "
            "in config.yaml."
        )
    if enhanced_transcript is None:
        enhanced_transcript = not external_model_forbidden(config)
    if enhanced_transcript and not audio_config.get("api_key"):
        # get_stage_config could not read the stage's credentials (see its whisper_local case).
        provider = audio_config.get("provider") or "openai"
        variables = _CREDENTIAL_VARIABLES.get(provider, "the provider's API key")
        raise ValueError(
            "transcription_model is whisper_local and transcript enhancement is on, which "
            f"sends the transcript to the transcription stage's {provider} chat model, but "
            f"its credentials are not set ({variables}). No audio has been sent. Set them "
            "in .env, or turn enhancement off: enhanced_transcript=False on the Transcriber "
            "and in local_transcriber_options()."
        )
    return {"local_api_base": api_base, "local_api_key": api_key}


def transcription_response_format(api_config: dict, wanted: str = "srt") -> str:
    """Return a response_format the configured transcription model accepts.

    gpt-4o-transcribe answers only "json" or "text"; "srt", "vtt" and "verbose_json"
    need a whisper deployment. Timestamps are lost when the format is downgraded.
    """
    model = str(api_config.get("transcription_model") or "").lower()
    if "gpt-4o" in model and wanted not in {"text", "json"}:
        print(
            f"WARNING: {model} does not support response_format={wanted!r}; using 'text'. "
            "Configure a whisper deployment for timestamps."
        )
        return "text"
    return wanted


def external_service(name: str, module: str, env_vars: tuple = ()):
    """The package of a service outside GAIK, or None when its step is to be skipped.

    A step that calls a third-party API or framework (README, "External services")
    imports its package here, never with an import statement of its own: where the
    package is not installed or one of its variables in .env is empty -- as in the
    wizard's test run, which installs nothing and holds only the model provider's key --
    this prints one SKIPPED line and returns None. The step then uses its fallback and
    the run goes on with the GAIK steps. Read only the service's own variables, never a
    model provider's key.

    Only the module itself (or a package it is in) missing counts as "not installed".
    An installed package that fails to import, for want of one of its own dependencies
    or with an error of its own, is a broken install: that error is raised.
    """
    import importlib

    problems = []
    try:
        package = importlib.import_module(module)
    except ModuleNotFoundError as exc:
        if not exc.name or not (exc.name == module or module.startswith(exc.name + ".")):
            raise
        package = None
        problems.append(f"package {module!r} is not installed (pip install -r requirements.txt)")
    missing = [var for var in env_vars if not os.environ.get(var, "").strip()]
    if missing:
        problems.append(f"{', '.join(missing)} not set in .env")
    if problems:
        print(f"SKIPPED {name}: {'; '.join(problems)}. The run goes on without it.")
        return None
    return package
