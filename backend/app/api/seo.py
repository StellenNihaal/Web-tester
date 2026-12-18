"""SEO reports: list, read and download. The check itself is a background job (POST .../jobs/seo-check)."""
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy.orm import Session, defer

from app.database.session import get_db
from app.models.project import Project
from app.models.seo import SeoReport
from app.models.user import User
from app.schemas.seo import SeoReportResponse, SeoReportSummary
from app.security.access_control import get_current_user, verify_project_access
from app.services.seo_export import export_excel, export_pdf

router = APIRouter(tags=["seo"])


def _report_and_project(report_id: int, user: User, db: Session) -> tuple[SeoReport, Project]:
    report = db.get(SeoReport, report_id)
    if report is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="SEO report not found")
    return report, verify_project_access(db.get_one(Project, report.project_id), user)


@router.get("/api/v1/projects/{project_id}/seo/reports", response_model=list[SeoReportSummary])
def list_seo_reports(
    project_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[SeoReport]:
    """Newest first, without the problems."""
    project = db.get(Project, project_id)
    if project is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")
    verify_project_access(project, current_user)
    return (
        db.query(SeoReport)
        .options(defer(SeoReport.results))
        .filter(SeoReport.project_id == project_id)
        .order_by(SeoReport.id.desc())
        .limit(50)
        .all()
    )


@router.get("/api/v1/seo/reports/{report_id}", response_model=SeoReportResponse)
def get_seo_report(
    report_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> SeoReport:
    return _report_and_project(report_id, current_user, db)[0]


@router.get("/api/v1/seo/reports/{report_id}/export")
def export_seo_report(
    report_id: int,
    format: Literal["pdf", "xlsx"] = Query(default="pdf"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Response:
    report, project = _report_and_project(report_id, current_user, db)
    if format == "pdf":
        content, media_type = export_pdf(project, report), "application/pdf"
    else:
        content = export_excel(project, report)
        media_type = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    return Response(
        content=content,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="seo_report_{report_id}.{format}"'},
    )
