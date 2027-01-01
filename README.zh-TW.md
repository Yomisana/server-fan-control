<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/logo-dark-bg.svg">
  <img src="docs/logo-light-bg.svg" width="88" alt="Rackbreeze 的 logo">
</picture>

# Rackbreeze

[English](README.md)

在內部網路用任何瀏覽器看和控制伺服器風扇，手機也可以。輸入伺服器管理介面（例如 iDRAC）的 IP，就會認出廠牌和型號。

![一台伺服器的畫面](docs/screenshot.png)

*圖中是模擬的伺服器。*

- 左邊列出所有伺服器，每台都看得到最高溫和風扇百分比。總覽可以互相比較，點一台就看完整資料。
- 每顆風扇的百分比和轉速、溫度、警告門檻和耗電。
- 有歷史曲線，也會用實際讀數畫出這台機器真正的風扇曲線。
- 支援的 Dell PowerEdge 可以固定轉速和恢復自動。
- 可以從密碼管理員讀取伺服器的帳號和密碼。
- 介面有繁體中文和英文。

> **警告：固定轉速不會跟著溫度變化。設太低時，伺服器可能過熱、關機或損壞。使用風險請自行承擔。**

本專案和 Dell 或其他廠商沒有任何關係，也沒有得到他們的認可或支援。它使用 Dell 沒有公開說明的指令，韌體更新後可能失效。

## 支援哪些伺服器

| 伺服器 | 可以做什麼 |
|---|---|
| Dell PowerEdge R 和 T 系列，11G 到 13G（iDRAC 6、7、8） | 讀取和調速 |
| Dell 14G，iDRAC9 韌體 3.30 以前 | 讀取和調速 |
| Dell iDRAC9 韌體 3.34.34.34 以後 | 只能讀取，Dell 已經移除調速功能 |
| 其他 Dell 型號、其他廠牌、認不出來的機器 | 支援 IPMI 2.0 的話可以讀取 |

不確定能不能調速的機器，不會收到任何控制指令。目前只有 Dell 讀得到百分比。

目前在真機上試過的是 PowerEdge R720，iDRAC7 韌體 2.65，包括讀取、百分比、自動和固定轉速。那是用單機版試的。Docker 版已經在一台虛擬機上執行，搭配同一台伺服器使用。其他部分只用模擬器測過，歡迎回報其他型號的結果。

## 用 Docker 架在內部網路

需要一台常開、裝好 Docker 的機器。映像檔以 Ubuntu 24.04 建置，支援 amd64 和 arm64。

```bash
git clone https://github.com/Yomisana/rackbreeze.git
cd rackbreeze
docker compose up -d --build
docker compose logs
```

1. 紀錄裡會有一組設定碼。打開 `https://<那台機器的位址>:8443`。
2. 瀏覽器會提醒憑證有問題，因為憑證是服務自己產生的。請接受這個位址的憑證。
3. 輸入設定碼，並設定登入密碼。
4. 輸入伺服器管理介面的 IP、帳號和密碼，加入伺服器。請先在 iDRAC 開啟 IPMI Over LAN。讀百分比要開啟 SSH，調速要用管理員帳號。

**只能在內部網路使用。不要在路由器上轉發這個連接埠，也不要公開到網際網路。** 要從外面連線，請用 VPN。服務會拒絕公開位址的連線，但在 Docker 或代理後面時，不一定看得到真正的來源位址。

## 只在一台電腦上用，不用 Docker

適用 Linux 和 macOS，需要 Python 3.9 以上和 ipmitool（`brew install ipmitool` 或 `sudo apt install ipmitool`）：

```bash
python3 -m rackbreeze
```

它會在終端機問 IP 和密碼，再打開只有這台電腦連得到的網頁。`--status` 印一次讀數，`--auto` 恢復自動，`--help` 列出其他選項。

## 調速和安全

