<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/logo-dark-bg.svg">
  <img src="docs/logo-light-bg.svg" width="88" alt="The Rackbreeze logo">
</picture>

# Rackbreeze

[繁體中文](README.zh-TW.md)

See and control server fans from any browser on your LAN, phone included. Enter the IP address of a server's management interface, such as iDRAC, and it recognizes the vendor and model.

![The page with one server](docs/screenshot.png)

*The screenshot shows a simulated server.*

- All servers in a list on the left, with the hottest temperature and the fan percentage of each. The overview compares them, and a click shows one in full.
- Each fan's percentage and RPM, temperatures, limits and power draw.
- Charts over time, and the machine's real fan curve drawn from its readings.
- Fixed fan speed and back to automatic, on supported Dell PowerEdge servers.
- Reads the user name and password of your servers from a password manager, if you want.
- English and Traditional Chinese.

> **Warning: a fixed fan speed does not follow the temperature. If it is too low, the server can overheat, shut down or be damaged. You use this at your own risk.**

This project is not affiliated with, endorsed by or supported by Dell or any other vendor. It uses undocumented Dell commands that firmware updates can remove.

## Which servers

| Server | What works |
|---|---|
| Dell PowerEdge R and T series, 11G to 13G (iDRAC 6, 7, 8) | Readings and fan control |
| Dell 14G with iDRAC9 firmware up to 3.30 | Readings and fan control |
| Dell with iDRAC9 firmware 3.34.34.34 or later | Readings only. Dell removed fan control |
| Other Dell models, other vendors, unknown machines | Readings only, if they speak IPMI 2.0 |

A machine that is not known to support fan control never gets a control command. Percentages can be read from Dell servers only.

Tried on real hardware so far: a PowerEdge R720 with iDRAC7 firmware 2.65, for readings, percentages, automatic and fixed speeds. That was with the version that runs on one computer. The Docker version runs on a virtual machine and is used with the same server. Everything else was tested with simulators. Reports from other models are welcome.

## Run it on your LAN with Docker

You need a machine that is always on, with Docker. The image builds from Ubuntu 24.04, for amd64 and arm64.

```bash
git clone https://github.com/Yomisana/rackbreeze.git
cd rackbreeze
docker compose up -d --build
docker compose logs
```

1. The log shows a setup code. Open `https://<address of that machine>:8443`.
2. Your browser warns about the certificate, because the service made it itself. Accept it for this address.
3. Enter the setup code and choose a login password.
4. Add a server with its management IP address, user name and password. Turn on IPMI over LAN in the iDRAC first. SSH is needed for the percentages, and fan control needs an administrator account.

**Use it on your LAN only. Do not forward the port from your router or publish it on the internet.** For access from outside, use a VPN. The service refuses clients with public addresses, but behind Docker or a proxy it can't always see the real address.

## Run it on one computer, without Docker

For Linux and macOS with Python 3.9 or later and ipmitool (`brew install ipmitool`, or `sudo apt install ipmitool`):

```bash
python3 -m rackbreeze
```

It asks for the address and password in the terminal and opens a page that only this computer can reach. `--status` prints the readings once, `--auto` goes back to automatic, and `--help` lists the rest.

## Fan control and safety

- A fixed speed is locked until **Automatic** has worked once since the start. This shows that the machine can go back.
- If setting a speed fails halfway, the tool goes back to automatic by itself.
- When the Docker service is stopped normally, it puts the fans that it fixed back on automatic. Use `--on-stop keep` to leave them fixed.
- **After a crash or a power loss of the machine that runs this tool, the fans stay fixed.** The server keeps the last setting by itself.
- The tool does not react to heat. It shows a warning when a temperature reaches the server's own warning limit, but it changes nothing.

## Passwords

- Server passwords are never sent back to the browser, logged, or put on a command line.
- They are kept in memory only, unless you choose to store them in this service or set up a source, see below. A stored password is encrypted with a key made from your login password. After a restart, the service can use it only once somebody has logged in.
- The login password is stored as a salted PBKDF2 hash. After five wrong tries from one address, that address waits a minute.
- Forgot the login password? Stop the service and delete `rackbreeze.json` in the data volume. The server list and stored passwords are lost with it.
- The connection is encrypted with a self-made certificate. Behind your own HTTPS proxy, use `--http` and pass the `Host` header on unchanged.
- A password that a server refused is not tried again automatically, so that the account is not locked.
- The first ssh connection to a server trusts the key that it shows. A changed key is refused later.

