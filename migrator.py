import logging
import zipfile
from pathlib import Path

from tqdm import tqdm

import state as st
from config import (
    CHUNK_SIZE_BYTES,
    GDRIVE_ROOT_FOLDER_ID,
    STATE_FILE,
    TARGET_USERS,
    TEMP_DIR,
)
from gdrive_client import GDriveClient
from m365_client import M365Client

log = logging.getLogger(__name__)

# Reserve 5% headroom so we don't accidentally exceed the limit mid-file
_CHUNK_THRESHOLD = int(CHUNK_SIZE_BYTES * 0.95)


class Migrator:
    def __init__(self):
        log.info("Authenticating with Microsoft 365...")
        self.m365 = M365Client()
        log.info("Authenticating with Google Drive...")
        self.gdrive = GDriveClient()
        TEMP_DIR.mkdir(parents=True, exist_ok=True)
        self.state = st.load(STATE_FILE)

    # ------------------------------------------------------------------
    # Entry point
    # ------------------------------------------------------------------

    def run(self):
        target = TARGET_USERS if TARGET_USERS else None
        users = self.m365.list_users(target)
        if not users:
            log.error("No users found. Check TARGET_USERS or M365 permissions.")
            return

        log.info("Starting migration for %d user(s)", len(users))
        for user in users:
            upn = user["userPrincipalName"]
            if st.is_user_done(self.state, upn):
                log.info("Skipping %s (already completed)", upn)
                continue
            try:
                self._migrate_user(user)
                st.mark_user_done(self.state, upn)
                st.save(STATE_FILE, self.state)
            except Exception:
                log.exception("Migration failed for %s — will retry next run", upn)
                st.save(STATE_FILE, self.state)

        log.info("Migration finished.")

    # ------------------------------------------------------------------
    # Per-user migration
    # ------------------------------------------------------------------

    def _migrate_user(self, user: dict):
        user_id = user["id"]
        upn = user["userPrincipalName"]
        display = user["displayName"]

        log.info("[%s] Listing OneDrive files...", upn)
        items = self.m365.list_drive_items(user_id)
        log.info("[%s] %d files found", upn, len(items))

        # Google Drive: create/get user folder
        parent_id = GDRIVE_ROOT_FOLDER_ID or None
        user_folder_id = self.gdrive.get_or_create_folder(upn, parent_id)

        chunk_index = st.get_chunk_index(self.state, upn)
        temp_path = self._temp_path(upn, chunk_index)
        # 再開時は既存ZIPのサイズから引き継ぐ
        zip_bytes_written = temp_path.stat().st_size if temp_path.exists() else 0

        zf = zipfile.ZipFile(temp_path, "a", zipfile.ZIP_DEFLATED, compresslevel=1, allowZip64=True)

        try:
            for item in tqdm(items, desc=display, unit="file"):
                item_id = item["id"]
                rel_path = item.get("_rel_path", item["name"])

                if st.is_file_done(self.state, upn, item_id):
                    continue

                # Skip if already written to current zip (interrupted mid-zip)
                if rel_path in zf.namelist():
                    st.mark_file_done(self.state, upn, item_id)
                    continue

                # 追加前にサイズチェック — 大きなファイルでチャンクが膨らむのを防ぐ
                file_size = item.get("size", 0)
                if zip_bytes_written > 0 and zip_bytes_written + file_size >= _CHUNK_THRESHOLD:
                    zf.close()
                    self._upload_and_cleanup(temp_path, upn, chunk_index, user_folder_id)
                    chunk_index += 1
                    st.set_chunk_index(self.state, upn, chunk_index)
                    st.save(STATE_FILE, self.state)
                    temp_path = self._temp_path(upn, chunk_index)
                    zip_bytes_written = 0
                    zf = zipfile.ZipFile(
                        temp_path, "w", zipfile.ZIP_DEFLATED, compresslevel=1, allowZip64=True
                    )

                try:
                    downloaded = self._write_item_to_zip(zf, item, user_id, rel_path)
                    zip_bytes_written += downloaded
                    st.mark_file_done(self.state, upn, item_id)
                except Exception:
                    log.exception("[%s] Failed to download %s — skipping", upn, rel_path)
                    continue

                if zip_bytes_written >= _CHUNK_THRESHOLD:
                    zf.close()
                    self._upload_and_cleanup(temp_path, upn, chunk_index, user_folder_id)
                    chunk_index += 1
                    st.set_chunk_index(self.state, upn, chunk_index)
                    st.save(STATE_FILE, self.state)
                    temp_path = self._temp_path(upn, chunk_index)
                    zip_bytes_written = 0
                    zf = zipfile.ZipFile(
                        temp_path, "w", zipfile.ZIP_DEFLATED, compresslevel=1, allowZip64=True
                    )
        finally:
            if not zf.fp:
                pass  # already closed
            else:
                zf.close()

        if temp_path.exists() and temp_path.stat().st_size > 0:
            self._upload_and_cleanup(temp_path, upn, chunk_index, user_folder_id)
        elif temp_path.exists():
            temp_path.unlink()

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _write_item_to_zip(
        self, zf: zipfile.ZipFile, item: dict, user_id: str, rel_path: str
    ) -> int:
        with zf.open(rel_path, "w", force_zip64=True) as entry:
            return self.m365.stream_to_zip_entry(user_id, item["id"], entry)

    def _upload_and_cleanup(
        self, path: Path, upn: str, chunk_index: int, folder_id: str
    ):
        filename = f"{upn}_chunk_{chunk_index:03d}.zip"

        if self.gdrive.file_exists(filename, folder_id):
            log.info("[%s] %s already on GDrive, skipping upload", upn, filename)
            path.unlink(missing_ok=True)
            return

        size_mb = path.stat().st_size / 1024 / 1024
        log.info("[%s] Uploading %s (%.1f MB)...", upn, filename, size_mb)

        def _progress(uploaded, total):
            pct = uploaded / total * 100 if total else 0
            log.debug("[%s] %s upload %.1f%%", upn, filename, pct)

        file_id = self.gdrive.upload_zip(path, filename, folder_id, on_progress=_progress)
        log.info("[%s] Uploaded %s -> GDrive ID: %s", upn, filename, file_id)
        path.unlink()

    @staticmethod
    def _temp_path(upn: str, chunk_index: int) -> Path:
        safe = upn.replace("@", "_at_").replace(".", "_")
        return TEMP_DIR / f"{safe}_chunk_{chunk_index:03d}.zip"
