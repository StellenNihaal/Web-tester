from datetime import datetime
from pathlib import Path
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from app.config import settings
from app.database.session import get_db
from app.models.execution import TestResult, TestRun
from app.models.project import Project
from app.models.reporting import BugReport, EvidenceArtifact
from app.models.user import User
from app.schemas.reporting import (
    BugReportResponse,
    BugReportStatusUpdate,
    ExecutionReportListItemSchema,
    ExecutionReportResponse,
    ExecutionTestCaseResultSchema,
)
from app.security.access_control import get_current_user, record_audit_event, verify_project_access
from app.services.report_generator import ReportGeneratorService, fix_places, fix_text

router = APIRouter(tags=["reports"])


def _get_project_or_404(project_id: int, db: Session) -> Project:
    project = db.query(Project).filter(Project.id == project_id).first()
    if project is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")
    return project


def _get_report_or_404(report_id: int, db: Session) -> BugReport:
    report = db.query(BugReport).filter(BugReport.id == report_id).first()
    if report is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Bug report not found")
    return report


def _get_run_and_project_or_404(
    run_id: int,
    current_user: User,
    db: Session,
) -> tuple[TestRun, Project]:
    run = db.query(TestRun).filter(TestRun.id == run_id).first()
    if run is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Execution run not found")
    project = _get_project_or_404(run.project_id, db)
    verify_project_access(project, current_user)
    return run, project


