import logging
import socket
import time
from pathlib import Path

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

from config import (
    GDRIVE_CREDENTIALS_FILE,
    GDRIVE_TOKEN_FILE,
    GDRIVE_UPLOAD_CHUNK_BYTES,
)

log = logging.getLogger(__name__)

SCOPES = ["https://www.googleapis.com/auth/drive"]


class GDriveClient:
    def __init__(self):
        self.service = self._build_service()
        self._folder_cache: dict[tuple, str] = {}

    def _build_service(self):
        creds: Credentials | None = None

        if GDRIVE_TOKEN_FILE.exists():
            creds = Credentials.from_authorized_user_file(str(GDRIVE_TOKEN_FILE), SCOPES)

        if not creds or not creds.valid:
            if creds and creds.expired and creds.refresh_token:
                creds.refresh(Request())
            else:
                flow = InstalledAppFlow.from_client_secrets_file(
                    str(GDRIVE_CREDENTIALS_FILE), SCOPES
                )
                creds = flow.run_local_server(port=0)
            GDRIVE_TOKEN_FILE.write_text(creds.to_json(), encoding="utf-8")

        return build("drive", "v3", credentials=creds, cache_discovery=False)

    # ------------------------------------------------------------------
    # Folder management
    # ------------------------------------------------------------------

    def get_or_create_folder(self, name: str, parent_id: str | None = None) -> str:
        key = (name, parent_id or "")
        if key in self._folder_cache:
            return self._folder_cache[key]

        query = (
            f"name='{name}'"
            " and mimeType='application/vnd.google-apps.folder'"
            " and trashed=false"
        )
        if parent_id:
            query += f" and '{parent_id}' in parents"

        results = (
            self.service.files()
            .list(q=query, fields="files(id)", pageSize=1)
            .execute()
        )
        existing = results.get("files", [])
        if existing:
            folder_id = existing[0]["id"]
            log.debug("Reusing GDrive folder '%s' (%s)", name, folder_id)
        else:
            meta: dict = {
                "name": name,
                "mimeType": "application/vnd.google-apps.folder",
            }
            if parent_id:
                meta["parents"] = [parent_id]
            folder = self.service.files().create(body=meta, fields="id").execute()
            folder_id = folder["id"]
            log.debug("Created GDrive folder '%s' (%s)", name, folder_id)

        self._folder_cache[key] = folder_id
        return folder_id

    # ------------------------------------------------------------------
    # Upload
    # ------------------------------------------------------------------

    def upload_zip(
        self,
        local_path: Path,
        filename: str,
        parent_id: str,
        on_progress=None,
    ) -> str:
        """Upload a local ZIP file to Google Drive with resumable upload.

        on_progress(bytes_uploaded, total_bytes) is called periodically.
        Returns the uploaded file's Drive ID.
        """
        media = MediaFileUpload(
            str(local_path),
            mimetype="application/zip",
            resumable=True,
            chunksize=GDRIVE_UPLOAD_CHUNK_BYTES,
        )
        meta = {"name": filename, "parents": [parent_id]}
        request = self.service.files().create(body=meta, media_body=media, fields="id")

        response = None
        max_retries = 10
        retry = 0
        while response is None:
            try:
                status, response = request.next_chunk()
                if status and on_progress:
                    on_progress(status.resumable_progress, status.total_size)
                retry = 0  # reset on success
            except (ConnectionResetError, ConnectionError, socket.error, OSError) as e:
                retry += 1
                if retry > max_retries:
                    raise
                wait = min(2 ** retry, 120)
                log.warning("Upload error (%s), retry %d/%d in %ds...", e, retry, max_retries, wait)
                time.sleep(wait)

        return response["id"]

    def file_exists(self, filename: str, parent_id: str) -> bool:
        query = f"name='{filename}' and '{parent_id}' in parents and trashed=false"
        results = self.service.files().list(q=query, fields="files(id)", pageSize=1).execute()
        return bool(results.get("files"))