- 每次啟動後，要先成功按過一次「恢復自動」，才能固定轉速。這是為了確認機器回得去自動。
- 調速做到一半失敗時，工具會自己恢復自動。
- Docker 服務正常停止時，會把它固定過的風扇恢復自動。想維持固定，請加上 `--on-stop keep`。
- **執行這個工具的機器當機或斷電時，風扇會維持固定。** 伺服器會自己保留最後的設定。
- 工具不會因為溫度升高而自動調整。溫度到達伺服器自己的警告門檻時，畫面會警告，但不會改變任何設定。

## 密碼

- 伺服器的密碼不會傳回瀏覽器、不會寫進紀錄，也不會出現在指令列。
- 密碼只留在記憶體，除非你選擇存在這個服務裡，或設定了下面的來源。存下來的密碼會用登入密碼產生的金鑰加密。服務重新啟動後，要有人登入才能使用。
- 登入密碼以加鹽的 PBKDF2 雜湊保存。同一個位址連續輸錯五次，要等一分鐘。
- 忘記登入密碼時，請停止服務，刪除資料磁碟區裡的 `rackbreeze.json`。伺服器清單和存下來的密碼會一起消失。
- 連線會用服務自己產生的憑證加密。前面有自己的 HTTPS 代理時，請用 `--http`，並讓代理原樣傳遞 `Host` 標頭。
- 伺服器拒絕過的密碼不會自動重試，避免帳號被鎖。
- 第一次用 ssh 連到伺服器時，會信任它給的金鑰。之後金鑰如果變了，就會拒絕連線。

紀錄是資料磁碟區裡的 CSV 檔，每台伺服器每天一個，保留 30 天。可以用 `--keep-days` 修改。

## 搭配密碼管理員

這個工具支援從密碼管理員讀取伺服器的帳號和密碼。加主機時，網頁會問登入資料放在哪裡：

| 選擇 | 這個服務存什麼 | 重新啟動後 |
|---|---|---|
| **用密碼管理員填入**（推薦） | 只有 IP | 要有人再填一次 |
| **讓服務自己從密碼管理員讀** | 你的設定，還有伺服器上的存取權杖或檔案 | 自己連線 |
| **加密後存在這個服務裡** | IP、帳號，和用你的登入密碼加密的密碼 | 有人登入後就會連線 |
| **不記住** | 只有 IP | 要有人再輸入一次 |

### 用密碼管理員填入

網頁用的是一般的登入表單，所以 1Password、Apple 密碼和瀏覽器內建的密碼管理員都可以填入帳號和密碼。網頁看不到你用哪一個，會出現哪一個由瀏覽器的設定決定。

