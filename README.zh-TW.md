# server-fan-control

[English](README.md)

在內部網路用任何瀏覽器看和控制伺服器風扇，手機也可以。輸入伺服器管理介面（例如 iDRAC）的 IP，就會認出廠牌和型號。

![一台伺服器的畫面](docs/screenshot.png)

*圖中是模擬的伺服器。*

- 一頁看完所有伺服器，包括每顆風扇的百分比和轉速、溫度、警告門檻和耗電。
- 有歷史曲線，也會用實際讀數畫出這台機器真正的風扇曲線。
- 支援的 Dell PowerEdge 可以固定轉速和恢復自動。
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

目前在真機上試過的是 PowerEdge R720，iDRAC7 韌體 2.65，包括讀取、百分比、自動和固定轉速。其他部分只用模擬器測過，歡迎回報其他型號的結果。

## 用 Docker 架在內部網路

需要一台常開、裝好 Docker 的機器。映像檔以 Ubuntu 24.04 建置，支援 amd64 和 arm64。

```bash
git clone https://github.com/Yomisana/server-fan-control.git
cd server-fan-control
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
python3 -m fanctl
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
- 密碼只留在記憶體，除非你勾選「記住這個密碼」，或設定了下面的密碼來源。記住的密碼會用登入密碼產生的金鑰加密。服務重新啟動後，要有人登入才能使用。
- 登入密碼以加鹽的 PBKDF2 雜湊保存。同一個位址連續輸錯五次，要等一分鐘。
- 忘記登入密碼時，請停止服務，刪除資料磁碟區裡的 `fanctl.json`。伺服器清單和記住的密碼會一起消失。
- 連線會用服務自己產生的憑證加密。前面有自己的 HTTPS 代理時，請用 `--http`，並讓代理原樣傳遞 `Host` 標頭。
- 伺服器拒絕過的密碼不會自動重試，避免帳號被鎖。
- 第一次用 ssh 連到伺服器時，會信任它給的金鑰。之後金鑰如果變了，就會拒絕連線。

紀錄是資料磁碟區裡的 CSV 檔，每台伺服器每天一個，保留 30 天。可以用 `--keep-days` 修改。

## 搭配密碼管理工具

有兩種方式，可以同時用。

### 用瀏覽器擴充功能填網頁

執行服務的機器上不會存任何密碼，重新啟動後要有人再填一次。網頁登入用固定的帳號 `server-fan-control`，表單也標示清楚，讓密碼管理工具分得出網頁登入和伺服器的密碼。如果項目當初是存給 iDRAC 自己的網址，在這裡可能不會自動建議。請在擴充功能裡搜尋，或把這個網頁的位址加進那個項目。

### 讓服務自己讀密碼

服務重新啟動後會自己連線，不用等人登入。每台伺服器用 `--server IP 帳號 來源` 指定。來源有兩種：

- 檔案的完整路徑，例如 Docker secret 的 `/run/secrets/r720`。能把密碼寫成檔案的密碼管理工具或憑證庫都可以用。
- 1Password 的 secret reference：`op://保險庫/項目/欄位`。

設定請寫在 `compose.override.yaml`。Docker Compose 會自己讀它，git 也會忽略它。用 1Password 的步驟：

1. 另開一個保險庫，例如 `Servers`，只放伺服器的密碼。服務帳號讀不到 Personal、Private、Employee 保險庫，也讀不到預設的 Shared 保險庫。
2. [建立服務帳號](https://www.1password.dev/service-accounts/get-started)，只給它讀取這個保險庫的權限。權杖只會顯示一次。
3. 在這個專案的資料夾裡，把權杖存成只有服務讀得到的檔案。貼上時畫面不會顯示。

```bash
mkdir -p -m 700 secrets
read -rsp 'Token: ' T && printf %s "$T" | sudo sh -c 'cat > secrets/op_token && chown 10001 secrets/op_token && chmod 400 secrets/op_token'; unset T
```

4. 寫好 `compose.override.yaml`，換成你的位址、帳號和 reference，再執行 `docker compose up -d --build`。

```yaml
# compose.override.yaml
services:
  fans:
    build:
      target: with-1password
    command: ["--server", "192.0.2.10", "root", "op://Servers/R720/password"]
    secrets: [op_token]
secrets:
  op_token:
    file: ./secrets/op_token
```

改用檔案時，拿掉 `target`，用同樣的方式把密碼存到 `secrets/r720`，secret 的名稱寫 `r720`，來源寫 `/run/secrets/r720`。

要知道的事：

- **權杖會留在那台機器上。** 有 root 權限的人讀得到它，也就讀得到那個保險庫的全部內容。你隨時可以在 1Password.com 撤銷。
- 服務在啟動時讀密碼，伺服器拒絕目前的密碼時會再讀一次。來源換成新密碼後，最慢 15 分鐘會用上，按「現在再試一次」就會立刻重讀。
- 來源不能從網頁設定或修改，所以只有網頁登入密碼的人，沒辦法把密碼送到別的地方。
- 不支援 1Password Connect。

不用 Docker 時，`python3 -m fanctl --server 192.0.2.10 root "op://Private/R720/password"` 會透過 [`op` 指令](https://www.1password.dev/cli/app-integration/)問你電腦上的 1Password App，不需要權杖。

## 加入新的廠牌

每個廠牌是 `fanctl/vendors/` 裡的一個模組。繼承 `Readonly`，只在確定可用的型號和韌體讓 `check()` 回傳 `True`，再把類別加進 `MODULES`。下一個適合做的是 Supermicro。

## 測試

測試用真的 ipmitool 和 ssh，連到這台電腦上的模擬器。

```bash
pip install pyghmi paramiko cryptography
python3 -m unittest discover -s tests
```

## 來源和授權

改寫自 jiafeng5513 的 [dell_fans_controller](https://github.com/jiafeng5513/dell_fans_controller)，它是 [cw1997 原作](https://github.com/cw1997/dell_fans_controller)的分支。採用 Apache License 2.0，見 [LICENSE](LICENSE) 和 [NOTICE](NOTICE)。