Logs are CSV files in the data volume, one per server and day, kept for 30 days. Change that with `--keep-days`.

## Password managers

This tool supports reading the user name and password of your servers from a password manager. When you add a server, the page asks where its login is kept:

| Choice | What this service stores | After a restart |
|---|---|---|
| **Fill in from a password manager** (recommended) | The IP address only | Somebody fills it in again |
| **Let the service read it from a password manager** | Your settings, and an access token or files on the server | It connects by itself |
| **Store it in this service, encrypted** | The IP address, the user name, and the password encrypted with your login password | It connects once somebody logs in |
| **Don't remember it** | The IP address only | Somebody types it again |

### Fill in from a password manager

The page has ordinary login forms, so 1Password, Apple Passwords and the password managers built into browsers can fill in both fields. A web page can't see which one you have. Your browser's settings decide which one appears.

- **Certificate warnings.** If your browser showed a certificate warning for this page, Chrome's own password manager does not save or fill here. This is [built into Chrome](https://chromium.googlesource.com/chromium/src/+/refs/heads/main/chrome/browser/password_manager/chrome_password_manager_client.cc), and Chromium browsers often behave the same. It works once your devices trust the certificate, for example with a name in your own domain and a reverse proxy in front, see `--http` above. Apple Passwords in Safari and the 1Password extension were not tested with such a page.
- **Which login is which.** Every login here belongs to one web address. The login of this page always has the user name `rackbreeze`. If several servers have the same user name, enter it as `name@IP`, such as `root@192.0.2.10`. Otherwise a password manager that keeps one entry per user name replaces one with the other. When such an entry is filled in, the IP address is filled in too.
- **An entry saved for the iDRAC itself** may not be suggested, because it has another address. Search for it, or add the address of this page to the entry.

### Let the service read it from a password manager

Each server is given with `--server IP USER SOURCE`. The password is read from `SOURCE`. `USER` is a source of the same kind, or simply the user name. A source is one of these:

- **1Password**, supported directly: a secret reference, `op://vault/item/field`.
- **Any other password manager or vault** that can write a file: the full path of that file, for example a Docker secret at `/run/secrets/r720_password`.

Put your settings in `compose.override.yaml`. Docker Compose reads it by itself and git ignores it. With 1Password:

1. Make a new vault, for example `Servers`, and put only the logins of your servers in it. A service account can't read your Personal, Private or Employee vault, or the default Shared vault.
2. [Create a service account](https://www.1password.dev/service-accounts/get-started) that can only read that vault. The token is shown once.
3. In the folder of this project, save the token to a file that only the service can read. Nothing shows while you paste it.

```bash
mkdir -p -m 700 secrets
read -rsp 'Token: ' T && printf %s "$T" | sudo sh -c 'cat > secrets/op_token && chown 10001 secrets/op_token && chmod 400 secrets/op_token'; unset T
```

4. Write `compose.override.yaml` with your own address and references, then run `docker compose up -d --build`.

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

With files, save each one to `secrets/` with the same command and another file name, and use this instead:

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

What to know:

- **The token or files stay on that machine.** Whoever has root there can read them, and with the token everything in that vault. You can revoke a token on 1Password.com at any time.
- The source is read at the start and again when the server refuses the sign-in. A changed one is picked up within 15 minutes, or at once with **Try again now**. After a change of the user name it can take about 20 minutes.
- Sources can't be set or changed from the page, so the login of this page is not enough to send a secret somewhere else.
- ipmitool and ssh need the user name on their command line, so other programs on that machine can see it. The password is never there.
- 1Password Connect is not supported.

Without Docker, `python3 -m rackbreeze --server 192.0.2.10 "op://Private/R720/username" "op://Private/R720/password"` asks the 1Password app on your computer through the [`op` command](https://www.1password.dev/cli/app-integration/), so no token is needed.

## Add a vendor

Each vendor is one module in `rackbreeze/vendors/`. Subclass `Readonly`, return `True` from `check()` only for models and firmware that are known to work, and add the class to `MODULES`. Supermicro would be a good next one.

## Tests

The tests use the real ipmitool and ssh against simulators on this computer.

```bash
pip install pyghmi paramiko cryptography
python3 -m unittest discover -s tests
```

## Credits and license

Based on [dell_fans_controller](https://github.com/jiafeng5513/dell_fans_controller) by jiafeng5513, a fork of [the original by cw1997](https://github.com/cw1997/dell_fans_controller). Apache License 2.0, see [LICENSE](LICENSE) and [NOTICE](NOTICE).