- **憑證警告：** 如果瀏覽器打開這個網頁時出現過憑證警告，Chrome 內建的密碼管理員不會在這裡儲存或填入。這是 [Chrome 本身的規則](https://chromium.googlesource.com/chromium/src/+/refs/heads/main/chrome/browser/password_manager/chrome_password_manager_client.cc)，其他 Chromium 瀏覽器也常常一樣。要讓它能用，你的裝置必須信任這個網頁的憑證，例如用自己網域的名稱，前面加一層反向代理，見上面的 `--http`。Safari 的 Apple 密碼和 1Password 擴充功能還沒在這種網頁上測過。
- **分辨每一組登入資料：** 這裡的登入資料都屬於同一個網址。這個網頁自己的登入固定用帳號 `rackbreeze`。有幾台伺服器的帳號相同時，請打成 `帳號@IP`，例如 `root@192.0.2.10`。否則每個帳號只留一筆的密碼管理員，會用新的蓋掉舊的。填入這種帳號時，IP 也會一起填好。
- **存給 iDRAC 自己的項目：** 網址不同，所以可能不會自動建議。請搜尋它，或把這個網頁的位址加進那個項目。

### 讓服務自己從密碼管理員讀

每台伺服器用 `--server IP 帳號 來源` 指定。密碼從「來源」讀取，帳號可以用同樣的來源，也可以直接寫。來源有兩種：

- **1Password**，直接支援：secret reference，寫成 `op://保險庫/項目/欄位`。
- **其他能寫出檔案的密碼管理員或憑證庫：** 檔案的完整路徑，例如 Docker secret 的 `/run/secrets/r720_password`。

設定請寫在 `compose.override.yaml`。Docker Compose 會自己讀它，git 也會忽略它。用 1Password 的步驟：

1. 另開一個保險庫，例如 `Servers`，只放伺服器的登入資料。服務帳號讀不到 Personal、Private、Employee 保險庫，也讀不到預設的 Shared 保險庫。
2. [建立服務帳號](https://www.1password.dev/service-accounts/get-started)，只給它讀取這個保險庫的權限。權杖只會顯示一次。
3. 在這個專案的資料夾裡，把權杖存成只有服務讀得到的檔案。貼上時畫面不會顯示。

```bash
mkdir -p -m 700 secrets
read -rsp 'Token: ' T && printf %s "$T" | sudo sh -c 'cat > secrets/op_token && chown 10001 secrets/op_token && chmod 400 secrets/op_token'; unset T
```

4. 寫好 `compose.override.yaml`，換成你的位址和 reference，再執行 `docker compose up -d --build`。

```yaml
# compose.override.yaml
services:
  fans:
    build:
      target: with-1password
    command: ["--server", "192.0.2.10", "op://Servers/R720/username", "op://Servers/R720/password"]
    secrets: [op_token]
secrets:
  op_token:
    file: ./secrets/op_token
```

用檔案時，用同樣的指令換個檔名，把每個檔案存到 `secrets/`，設定改成這樣：

```yaml
# compose.override.yaml
services:
  fans:
    command: ["--server", "192.0.2.10", "/run/secrets/r720_user", "/run/secrets/r720_password"]
    secrets: [r720_user, r720_password]
secrets:
  r720_user:
    file: ./secrets/r720_user
  r720_password:
    file: ./secrets/r720_password
```

要知道的事：

- **權杖或檔案會留在那台機器上。** 有 root 權限的人讀得到，有權杖就讀得到那個保險庫的全部內容。你隨時可以在 1Password.com 撤銷權杖。
- 服務在啟動時讀取，伺服器拒絕登入時會再讀一次。來源更新後，最慢 15 分鐘會用上，按「現在再試一次」就會立刻重讀。只改帳號時，大約要 20 分鐘。
- 來源不能從網頁設定或修改，所以只有網頁登入密碼的人，沒辦法把密碼送到別的地方。
- ipmitool 和 ssh 需要把帳號放在指令列，所以那台機器上的其他程式看得到帳號。密碼不會出現在那裡。
- 不支援 1Password Connect。

不用 Docker 時，`python3 -m rackbreeze --server 192.0.2.10 "op://Private/R720/username" "op://Private/R720/password"` 會透過 [`op` 指令](https://www.1password.dev/cli/app-integration/)問你電腦上的 1Password App，不需要權杖。

## 加入新的廠牌

每個廠牌是 `rackbreeze/vendors/` 裡的一個模組。繼承 `Readonly`，只在確定可用的型號和韌體讓 `check()` 回傳 `True`，再把類別加進 `MODULES`。下一個適合做的是 Supermicro。

## 測試

測試用真的 ipmitool 和 ssh，連到這台電腦上的模擬器。

```bash
pip install pyghmi paramiko cryptography
python3 -m unittest discover -s tests
```

## 來源和授權

改寫自 jiafeng5513 的 [dell_fans_controller](https://github.com/jiafeng5513/dell_fans_controller)，它是 [cw1997 原作](https://github.com/cw1997/dell_fans_controller)的分支。採用 Apache License 2.0，見 [LICENSE](LICENSE) 和 [NOTICE](NOTICE)。