@router.get("/api/v1/projects/{project_id}/reports", response_model=list[BugReportResponse])
def list_bug_reports(
    project_id: int,
    module_type: Optional[str] = Query(default=None),
    severity: Optional[str] = Query(default=None),
    status_filter: Optional[str] = Query(default=None, alias="status"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[BugReport]:
    project = _get_project_or_404(project_id, db)
    verify_project_access(project, current_user)
    query = db.query(BugReport).filter(BugReport.project_id == project_id)
    if module_type:
        query = query.filter(BugReport.module_type == module_type.lower())
    if severity:
        query = query.filter(BugReport.severity == severity.lower())
    if status_filter:
        query = query.filter(BugReport.status == status_filter.lower())
    return query.order_by(BugReport.id.desc()).all()


@router.get("/api/v1/projects/{project_id}/reports/export")
def export_bug_reports(
    project_id: int,
    format: Literal["json", "markdown", "pdf", "xlsx"] = Query(default="pdf"),
    module_type: Optional[Literal["frontend", "backend"]] = Query(default=None),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Response:
    project = _get_project_or_404(project_id, db)
    verify_project_access(project, current_user)
    query = db.query(BugReport).filter(BugReport.project_id == project_id)
    if module_type:
        query = query.filter(BugReport.module_type == module_type)
    reports = query.order_by(BugReport.id.desc()).all()
    service = ReportGeneratorService(db)

    if format == "pdf":
        pdf_bytes = service.export_pdf(project, reports)
        return Response(
            content=pdf_bytes,
            media_type="application/pdf",
            headers={"Content-Disposition": f'attachment; filename="project_{project_id}_reports.pdf"'},
        )
    if format == "xlsx":
        xlsx_bytes = service.export_excel(project, reports)
        return Response(
            content=xlsx_bytes,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": f'attachment; filename="project_{project_id}_reports.xlsx"'},
        )
    if format == "markdown":
        lines = [f"# Bug Reports - {project.name}", ""]
        for r in reports:
            lines.append(f"## [{r.severity.upper()}] {r.title}")
            lines.append(f"- **Module**: {r.module_type} | **Status**: {r.status} | **Confirmed**: {r.confirmation or 'no, possible bug'}")
            lines.append(f"- **Target**: `{r.route_or_endpoint}`")
            lines.append(f"- **Expected**: {r.expected_result}")
            lines.append(f"- **Actual**: {r.actual_result}")
            if fix := fix_text(r.details_json):
                lines.append(f"- **Suggested fix**: {fix}")
            if places := fix_places(r.details_json):
                lines.append(f"- **In the code**: {places}")
            change = ((r.details_json or {}).get("suggested_fix") or {}).get("change")
            if change:
                lines += ["", "````diff", change["diff"], "````"]
            lines.append("")
        return Response(content="\n".join(lines), media_type="text/markdown")

    # JSON export
    payload = [BugReportResponse.model_validate(r).model_dump(mode="json") for r in reports]
    import json

    return Response(content=json.dumps(payload, indent=2), media_type="application/json")


@router.get("/api/v1/reports/{report_id}", response_model=BugReportResponse)
def get_bug_report(
    report_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> BugReport:
    report = _get_report_or_404(report_id, db)
    verify_project_access(_get_project_or_404(report.project_id, db), current_user)
    return report


@router.patch("/api/v1/reports/{report_id}", response_model=BugReportResponse)
def update_bug_report_status(
    report_id: int,
    payload: BugReportStatusUpdate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> BugReport:
    report = _get_report_or_404(report_id, db)
    verify_project_access(_get_project_or_404(report.project_id, db), current_user)
    report.status = payload.status
    record_audit_event(
        db,
        user_id=current_user.id,
        project_id=report.project_id,
        action="bug_report.status_updated",
        entity_type="bug_report",
        entity_id=report.id,
        metadata={"status": payload.status},
    )
    db.commit()
    db.refresh(report)
    return report


@router.post("/api/v1/reports/{report_id}/explain", response_model=BugReportResponse)
def explain_bug_report(
    report_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> BugReport:
    report = _get_report_or_404(report_id, db)
    verify_project_access(_get_project_or_404(report.project_id, db), current_user)
    return ReportGeneratorService(db).generate_ai_explanation(report)


@router.get("/api/v1/evidence/{artifact_id}")
def get_evidence_artifact(
    artifact_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> FileResponse:
    artifact = db.query(EvidenceArtifact).filter(EvidenceArtifact.id == artifact_id).first()
    if artifact is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Evidence artifact not found")

    result = db.query(TestResult).filter(TestResult.id == artifact.test_result_id).first()
    run = db.query(TestRun).filter(TestRun.id == result.test_run_id).first() if result else None
    if result is None or run is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Associated test run not found")
    verify_project_access(_get_project_or_404(run.project_id, db), current_user)

    storage_root = Path(settings.STORAGE_DIR).resolve()
    target_path = (storage_root / artifact.file_path).resolve()
    if not target_path.is_relative_to(storage_root) or not target_path.exists():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Evidence file not found")

    return FileResponse(path=str(target_path), media_type=artifact.mime_type)


@router.post("/api/v1/runs/{run_id}/report", response_model=ExecutionReportResponse)
def generate_execution_report(
    run_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ExecutionReportResponse:
    run, project = _get_run_and_project_or_404(run_id, current_user, db)
    report = ReportGeneratorService(db).build_execution_report(run, project, ensure_bugs=True)
    record_audit_event(
        db,
        user_id=current_user.id,
        project_id=project.id,
        action="execution_report.generated",
        entity_type="test_run",
        entity_id=run.id,
        metadata={"overall_status": report.summary.overall_status},
    )
    db.commit()
    return report


@router.get("/api/v1/runs/{run_id}/report", response_model=ExecutionReportResponse)
def get_execution_report(
    run_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ExecutionReportResponse:
    run, project = _get_run_and_project_or_404(run_id, current_user, db)
    return ReportGeneratorService(db).build_execution_report(run, project, ensure_bugs=False)


@router.get(
    "/api/v1/projects/{project_id}/execution-reports",
    response_model=list[ExecutionReportListItemSchema],
)
def list_project_execution_reports(
    project_id: int,
    status_filter: Optional[str] = Query(default=None, alias="status"),
    execution_type: Optional[Literal["frontend", "backend", "combined"]] = Query(default=None),
    date_from: Optional[datetime] = Query(default=None),
    date_to: Optional[datetime] = Query(default=None),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[ExecutionReportListItemSchema]:
    project = _get_project_or_404(project_id, db)
    verify_project_access(project, current_user)
    return ReportGeneratorService(db).list_execution_reports(
        project,
        status_filter=status_filter,
        execution_type=execution_type,
        date_from=date_from,
        date_to=date_to,
    )


@router.get(
    "/api/v1/runs/{run_id}/report/results",
    response_model=list[ExecutionTestCaseResultSchema],
)
def get_execution_report_results(
    run_id: int,
    status_filter: Optional[Literal["passed", "failed", "blocked", "skipped"]] = Query(
        default=None, alias="status"
    ),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[ExecutionTestCaseResultSchema]:
    run, project = _get_run_and_project_or_404(run_id, current_user, db)
    report = ReportGeneratorService(db).build_execution_report(run, project, ensure_bugs=False)
    if status_filter:
        return [r for r in report.test_case_results if r.execution_status == status_filter]
    return report.test_case_results


@router.get("/api/v1/runs/{run_id}/report/export")
def export_execution_report(
    run_id: int,
    format: Literal["pdf", "csv", "json"] = Query(default="pdf"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Response:
    run, project = _get_run_and_project_or_404(run_id, current_user, db)
    service = ReportGeneratorService(db)
    report = service.build_execution_report(run, project, ensure_bugs=False)

    if format == "pdf":
        pdf_bytes = service.export_execution_report_pdf(report)
        return Response(
            content=pdf_bytes,
            media_type="application/pdf",
            headers={"Content-Disposition": f'attachment; filename="execution_{run_id}_report.pdf"'},
        )
    if format == "csv":
        csv_bytes = service.export_execution_report_csv(report)
        return Response(
            content=csv_bytes,
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="execution_{run_id}_report.csv"'},
        )

    return Response(
        content=report.model_dump_json(indent=2),
        media_type="application/json",
        headers={"Content-Disposition": f'attachment; filename="execution_{run_id}_report.json"'},
    )
