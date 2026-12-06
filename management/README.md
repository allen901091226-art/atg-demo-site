# ATG 營運後台

狀態：程式與 API 測試完成；尚未部署、尚未連接公開網站。

## 功能

- 管理員密碼登入、一次性啟用、8 小時登入期限與登出。
- Head 結尾、Body 開頭、Body 結尾三個代碼欄位，各自啟用或停用。
- 草稿儲存、確認發佈、隔離預覽、發佈紀錄與載入歷史草稿。
- 一鍵停用所有已發佈代碼；保留最近 20 個版本。
- SQLite 永久儲存、版本衝突偵測、CSRF 保護與登入限速。

保留原本的公開展示頁及網址。後台必須使用另一個 origin，避免公開頁面的自訂 JavaScript 取得管理員權限。

## 部署後台到 Render

本專案需要 Python Web Service 與永久磁碟；不能部署成 Static Site。付費建立資源之前須先取得使用者的費用核准。

1. 將本資料夾放在既有 repository 的 `management/` 中；原始 `index.html` 留在 repository 根目錄。
2. 新建 Python Web Service，root directory 設為 `management`。
3. Build command：`pip install -r requirements.txt`
4. Start command：`gunicorn 'app:create_app()' --bind 0.0.0.0:$PORT --workers 1 --threads 4 --timeout 30 --access-logfile -`
5. Health check path：`/healthz`
6. 掛載 1 GB 永久磁碟，mount path 為 `/var/data`。
7. 環境變數：

| 變數 | 值 |
| --- | --- |
| `APP_ORIGIN` | 後台服務實際的 HTTPS origin，不含路徑 |
| `PUBLIC_SITE_ORIGIN` | `https://atg-demo-site.onrender.com` |
| `DATA_DIR` | `/var/data` |
| `SETUP_TOKEN` | 新生成的至少 32 個字元隨機值；不可存入 Git 或公開檔案 |

8. 開啟後台 `/admin/`，輸入啟用碼並設定至少 12 個字元密碼。完成後可刪除 `SETUP_TOKEN` 環境變數，重新部署不會影響已建立帳號。
9. 檢查登入、草稿、發佈、歷史還原與登出功能。

SQLite 的設定、密碼雜湊和 session 僅存在永久磁碟中；磁碟不可透過公開網站提供下載。不要把 data/ 上傳到 Git。

## 接上原本的公開網站

後台健康檢查通過後，使用實際後台 origin 執行：

```bash
python3 integrate.py https://YOUR-ACTUAL-ADMIN-HOST --source index.html --output index.integrated.html
```

先比較生成檔，再將生成檔取代公開 repository 根目錄的 index.html。這只加入三個同步 script 掛載點，其餘原頁內容不變。Render 靜態網站會自動部署。原站瀏覽器逐一載入已發佈的 head、body_start、body_end 內容，草稿不公開。網路無法取得後台時，掛載腳本會失敗，原頁其餘內容仍保留；瀏覽器等待網路逾時可能延遲載入，所以建議後台使用不會閒置休眠的服務。

公開頁與後台必須維持不同 origin。勿把公開頁 HTML 放在後台服務直接提供，也不要取消隔離預覽的 sandbox 或允許 allow-same-origin。

## 驗證

```bash
python3 -m unittest -v test_app.py
node --check app.js
```

已通過 8 項測試：登入與登出、啟用與密碼雜湊、CSRF／跨來源阻擋、草稿與發佈與還原及重新啟動保存、欄位與大小驗證、限速、預覽隔離、插入點完整性。

尚未執行部署後瀏覽器整合測試。正式上線前應驗證三個插入位置執行次序、手機後台排版、啟用／停用、以及伺服器重新部署後的設定保存。
