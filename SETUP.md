# M365 OneDrive → Google Drive 移行ツール セットアップ手順

## 前提
- Python 3.11+
- M365 グローバル管理者アカウント
- Google アカウント（移行先）

---

## STEP 1: Python 依存パッケージのインストール

```powershell
cd C:\ttyUse\claude\m365_to_gdrive
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

---

## STEP 2: Azure AD アプリの登録

1. https://portal.azure.com → **Azure Active Directory** → **アプリの登録** → **新規登録**
2. 名前: `OneDrive-Migration`（任意）、サポートされるアカウントの種類: 「この組織ディレクトリのみ」
3. 登録後、**概要**ページで以下をメモ:
   - **アプリケーション（クライアント）ID** → `M365_CLIENT_ID`
   - **ディレクトリ（テナント）ID** → `M365_TENANT_ID`
4. **証明書とシークレット** → **新しいクライアントシークレット** → 値をメモ → `M365_CLIENT_SECRET`
5. **API のアクセス許可** → **アクセス許可の追加** → **Microsoft Graph** → **アプリケーションの許可**
   - `Files.Read.All` にチェック → 追加
6. **グローバル管理者の同意を与える** ボタンをクリック

---

## STEP 3: Google Drive API の設定

1. https://console.cloud.google.com → 新規プロジェクト作成
2. **API とサービス** → **有効な API とサービス** → `Google Drive API` を有効化
3. **認証情報** → **認証情報を作成** → **OAuth クライアント ID**
   - アプリの種類: **デスクトップアプリ**
4. JSON をダウンロードし、`gdrive_credentials.json` として保存:
   ```
   C:\ttyUse\claude\m365_to_gdrive\gdrive_credentials.json
   ```
5. **OAuth 同意画面** → テストユーザーに自分のGoogleアカウントを追加

---

## STEP 4: .env ファイルの作成

```powershell
Copy-Item .env.example .env
```

`.env` を編集して値を設定:

```env
M365_TENANT_ID=xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx
M365_CLIENT_ID=xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx
M365_CLIENT_SECRET=your_secret_here

# 対象ユーザーを限定する場合（空=全ユーザー）
TARGET_USERS=user1@example.com,user2@example.com

# Google Drive の保存先フォルダID（空=マイドライブ直下）
# GDRIVE_ROOT_FOLDER_ID=1aBcDeFgHiJkLmNoPqRsTuVwXyZ
```

---

## STEP 5: 実行

```powershell
.venv\Scripts\Activate.ps1
python main.py
```

初回実行時、ブラウザが開き Google アカウントの認証を求められます。
承認するとトークンが `gdrive_token.json` に保存され、以降は自動認証されます。

### 中断と再開

Ctrl+C で中断しても進捗は `migration_state.json` に保存されます。
再実行すると完了済みのファイル・ユーザーはスキップされます。

---

## Google Drive の構成

```
(ルートフォルダ or マイドライブ直下)
├── user1@example.com/
│   ├── user1_at_example_com_chunk_000.zip  ← OneDrive全ファイル
│   └── user1_at_example_com_chunk_001.zip  ← 4GB超えた場合
└── user2@example.com/
    └── user2_at_example_com_chunk_000.zip
```

ZIP内部はOneDriveのフォルダ構造をそのまま保持します。

---

## ログ

実行ログは `migration.log` にも出力されます。
エラーが発生したファイルはスキップされ、ログに記録されます。
