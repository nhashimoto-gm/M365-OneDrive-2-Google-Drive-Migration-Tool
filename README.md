# M365 OneDrive → Google Drive Migration Tool

Microsoft 365 Business の複数アカウントの OneDrive データを、4GB ZIP チャンクに分割して Google Drive へ自動移行するツールです。

## 特徴

- **複数アカウント対応** — テナント内の全ユーザー、または指定ユーザーのみを対象に指定可能
- **4GB チャンク分割** — ZIP チャンクサイズは環境変数で変更可能
- **直接クラウド転送** — ローカルには一時ファイルのみ作成し、アップロード後即削除
- **途中再開対応** — `migration_state.json` に進捗を保存。Ctrl+C で中断後も続きから再開
- **自動リトライ** — M365 API・ダウンロード・GDrive アップロードすべてで指数バックオフリトライ
- **フォルダ構造保持** — ZIP 内に OneDrive のフォルダ階層をそのまま保持

## Google Drive の構成

```
マイドライブ（またはルートフォルダ）
├── user1@example.com/
│   ├── user1@example.com_chunk_000.zip   ← OneDrive のファイルをまとめた ZIP
│   ├── user1@example.com_chunk_001.zip
│   └── ...
└── user2@example.com/
    └── user2@example.com_chunk_000.zip
```

ZIP 内部のフォルダ構造:
```
画像/カメラ ロール/2023/01/photo.jpg
ドキュメント/報告書.docx
...
```

---

## 事前準備

- Python 3.11 以上
- Microsoft 365 グローバル管理者アカウント
- 移行先 Google アカウント

---

## セットアップ

### 1. リポジトリのクローンと依存パッケージのインストール

```powershell
git clone https://github.com/your-repo/m365-to-gdrive.git
cd m365-to-gdrive
python -m venv .venv
.venv\Scripts\Activate.ps1   # Windows
# source .venv/bin/activate  # Mac/Linux
pip install -r requirements.txt
```

---

### 2. Azure AD アプリの登録（M365 側）

#### 2-1. アプリ登録

1. [Azure ポータル](https://portal.azure.com) にグローバル管理者でサインイン
2. **Azure Active Directory** → **アプリの登録** → **新規登録**
3. 以下を入力して **登録**:

   | 項目 | 値 |
   |------|-----|
   | 名前 | `OneDrive-Migration`（任意） |
   | サポートされるアカウントの種類 | この組織ディレクトリのみ |

4. 登録後の **概要** 画面で以下をメモ:
   - **アプリケーション (クライアント) ID** → `M365_CLIENT_ID`
   - **ディレクトリ (テナント) ID** → `M365_TENANT_ID`

#### 2-2. クライアント シークレットの作成

1. 左メニュー → **証明書とシークレット** → **新しいクライアント シークレット**
2. 説明・有効期限を入力して **追加**
3. 表示された **値**（シークレット ID ではなく値）をすぐコピー → `M365_CLIENT_SECRET`

> ⚠️ 画面を離れると値が隠れて再取得できません。

#### 2-3. API アクセス許可の追加

1. 左メニュー → **API のアクセス許可** → **アクセス許可の追加**
2. **Microsoft Graph** → **アプリケーションの許可** を選択
3. 以下の権限を追加:

   | 権限 | 用途 |
   |------|------|
   | `User.Read.All` | テナントのユーザー一覧取得 |
   | `Files.Read.All` | 全ユーザーの OneDrive ファイル読み取り |

4. **「(テナント名) に管理者の同意を与えます」** → **はい**

---

### 3. Google Drive API の設定

#### 3-1. プロジェクト作成と API 有効化

1. [Google Cloud Console](https://console.cloud.google.com) を開く
2. 新規プロジェクトを作成
3. **API とサービス** → **ライブラリ** → `Google Drive API` を検索して **有効にする**

#### 3-2. OAuth 同意画面の設定

1. **API とサービス** → **OAuth 同意画面**
2. User Type: **外部** → **作成**
3. アプリ名・サポートメール・デベロッパーメールを入力して **保存して次へ**（スコープ・テストユーザーはスキップ可）
4. **テストユーザー** セクションに自分の Google アカウントを追加

#### 3-3. OAuth クライアント ID の作成

1. **API とサービス** → **認証情報** → **認証情報を作成** → **OAuth クライアント ID**
2. アプリケーションの種類: **デスクトップアプリ** → **作成**
3. JSON をダウンロードし、プロジェクトルートに `gdrive_credentials.json` として保存

---

### 4. 環境変数の設定

`.env.example` をコピーして `.env` を作成:

```powershell
Copy-Item .env.example .env
```

`.env` を編集:

```env
# Microsoft 365 / Azure AD
M365_TENANT_ID=xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx
M365_CLIENT_ID=xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx
M365_CLIENT_SECRET=your_client_secret_here

# 移行対象ユーザー（カンマ区切り。空の場合テナント全ユーザー）
# TARGET_USERS=user1@example.com,user2@example.com

# Google Drive の保存先フォルダ ID（URL の /folders/XXXX 部分。空の場合マイドライブ直下）
# GDRIVE_ROOT_FOLDER_ID=1aBcDeFgHiJkLmNoPqRsTuVwXyZ

# ZIP チャンクサイズ（バイト）デフォルト: 4GB
# CHUNK_SIZE_BYTES=4294967296
```

> **Google Drive フォルダ ID の確認方法**  
> Google Drive でフォルダを開き、URL の `https://drive.google.com/drive/folders/XXXXX` の `XXXXX` 部分がフォルダ ID です。

---

## 実行

```powershell
.venv\Scripts\Activate.ps1
python main.py
```

初回実行時はブラウザが開き Google アカウントの認証を求められます。承認後は `gdrive_token.json` にトークンが保存され、以降は自動認証されます。

### 中断と再開

`Ctrl+C` で安全に中断できます。進捗は `migration_state.json` に保存されます。

```powershell
python main.py  # 続きから自動再開
```

### 特定ユーザーのみ再実行

```env
TARGET_USERS=user1@example.com
```

---

## ファイル構成

```
m365-to-gdrive/
├── main.py              # エントリーポイント、ログ設定
├── migrator.py          # メインロジック（ユーザー列挙→ZIP→アップロード）
├── m365_client.py       # Microsoft Graph API クライアント
├── gdrive_client.py     # Google Drive API クライアント
├── state.py             # 進捗の保存・再開管理
├── config.py            # .env から設定読み込み
├── requirements.txt     # Python 依存パッケージ
├── .env.example         # 環境変数テンプレート
└── .gitignore
```

## ログ

実行ログはコンソールと `migration.log` の両方に出力されます。

```
2026-05-26 14:00:39 [INFO] Uploading user@example.com_chunk_000.zip (3943.9 MB)...
2026-05-26 14:18:10 [INFO] Uploaded user@example.com_chunk_000.zip -> GDrive ID: 1E1TRS...
```

---

## 注意事項

- **本番環境での利用前にテストユーザーで動作確認**を推奨します
- `.env` と `gdrive_credentials.json` は機密情報です。`.gitignore` に含まれており git 管理外です
- Microsoft Graph API のレート制限により大量ファイルの処理には時間がかかります
- Google Drive の空き容量が十分あることを確認してください

## ライセンス

MIT
