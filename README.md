# voc_research

`main/app.py` 是現有 Streamlit Community Cloud App 的來源。新版入口保留 Moodle GIFT 頁作為預設，並新增 VocabResearch 教師頁。

## 本機驗收

在儲存庫根目錄執行：

```text
python -m pip install -r requirements.txt
python -m unittest discover -s tests -p "test_*.py"
npm install
npm run test:db
npm run test:browser
python -m streamlit run app.py
```

Chrome 測試使用隔離的 PGlite PostgreSQL 與真實學生頁面。若系統上的 Chrome 不在 Playwright 預設路徑，設定 `VOCAB_E2E_CHROME` 指向執行檔，或使用 `npx playwright-core install chromium`。可選的 Supabase HTTP 測試變數記在 `tests/cloud-browser.test.mjs`，僅供合成測試環境使用。

## 隔離 Community Cloud App

- 部署獨立的測試 App，選擇開發分支、`app.py` 和 Python 3.12。現有 `voc_research` App 綁定 `main`。
- 在隔離 Supabase 專案先核對遷移史。空白測試庫依序套用所有 migration。既有資料庫依遷移史僅審查及套用尚未執行的增量 migration。正式環境需先確認安全設定與權限。
- 由資料庫管理者在受控連線建立專用 LOGIN 角色，例如 `vocab_teacher_web`，啟用繼承，停用 superuser、createrole、createdb、replication 及 bypassrls，僅授予 `vocab_teacher_runtime` 成員資格。使用管理端安全輸入方式設定密碼，勿把密碼放入指令歷史或 SQL 檔。不要將私有 schema 加到 Data API exposed schemas。
- 以 OIDC 提供者的正確 issuer 與穩定 subject，在 `vocab_teacher.identities` 登錄已核准的教師。Streamlit 驗證登入，資料庫每次操作重新確認帳號仍啟用。停權可將 `active` 設為 false。教師僅查閱其負責的課程與學生。研究紀錄不經由瀏覽器持有的資料庫憑證。
- 以官方 OIDC 設定啟用 Streamlit 身分驗證。回呼使用測試 App 的 `/oauth2callback`。確認 Community Cloud 帳號的私有 App 額度及現有 Moodle 使用者可見性，再規劃正式切換。
- 教師資料庫使用 Supabase Session Pooler，使用者格式為 `vocab_teacher_web.<PROJECT_REF>`。以 `sslmode=verify-full` 及受信任 CA 驗證。App Secrets 範例僅列欄位：

```toml
[auth]
redirect_uri = "https://<test-app>.streamlit.app/oauth2callback"
cookie_secret = "<random-secret>"
client_id = "<oidc-client-id>"
client_secret = "<oidc-client-secret>"
server_metadata_url = "<oidc-discovery-url>"

[teacher]
issuer = "<exact-oidc-issuer>"
dsn = "<restricted postgres DSN with sslmode=verify-full>"
ssl_root_cert_pem = "<Supabase public CA PEM, when not provided through an existing sslrootcert path>"
test_branch = "codex/vocab-cloud-test-synthetic"
project_url = "https://<isolated-project-ref>.supabase.co"
publishable_key = "<isolated-project-publishable-key>"
github_token = "<repository-scoped contents-write credential>"
```

測試分支必須預先存在，且未綁定 GitHub Pages 或正式 App。發布私有答案鍵後才提交公開檔案，GitHub 連線失敗可用相同版本與內容重試。改動同版內容需提高版本號。正式公開教材目的地需另行確認。

## 私人資料

教師可在 GUI 匯入既有課文 JSON（冊、課、對話／文章）與既有草稿 JSON（含 `lesson_key`、`meta`、`rows`）。舊詞庫可先用原專案的轉換器產生含三語詞義的草稿，再匯入。部署儲存庫不含正式教材、詞庫、草稿與答案鍵。未獲授權前，僅匯入合成資料。

私人文件按教師、名稱與修訂儲存在 PostgreSQL。相同內容可重送，過時的編輯會收到衝突提示。發布以課程 ID、版本及公開內容摘要比對，私人答案只登錄至資料庫。資料庫稽核保存操作者、時間、操作和資源識別，排除 PIN 與私有作答內容。

## 研究資料結構檢核

[研究資料欄位、指標及延宕測驗缺口](RESEARCH.md)

## 合成學習歷程驗收

在開發環境執行：

```text
python -m pip install -r requirements.txt "openpyxl>=3.1,<4"
npm install
npm run synthetic
npm run test:study
```

`npm run synthetic` 以固定種子 20261125 建立合成 PostgreSQL 資料並核對筆數。每次啟動都在獨立 PGlite 記憶體 DB 重新產生，流程結束自動銷毀，不需要連線字串，也沒有清除正式資料的指令。`npm run test:study` 重新產生同一資料集，經授權 SQL 對帳、操作五個 Streamlit 研究頁面、讀回 CSV 與 Excel 比較。大量歷史日期以測試專用種入，真實作答送出、斷線重送和首次延宕鎖定由小型 RPC 及 Chrome 測試另外驗證。
[隔離雲端整合驗收紀錄](CLOUD_ACCEPTANCE.md)

