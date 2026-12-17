import uuid

from fastapi import APIRouter, UploadFile, status

from app.api.deps import CurrentUser, DbSession
from app.schemas.meeting import MeetingDocumentList, MeetingDocumentOut
from app.services import documents as svc
from app.services import meetings as meetings_svc

router = APIRouter(prefix="/meetings/{meeting_id}/documents", tags=["documents"])


@router.get("", response_model=MeetingDocumentList)
def list_documents(meeting_id: uuid.UUID, user: CurrentUser, db: DbSession) -> MeetingDocumentList:
    meeting = meetings_svc.get_meeting(db, user, meeting_id)
    return MeetingDocumentList(items=meeting.documents)


@router.post("", response_model=MeetingDocumentOut, status_code=status.HTTP_201_CREATED)
def upload_document(
    meeting_id: uuid.UUID, file: UploadFile, user: CurrentUser, db: DbSession
) -> MeetingDocumentOut:
    meeting = meetings_svc.get_meeting(db, user, meeting_id)
    return svc.add_document(
        db, meeting, filename=file.filename or "документ", content_type=file.content_type, stream=file.file
    )


@router.delete("/{document_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_document(meeting_id: uuid.UUID, document_id: uuid.UUID, user: CurrentUser, db: DbSession) -> None:
    meeting = meetings_svc.get_meeting(db, user, meeting_id)
    db.delete(svc.get_document(db, meeting, document_id))
    db.commit()
