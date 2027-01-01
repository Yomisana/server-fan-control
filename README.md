# server-fan-control

[繁體中文](README.zh-TW.md)

See and control server fans from any browser on your LAN, phone included. Enter the IP address of a server's management interface, such as iDRAC, and it recognizes the vendor and model.

![The page with one server](docs/screenshot.png)

*The screenshot shows a simulated server.*

- Every server on one page, with each fan's percentage and RPM, temperatures, limits and power draw.
- Charts over time, and the machine's real fan curve drawn from its readings.
- Fixed fan speed and back to automatic, on supported Dell PowerEdge servers.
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

Tried on real hardware so far: a PowerEdge R720 with iDRAC7 firmware 2.65, for readings, percentages, automatic and fixed speeds. Everything else was tested with simulators. Reports from other models are welcome.

## Run it on your LAN with Docker

You need a machine that is always on, with Docker. The image builds from Ubuntu 24.04, for amd64 and arm64.

```bash
git clone https://github.com/Yomisana/server-fan-control.git
cd server-fan-control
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
python3 -m fanctl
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
- They are kept in memory only, unless you tick **Remember this password** or set up a password source, see below. A remembered password is encrypted with a key made from your login password. After a restart, the service can use it only once somebody has logged in.
- The login password is stored as a salted PBKDF2 hash. After five wrong tries from one address, that address waits a minute.
- Forgot the login password? Stop the service and delete `fanctl.json` in the data volume. The server list and remembered passwords are lost with it.
- The connection is encrypted with a self-made certificate. Behind your own HTTPS proxy, use `--http` and pass the `Host` header on unchanged.
- A password that a server refused is not tried again automatically, so that the account is not locked.
- The first ssh connection to a server trusts the key that it shows. A changed key is refused later.

Logs are CSV files in the data volume, one per server and day, kept for 30 days. Change that with `--keep-days`.

## Password managers

There are two ways, and you can use both.

### Fill in the page with a browser extension

Nothing is stored on the machine that runs the service, and after a restart somebody fills in the password again. The forms are marked so that a password manager can tell the login of this page, which has the fixed user name `server-fan-control`, from the passwords of your servers. An entry that was saved for the iDRAC's own address may not be suggested here. Search for it in the extension, or add the address of this page to the entry.

### Let the service read the password

The service then connects by itself after a restart, before anybody logs in. Each server is given with `--server IP USER SOURCE`. A source is one of these:

- the full path of a file, for example a Docker secret at `/run/secrets/r720`. Any password manager or vault that can write a file works with this.
- a 1Password secret reference, `op://vault/item/field`.

Put your settings in `compose.override.yaml`. Docker Compose reads it by itself and git ignores it. With 1Password:

1. Make a new vault, for example `Servers`, and put only the passwords of your servers in it. A service account can't read your Personal, Private or Employee vault, or the default Shared vault.
2. [Create a service account](https://www.1password.dev/service-accounts/get-started) that can only read that vault. The token is shown once.
3. In the folder of this project, save the token to a file that only the service can read. Nothing shows while you paste it.

```bash
mkdir -p -m 700 secrets
read -rsp 'Token: ' T && printf %s "$T" | sudo sh -c 'cat > secrets/op_token && chown 10001 secrets/op_token && chmod 400 secrets/op_token'; unset T
```

4. Write `compose.override.yaml` with your own address, user name and reference, then run `docker compose up -d --build`.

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

For a file, leave out `target`, save the password to `secrets/r720` in the same way, list the secret as `r720`, and use `/run/secrets/r720` as the source.

What to know:

- **The token stays on that machine.** Whoever has root there can read it, and with it everything in that vault. You can revoke it on 1Password.com at any time.
- The password is read at the start, and again when the server refuses the one in use. A new password in the source is picked up within 15 minutes, or at once with **Try again now**.
- Sources can't be set or changed from the page, so the login of this page is not enough to send a secret somewhere else.
- 1Password Connect is not supported.

Without Docker, `python3 -m fanctl --server 192.0.2.10 root "op://Private/R720/password"` asks the 1Password app on your computer through the [`op` command](https://www.1password.dev/cli/app-integration/), so no token is needed.

## Add a vendor

Each vendor is one module in `fanctl/vendors/`. Subclass `Readonly`, return `True` from `check()` only for models and firmware that are known to work, and add the class to `MODULES`. Supermicro would be a good next one.

## Tests

The tests use the real ipmitool and ssh against simulators on this computer.

```bash
pip install pyghmi paramiko cryptography
python3 -m unittest discover -s tests
```

## Credits and license

Based on [dell_fans_controller](https://github.com/jiafeng5513/dell_fans_controller) by jiafeng5513, a fork of [the original by cw1997](https://github.com/cw1997/dell_fans_controller). Apache License 2.0, see [LICENSE](LICENSE) and [NOTICE](NOTICE).
