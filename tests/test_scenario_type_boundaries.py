"""A negative compiler rehearsal: raw documents cannot masquerade as process/domain inputs."""

import subprocess
import sys
from pathlib import Path


def test_compiler_rejects_cross_package_stage_and_dimension_confusion(tmp_path: Path) -> None:
    source = """
from backend_logic.catalog.presets.contracts import PresetView, StoredAvatar
from backend_logic.catalog.presets.save.contracts import Output as PresetSaveOutput
from backend_logic.catalog.scenarios.decode.contracts import Input as DecodeInput
from backend_logic.catalog.scenarios.read.pipeline import Pipe
from backend_logic.catalog.scenarios.read.run import run
from backend_logic.llm.target.contracts import Input as TargetInput, ModelName, TargetConfiguration
from backend_logic.llm.structured.schema.contracts import AdmittedSchema, Definition, ItemCount
from backend_logic.llm.structured.value.contracts import CheckedValue
from backend_logic.llm.structured.admit.contracts import DecodedJson, ObjectOutput, ValueOutput
from backend_logic.llm.request.contracts import BoundRequest, PreparedRequest, RequestBody
from backend_logic.llm.structured.schema.contracts import SchemaDocument
from backend_logic.llm.structured.schema.contracts import Annotation
from backend_logic.llm.transport.contracts import DecodedBytes
from backend_logic.llm.transport.envelope.contracts import JsonEnvelope
from backend_logic.llm.response.extract.contracts import ProviderContent
from backend_logic.runtime.config.active.contracts import ActiveConfiguration
from backend_logic.runtime.config.active.request.contracts import RequestDefaults
from backend_logic.runtime.config.application.contracts import ApplicationSettings, Probability
from backend_logic.runtime.config.defaults.contracts import DefaultCandidate
from backend_logic.runtime.config.encode.provider.contracts import PrivateProviderDocument
from backend_logic.runtime.config.load.contracts import Existing
from backend_logic.runtime.config.providers.contracts import ProviderId, ProviderRecord
from backend_logic.runtime.config.public.contracts import Output as PublicConfigOutput
from backend_logic.runtime.config.update.contracts import Output as UpdateOutput
from backend_logic.runtime.config.update.merge.contracts import UpdateCandidate
from backend_logic.storage.files import FileStore, JsonValue, PublicationStatus
from backend_logic.storage.locks import LockRegistry
from backend_logic.world.physical.contracts import ActorDimensions, ApertureState, PhysicalValue
from backend_logic.catalog.characters.contracts import CharacterDefinition
from backend_logic.world.characters.contracts import ActorId, Character
from backend_logic.sessions.state.contracts import SessionState
from backend_logic.sessions.state.history import HistoryRecord, InputRecord
from backend_logic.sessions.state.load.contracts import Output as StateReadOutput
from backend_logic.sessions.state.read.run import run as read_session
from backend_logic.sessions.reader.contracts import ReaderState

def expose_private_as_reader(state: SessionState) -> ReaderState:
    return state

def assume_authoring_is_canonical(value: CharacterDefinition) -> Character:
    return value

def hide_snapshot_in_json(state: SessionState, raw: dict[str, JsonValue]) -> None:
    state.history.inputs[0].before = raw

def confuse_input_anchor_with_reader_text(value: InputRecord) -> HistoryRecord:
    return value

def use_current_control_alias_as_historical_author() -> HistoryRecord:
    return HistoryRecord("Player", "old thought", "thought", False, None, "zone")

async def read_actor_as_session(actor: ActorId, store: FileStore, locks: LockRegistry) -> None:
    await read_session(actor, store=store, locks=locks)

def expose_canonical_as_wire(value: StateReadOutput) -> dict[str, JsonValue]:
    return value

def accidentally_expose_stored_bytes(view: PresetView, stored: StoredAvatar) -> None:
    view.avatar = stored

def misreport_partial_publication(view: PresetView) -> PresetSaveOutput:
    return PresetSaveOutput(view, PublicationStatus.PUBLISHED_NOT_DURABLE)

def wrong_dimension(aperture: PhysicalValue[ApertureState]) -> ActorDimensions:
    return {"vitality": aperture}

def lose_provider_shape(record: ProviderRecord, raw: dict[str, JsonValue]) -> None:
    record.settings = raw

def expose_private_provider(view: PublicConfigOutput, record: ProviderRecord) -> None:
    view["providers"][record.name] = record

def expose_private_wire(view: PublicConfigOutput, private: PrivateProviderDocument) -> None:
    view["providers"][ProviderId("fixture")] = private

def skip_default_admission(candidate: DefaultCandidate) -> Existing:
    return Existing(candidate)

def skip_update_admission(candidate: UpdateCandidate) -> Existing:
    return Existing(candidate)

def erase_committed_receipt(output: UpdateOutput) -> None:
    output.receipt = None

def skip_per_call_snapshot(active: ActiveConfiguration) -> RequestDefaults:
    return active

def skip_effective_target(defaults: RequestDefaults) -> TargetConfiguration:
    return defaults

def confuse_model_and_endpoint(target: TargetInput, model: ModelName) -> None:
    target.api_base = model

def skip_schema_admission(definition: Definition) -> AdmittedSchema:
    return definition

def confuse_schema_units(definition: Definition, count: ItemCount) -> None:
    definition.min_length = count

def embed_unadmitted_child(definition: Definition, child: Definition) -> None:
    definition.items = child

def skip_value_admission(decoded: DecodedJson) -> CheckedValue:
    return decoded

def assert_unproven_object_shape(value: ValueOutput) -> ObjectOutput:
    return value

def skip_request_binding(request: PreparedRequest) -> BoundRequest:
    return request

def confuse_schema_and_body(schema: SchemaDocument) -> RequestBody:
    return schema

def skip_content_decoding(raw: bytes) -> DecodedBytes:
    return raw

def confuse_wire_and_model_content(envelope: JsonEnvelope) -> DecodedJson:
    return envelope

def skip_model_content_parsing(content: ProviderContent) -> DecodedJson:
    return content

def confuse_annotation_and_schema(annotation: Annotation) -> AdmittedSchema:
    return annotation

def admit_unknown_schema_keyword() -> Definition:
    return Definition(keyword_order=("unsupported",))

def confuse_probability_with_percent(
    settings: ApplicationSettings, probability: Probability
) -> None:
    settings.compaction.threshold_percent = probability

async def wrong_handoffs(document: DecodeInput, store: FileStore, locks: LockRegistry) -> None:
    await run(document, store=store, locks=locks)
    pipe = Pipe()
    pipe.container.definition = document
"""
    project = Path(__file__).resolve().parents[1]
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "mypy",
            "--config-file",
            str(project / "pyproject.toml"),
            "--cache-dir",
            str(tmp_path / "mypy-cache"),
            "--disallow-any-expr",
            "--show-error-codes",
            "-c",
            source,
        ],
        cwd=project,
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    diagnostic = result.stdout + result.stderr
    assert result.returncode == 1, diagnostic
    assert diagnostic.count("[arg-type]") == 7, diagnostic
    assert 'Argument 1 to "HistoryRecord" has incompatible type "Literal[\'Player\']"' in diagnostic
    assert diagnostic.count("[return-value]") == 15, diagnostic
    assert "[misc]" not in diagnostic, diagnostic
    assert "InputRecord" in diagnostic and "HistoryRecord" in diagnostic, diagnostic
    assert "ReaderState" in diagnostic and "SessionState" in diagnostic, diagnostic
    assert "ActorId" in diagnostic and "SessionId" in diagnostic, diagnostic
    assert "UndoSnapshot" in diagnostic and "CharacterDefinition" in diagnostic, diagnostic
    assert "Annotation" in diagnostic and "keyword_order" in diagnostic, diagnostic
    assert "ProviderContent" in diagnostic, diagnostic
    assert "DecodedBytes" in diagnostic, diagnostic
    assert "JsonEnvelope" in diagnostic and "DecodedJson" in diagnostic, diagnostic
    assert "PreparedRequest" in diagnostic and "BoundRequest" in diagnostic, diagnostic
    assert "SchemaDocument" in diagnostic and "RequestBody" in diagnostic, diagnostic
    assert "DecodedJson" in diagnostic and "CheckedValue" in diagnostic, diagnostic
    assert "ObjectOutput" in diagnostic and "ValueOutput" in diagnostic, diagnostic
    assert "Definition" in diagnostic and "AdmittedSchema" in diagnostic, diagnostic
    assert "ItemCount" in diagnostic and "TextLength" in diagnostic, diagnostic
    assert "ModelName" in diagnostic and "ApiBase" in diagnostic, diagnostic
    assert "TargetConfiguration" in diagnostic, diagnostic
    assert "ActiveConfiguration" in diagnostic and "RequestDefaults" in diagnostic, diagnostic
    assert "UpdateCandidate" in diagnostic and "WriteReceipt" in diagnostic, diagnostic
    assert "DefaultCandidate" in diagnostic and "Configuration" in diagnostic, diagnostic
    assert "Literal[PublicationStatus.PUBLISHED_NOT_DURABLE]" in diagnostic, diagnostic
    assert "Literal[PublicationStatus.DURABLE]" in diagnostic, diagnostic
    assert diagnostic.count("[assignment]") == 11, diagnostic
    assert "PrivateProviderDocument" in diagnostic, diagnostic
    assert "PublicProviderDocument" in diagnostic and "ProviderRecord" in diagnostic, diagnostic
    assert "ProviderSettings" in diagnostic, diagnostic
    assert "Probability" in diagnostic and "ThresholdPercent" in diagnostic, diagnostic
    assert "StoredAvatar" in diagnostic and "AvatarReference" in diagnostic, diagnostic
    assert "[typeddict-item]" in diagnostic, diagnostic
    assert "[import-not-found]" not in diagnostic, diagnostic
