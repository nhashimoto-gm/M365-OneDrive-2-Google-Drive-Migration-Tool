import logging
import msal
import requests
from config import (
    TENANT_ID, CLIENT_ID, CLIENT_SECRET,
    GRAPH_SCOPES, GRAPH_BASE_URL, DOWNLOAD_CHUNK_BYTES,
)

log = logging.getLogger(__name__)


class M365Client:
    def __init__(self):
        self._app = msal.ConfidentialClientApplication(
            CLIENT_ID,
            authority=f"https://login.microsoftonline.com/{TENANT_ID}",
            client_credential=CLIENT_SECRET,
        )
        self._token: str | None = None

    # ------------------------------------------------------------------
    # Authentication
    # ------------------------------------------------------------------

    def _refresh_token(self) -> str:
        result = self._app.acquire_token_for_client(scopes=GRAPH_SCOPES)
        if "access_token" not in result:
            raise RuntimeError(
                f"M365 token acquisition failed: {result.get('error_description', result)}"
            )
        return result["access_token"]

    def _headers(self) -> dict:
        if not self._token:
            self._token = self._refresh_token()
        return {"Authorization": f"Bearer {self._token}"}

    def _get(self, url: str, **kwargs) -> requests.Response:
        max_retries = 5
        for attempt in range(max_retries):
            try:
                resp = requests.get(url, headers=self._headers(), timeout=120, **kwargs)
                if resp.status_code == 401:
                    self._token = self._refresh_token()
                    resp = requests.get(url, headers=self._headers(), timeout=120, **kwargs)
                resp.raise_for_status()
                return resp
            except (requests.exceptions.Timeout, requests.exceptions.ConnectionError) as e:
                if attempt >= max_retries - 1:
                    raise
                wait = min(2 ** (attempt + 1), 60)
                log.warning("M365 request error (%s), retry %d/%d in %ds...", e, attempt + 1, max_retries, wait)
                import time; time.sleep(wait)

    # ------------------------------------------------------------------
    # Users
    # ------------------------------------------------------------------

    def list_users(self, target_emails: list[str] | None = None) -> list[dict]:
        url = (
            f"{GRAPH_BASE_URL}/users"
            "?$select=id,displayName,userPrincipalName"
            "&$top=999"
        )
        users: list[dict] = []
        while url:
            resp = self._get(url)
            data = resp.json()
            users.extend(data.get("value", []))
            url = data.get("@odata.nextLink")

        if target_emails:
            target_set = {e.lower() for e in target_emails}
            users = [u for u in users if u["userPrincipalName"].lower() in target_set]

        log.info("Listed %d users from M365", len(users))
        return users

    # ------------------------------------------------------------------
    # OneDrive item enumeration
    # ------------------------------------------------------------------

    def list_drive_items(self, user_id: str) -> list[dict]:
        """Return all file items (not folders) under the user's OneDrive."""
        return self._walk_folder(user_id, "root", "")

    def _walk_folder(self, user_id: str, item_id: str, path_prefix: str) -> list[dict]:
        url = (
            f"{GRAPH_BASE_URL}/users/{user_id}/drive/items/{item_id}/children"
            "?$select=id,name,size,file,folder,parentReference"
            "&$top=200"
        )
        files: list[dict] = []
        while url:
            data = self._get(url).json()
            for item in data.get("value", []):
                rel_path = f"{path_prefix}/{item['name']}" if path_prefix else item["name"]
                if "folder" in item:
                    files.extend(self._walk_folder(user_id, item["id"], rel_path))
                else:
                    item["_rel_path"] = rel_path
                    files.append(item)
            url = data.get("@odata.nextLink")
        return files

    # ------------------------------------------------------------------
    # Download
    # ------------------------------------------------------------------

    def stream_to_zip_entry(self, user_id: str, item_id: str, zip_entry) -> int:
        """Stream file content directly into an open ZipFile entry with retry."""
        url = f"{GRAPH_BASE_URL}/users/{user_id}/drive/items/{item_id}/content"
        max_retries = 5
        for attempt in range(max_retries):
            try:
                resp = requests.get(
                    url, headers=self._headers(), stream=True,
                    timeout=(30, 120), allow_redirects=True,
                )
                if resp.status_code == 401:
                    self._token = self._refresh_token()
                    resp = requests.get(
                        url, headers=self._headers(), stream=True,
                        timeout=(30, 120), allow_redirects=True,
                    )
                resp.raise_for_status()
                total = 0
                for chunk in resp.iter_content(chunk_size=DOWNLOAD_CHUNK_BYTES):
                    zip_entry.write(chunk)
                    total += len(chunk)
                return total
            except (
                requests.exceptions.Timeout,
                requests.exceptions.ConnectionError,
                requests.exceptions.ChunkedEncodingError,
                requests.exceptions.HTTPError,
            ) as e:
                if attempt >= max_retries - 1:
                    raise
                import time
                wait = min(2 ** (attempt + 1), 60)
                log.warning("Download error (%s), retry %d/%d in %ds...", e, attempt + 1, max_retries, wait)
                time.sleep(wait)
