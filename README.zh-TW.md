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
- 密碼只留在記憶體，除非你勾選「記住這個密碼」。記住的密碼會用登入密碼產生的金鑰加密。服務重新啟動後，要有人登入才能使用。
- 登入密碼以加鹽的 PBKDF2 雜湊保存。同一個位址連續輸錯五次，要等一分鐘。
- 忘記登入密碼時，請停止服務，刪除資料磁碟區裡的 `fanctl.json`。伺服器清單和記住的密碼會一起消失。
- 連線會用服務自己產生的憑證加密。前面有自己的 HTTPS 代理時，請用 `--http`，並讓代理原樣傳遞 `Host` 標頭。
- 第一次用 ssh 連到伺服器時，會信任它給的金鑰。之後金鑰如果變了，就會拒絕連線。

紀錄是資料磁碟區裡的 CSV 檔，每台伺服器每天一個，保留 30 天。可以用 `--keep-days` 修改。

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