## 先導研究：跨週累進、遞減及第四週延宕

1. 建立新先導研究課次 ID（不要沿用舊設計的課程 ID），編輯整課草稿。勾選「先導研究：跨週累進練習與第四週延宕」，指定進課週週一。
2. 每個生詞預設「尚未教／未指定」，教師可批次標記實際授課日，並選擇「第二週保留至」。進課週按實際進度累積，不強制平均分配或每天新增。主要生詞可在週二、三教完，之後維持累積詞組，或隨堂加入零星補充詞；週五與第二週、延宕版本發布前，確認未指定授課日的詞，未教到的詞取消納入。第二週週一複習已教全課，之後逐日遞減，教師自行決定需保留的弱點詞。使用上一課已儲存草稿比對新舊詞總量。
3. 在每日發布前選擇當日版本，學生頁只顯示臺灣當天的排程。新舊課為兩個工作階段，保持原課 ID 與 word_id 以對應延宕。第三週沒有排定本課練習；版本登錄後不可改寫當天研究內容。第四週全課版本使用 -w4 後綴，應在全課生詞確定後發布。
4. 研究資料頁勾選「先導研究：第四週全班延宕測驗」，貼上全班已授權的學生代碼，輸入原課 ID、-w4 版本及進課週一，教師選擇第四週任一平日。僅當日開放正式測驗，第一次提交後鎖定；缺考另排補測。教師可在原定日期未過、無交卷及無補測的情況下於第四週內改期。
5. 測後教學複習不經由這個研究日常練習排程蒐集；如需使用數位練習，應與研究資料隔離。延宕時間採實際最後一次該課該詞已確認填空作答日到測驗日；同詞跨課再次出現及同日上傳時間不確定另標。研究資料以新課程 ID 篩選；新舊延宕制度不應直接統合。

先導研究需要新增 202612190008_week4_schedule.sql，既有 001–007 不修改、不重跑；僅在確認 Supabase 恢復、完成備份並核對已套用的 migration 後，於獲准環境執行 008。**不要 Reset Database。** 此分支不直接部署正式系統。舊作答資料仍用原本第 8–14 日規則，並標記 legacy；新版標記 week4。延宕頁不提供即時答案回饋，但學生公開教材仍能從檔案取得詞彙，不能當成高保密試題系統，請於監督下施測。

### 日常教師出題（先導研究 v3）
教師端 `/teacher` 首頁先顯示「建立練習題」，JSON／ZIP 匯入移至最後的「教材庫維護」。
受授權的教師可一次匯入私人教材庫 ZIP（只含 UTF-8 `teacher_book.json`，解壓上限 2 MB），不必每天處理 JSON。私人源教材與完整詞庫不得放入公開 GitHub。
下拉選冊課及課文節次、多選當前需練習的詞彙、輸入補充詞，再按「產生練習題」。依課次＋詞彙精準擷取既有三語詞義及當課填空句，其他課同詞僅採無歧義的詞義候選；拼音使用離線字典候選。教師必須校對既有詞義初稿及多音字。無資料則標記缺漏，教師可逐詞修訂。日後從同一草稿使用「追加已教教材詞／補充詞」，不重複增加同詞，不覆寫先前修訂、授課日與複習設定。先導研究的既有跨週排程與第四週延宕安排保持不變。
若有經授權的原教材 JSON 與三語詞義底稿，可用 `prepare_private_book.py --book ... --lexicon ... --out ...` 在本機產生私人匯入包。不得將生成的教材包加入版本控制。

## 隔離測試教室

由 codex/voc-research-cloud-teacher 的 a380df6 建立 codex/test-classroom。
Community Cloud 使用獨立 App、Python 3.12、sandbox_app.py 及專用 [demo] Secrets
（teacher、teacher_password、student、student_password、publishable、capability）。
測試教室只存取 VocabResearch Integration 的 vocab_demo.workspace。
202612260001 是獨立增量，僅供測試環境。不可依遷移清單自動重跑以往用 SQL Editor 執行的版本。
測試用帳號不得授予原教師、學生或管理角色。

三個合成生詞提供翻面字卡、語音與越南語配對、填空、每日鎖定與跨日首次答對統計。
共用測試帳號不能使用私人教材、研究匯出與延宕測驗管理。請勿輸入個資。
教師重設限今日測試練習。使用 node --test tests/demo.test.mjs 及 Python unittest 驗證。
node tests/demo_browser.mjs 使用本機暫存資料。加 --cloud 會寫入並重設當日測試資料，
僅限已確認無其他使用者且今日無紀錄時執行。
