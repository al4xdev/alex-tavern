from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Self

from backend_logic.storage.files import AtomicWriteError, FileStore, PublicationStatus

from .container import Container
from .contracts import (
    AlreadyRecorded,
    Applied,
    Deferred,
    ExperienceId,
    Failure,
    Installer,
    Marker,
    Output,
    Reporter,
)


class Pipe:
    def __init__(self) -> None:
        self.container = Container()

    @classmethod
    def get(cls, initial: Path) -> Self:
        pipe = cls()
        pipe.container.input = initial
        return pipe

    def read_marker(self, *, store: FileStore, relative_path: str) -> Self:
        """Require input matching store.root; set path/presence without modifying anything.

        Source semantics: missing file/JSON null is absent, any other JSON value is
        a completion sentinel. Do not pretend this proves a valid current installation
        or reinterpret it as config. Read errors propagate outside the best-effort block.
        """
        if self.container.input != store.root:
            raise RuntimeError("marker observation requires the initial store root")
        if self.container.marker_present is not None:
            raise RuntimeError("marker observation has already completed")
        self.container.relative_path = relative_path
        try:
            marker = store.read_json(relative_path)
        except FileNotFoundError:
            self.container.marker_present = False
        else:
            self.container.marker_present = marker is not None
        return self

    def observe_existing(self) -> Self:
        """Require completed present sentinel; set AlreadyRecorded, with no installer calls."""
        if self.container.marker_present is not True:
            raise RuntimeError("existing bootstrap requires an observed present marker")
        self.container.output = AlreadyRecorded()
        return self

    def sync_hub(self, *, installer: Installer, force: bool) -> Self:
        if self.container.marker_present is not False:
            raise RuntimeError("first boot sync requires an observed absent marker")
        self.container.stage = "hub_sync"
        installer.sync_hub(force=force)
        self.container.completed_stage = "hub_sync"
        return self

    def activate(self, *, installer: Installer, experience_id: ExperienceId) -> Self:
        if self.container.completed_stage != "hub_sync":
            raise RuntimeError("Experience activation must follow hub sync")
        self.container.stage = "activation"
        self.container.experience_id = experience_id
        installer.activate(experience_id)
        self.container.completed_stage = "activation"
        return self

    def rebuild_environment(self, *, installer: Installer) -> Self:
        if self.container.completed_stage != "activation":
            raise RuntimeError("environment rebuild must follow Experience activation")
        self.container.stage = "environment"
        installer.rebuild_environment()
        self.container.completed_stage = "environment"
        return self

    def defer(self, *, error: Exception, reporter: Reporter) -> Self:
        """Require failed installer stage; report only stage/exception class and set Deferred.

        Pass cause only to the private reporter for sanitized diagnostics. No marker,
        config mutation, rollback or retry. Do not serialize str(error), its arguments
        or raw traceback into Output; they may contain credentials.
        Reporter failure propagates, without replaying any completed installer calls.
        """
        stage = self.container.stage
        if (
            self.container.marker_present is not False
            or stage is None
            or stage == self.container.completed_stage
            or self.container.marker is not None
            or self.container.receipt is not None
            or self.container.output is not None
        ):
            raise RuntimeError("deferral requires an incomplete installer stage")
        failure = Failure(stage, type(error).__name__)
        reporter.deferred(failure, cause=error)
        self.container.output = Deferred(failure)
        return self

    def prepare_marker(self, *, now: Callable[[], datetime]) -> Self:
        """After all installer calls return, sample aware UTC time and set marker for that ID.

        No config data, schema migration or plugin state goes into this marker.
        """
        if (
            self.container.completed_stage != "environment"
            or self.container.experience_id is None
            or self.container.marker_present is not False
            or self.container.output is not None
            or self.container.marker is not None
        ):
            raise RuntimeError("marker preparation requires completed first-boot installation")
        instant = now()
        if instant.utcoffset() is None:
            raise ValueError("bootstrap marker requires an aware timestamp")
        self.container.marker = Marker(self.container.experience_id, instant.astimezone(UTC))
        return self

    def publish_marker(self, *, store: FileStore) -> Self:
        """Require path/marker; publish existing experience_id/applied_at fields atomically.

        Retain receipt, propagate AtomicWriteError with its publication facts. Marker
        write errors are NOT deferred installation errors: effects already occurred.
        No repeat of sync/activation/rebuild, whether or not the marker became durable.
        """
        marker = self.container.marker
        relative_path = self.container.relative_path
        if marker is None or relative_path is None or self.container.input != store.root:
            raise RuntimeError("marker publication requires the prepared marker and initial store")
        if self.container.receipt is not None:
            raise RuntimeError("marker publication has already been attempted")
        try:
            self.container.receipt = store.write_json(
                relative_path,
                {
                    "experience_id": marker.experience_id,
                    "applied_at": marker.applied_at.isoformat(),
                },
            )
        except AtomicWriteError as error:
            self.container.receipt = error.receipt
            raise
        return self

    def materialize(self) -> Output:
        """Require explicit skipped/deferred output OR prepared marker plus DURABLE receipt."""
        if self.container.output is not None:
            return self.container.output
        marker = self.container.marker
        receipt = self.container.receipt
        if marker is None or receipt is None or receipt.status is not PublicationStatus.DURABLE:
            raise RuntimeError("applied bootstrap requires a prepared marker and durable receipt")
        return Applied(marker, receipt.status)
