import shutil
from pathlib import Path

from sqlalchemy.orm import Session

from app.config import settings
from app.models.execution import TestResult
from app.models.reporting import EvidenceArtifact


class EvidenceCollector:
    """Stores screenshots, videos, traces, and logs in storage/ and registers them in MySQL."""

    def __init__(self, db: Session) -> None:
        self.db = db
        self.storage_root = Path(settings.STORAGE_DIR).resolve()
        for sub in ("screenshots", "recordings", "traces", "reports"):
            (self.storage_root / sub).mkdir(parents=True, exist_ok=True)

    def _register(
        self,
        test_result: TestResult,
        *,
        artifact_type: str,
        file_path: Path,
        mime_type: str,
    ) -> EvidenceArtifact:
        rel_path = file_path.resolve().relative_to(self.storage_root).as_posix()
        size = file_path.stat().st_size if file_path.exists() else 0
        artifact = EvidenceArtifact(
            test_result_id=test_result.id,
            artifact_type=artifact_type,
            file_path=rel_path,
            mime_type=mime_type,
            size_bytes=size,
        )
        self.db.add(artifact)
        return artifact

    def save_screenshot(self, test_result: TestResult, png_bytes: bytes, label: str = "final") -> EvidenceArtifact:
        target = (
            self.storage_root
            / "screenshots"
            / f"run_{test_result.test_run_id}_result_{test_result.id}_{label}.png"
        )
        target.write_bytes(png_bytes)
        return self._register(
            test_result,
            artifact_type="screenshot",
            file_path=target,
            mime_type="image/png",
        )

    def save_trace(self, test_result: TestResult, trace_path: Path) -> EvidenceArtifact:
        target = (
            self.storage_root
            / "traces"
            / f"run_{test_result.test_run_id}_result_{test_result.id}_trace.zip"
        )
        shutil.move(str(trace_path), str(target))
        return self._register(
            test_result,
            artifact_type="trace",
            file_path=target,
            mime_type="application/zip",
        )

    def save_video(self, test_result: TestResult, video_path: Path) -> EvidenceArtifact | None:
        if not video_path.exists():
            return None
        if video_path.stat().st_size == 0:
            video_path.unlink(missing_ok=True)
            return None
        target = (
            self.storage_root
            / "recordings"
            / f"run_{test_result.test_run_id}_result_{test_result.id}.webm"
        )
        shutil.move(str(video_path), str(target))
        return self._register(
            test_result,
            artifact_type="video",
            file_path=target,
            mime_type="video/webm",
        )

    @staticmethod
    def cleanup_temp_dir(tmp_dir: Path | None) -> None:
        if tmp_dir is not None and tmp_dir.exists():
            shutil.rmtree(tmp_dir, ignore_errors=True)
