# Putting the site on the server (Natro XCloud 2, Ubuntu 24.04)

From a fresh server to the site at `https://<domain>`. About an hour, most of it waiting.
Nothing here sends a key or a password anywhere: the project lead types them on the server herself.

**What runs where:**
- `cbt-site`: the site (uvicorn, `server.main:app`), as the user `cbt` without administrator rights. It listens only on `127.0.0.1:8000`.
- Caddy: HTTPS with a free Let's Encrypt certificate (renewed by itself), in front of the site. `/api/robot/*` does not exist from outside.
- The firewall lets in only SSH (22), HTTP (80) and HTTPS (443).
- The data: `/home/cbt/cbt-data`. The code: `/home/cbt/cbt-persona-robot`. The keys: `/home/cbt/cbt-persona-robot/llm_core/.env`.

## 1. DNS (in the Natro panel, right after buying)

Two **A records** pointing to the server's IP address:

| Name | Type | Value |
|---|---|---|
| `@` | A | the server's IP |
| `www` | A | the server's IP |

Check from your computer (PowerShell): `nslookup <domain>` must show the server's IP. It can take minutes to hours. HTTPS (step 6) works only after this.

## 2. The first login, and a key instead of a password

On your computer, once (PowerShell). Skip the first line if you already have a key in `C:\Users\<you>\.ssh\id_ed25519.pub`:

```powershell
ssh-keygen -t ed25519
type $env:USERPROFILE\.ssh\id_ed25519.pub | ssh root@<IP> "mkdir -p ~/.ssh && cat >> ~/.ssh/authorized_keys"
```

The second line asks for the root password from Natro: **type it yourself**, nobody else needs it. From now on `ssh root@<IP>` lets you in with the key.

Then, on the server, switch off logins with a password. The simplest way that cannot be undone by another file: a file of its own that is read first (done on the Natro server on 3 Dec):

```bash
printf 'PasswordAuthentication no
KbdInteractiveAuthentication no
PermitRootLogin prohibit-password
' > /etc/ssh/sshd_config.d/00-keys-only.conf
sshd -t && systemctl reload ssh
```

The older way, editing the main file (only after the key works: test `ssh root@<IP>` in a new window first):

```bash
sed -i 's/^#\?PasswordAuthentication .*/PasswordAuthentication no/' /etc/ssh/sshd_config
systemctl restart ssh
```

## 3. The code (the repository is private: a read-only key for this server)

On the server:

```bash
adduser --disabled-password --gecos "" cbt          # setup.sh does this too; harmless twice
sudo -u cbt ssh-keygen -t ed25519 -N "" -f /home/cbt/.ssh/id_ed25519
cat /home/cbt/.ssh/id_ed25519.pub
```

On GitHub: the repository → Settings → Deploy keys → Add deploy key. Paste that line, name it "Natro server", **leave "Allow write access" off**. Then on the server:

```bash
sudo -u cbt git clone git@github.com:DinaraYanar/cbt-persona-robot.git /home/cbt/cbt-persona-robot
sudo -u cbt git -C /home/cbt/cbt-persona-robot checkout dinara/site    # until it is merged into main
```

## 4. The system: setup.sh

```bash
sudo bash /home/cbt/cbt-persona-robot/deploy/setup.sh <domain>
```

It updates the system, turns on the firewall and automatic security updates, installs Python with the exact packages of `server/requirements.txt`, Caddy for HTTPS, and the service `cbt-site` (not started yet).

## 5. The keys and the data

**The keys.** Type them yourself, on the server:

```bash
sudo -u cbt nano /home/cbt/cbt-persona-robot/llm_core/.env
sudo chmod 600 /home/cbt/cbt-persona-robot/llm_core/.env
```

The same lines as in `llm_core/.env` on your computer, **including the HMAC secret key**. The participant codes and the transcript codes are made from it: with a different key, the codes on the server will not match. Add `ELEVENLABS_API_KEY` and the voices (`CBT_VOICE_F`, `CBT_VOICE_M`, `CBT_VOICE_X`) when you have them.

**The data** (decision of 2 Dec 2026): the pilot starts from an **empty data folder**. Only three things are copied from your computer:
- `data/users.json`: the team's accounts (so nobody needs a new code or password);
- `logs/id_keybook.json`: the codes already made (so a new code never repeats an old one);
- `data/client_cards/`: the role cards of the GENERATE tasks.

The test transcripts, ratings, logs and progress stay on your computer for testing; none of them goes to the server. From PowerShell:

```powershell
ssh root@<IP> "mkdir -p /home/cbt/cbt-data/data /home/cbt/cbt-data/logs"
scp C:\Users\dinar\Projects\cbt-data\data\users.json root@<IP>:/home/cbt/cbt-data/data/
scp C:\Users\dinar\Projects\cbt-data\logs\id_keybook.json root@<IP>:/home/cbt/cbt-data/logs/
scp -r C:\Users\dinar\Projects\cbt-data\data\client_cards root@<IP>:/home/cbt/cbt-data/data/
ssh root@<IP> "chown -R cbt:cbt /home/cbt/cbt-data && chmod 700 /home/cbt/cbt-data"
```

Then write the pilot's real `participants.csv` (`participant_code,internal_id,date`; the session comes from the internal ID, `date` may stay empty) and the team's `data/assignments.csv` on the server, in `/home/cbt/cbt-data`.

## 6. Start, and check

```bash
sudo systemctl start cbt-site
sudo systemctl status cbt-site          # "active (running)"
sudo journalctl -u cbt-site -n 50       # its log
```

Open `https://<domain>` in the browser: the padlock and the front page. Then log in with a team code and go through one session.

Check from your computer that the robot's door is closed from outside: `curl https://<domain>/api/robot/events` must answer 404.

## Every day after

| What | How |
|---|---|
| A new version of the code | `sudo -u cbt git -C /home/cbt/cbt-persona-robot pull && sudo systemctl restart cbt-site` (a restart keeps the live sessions, but not a reply that is being written: not during a session) |
| New packages (`server/requirements.txt` changed) | `sudo -u cbt /home/cbt/venvs/cbt/bin/pip install -r /home/cbt/cbt-persona-robot/server/requirements.txt`, then restart |
| The site's log | `sudo journalctl -u cbt-site -f` |
| Visits (Caddy) | `/var/log/caddy/access.log` (IP addresses: personal data, kept 5 files of 10 MB) |
| A backup of the data | the Natro backup slot (panel), and a copy: `scp -r root@<IP>:/home/cbt/cbt-data ./cbt-data-backup-<date>` to an encrypted disk |
| A team account | `cd /home/cbt/cbt-persona-robot && sudo -u cbt env CBT_DATA_DIR=/home/cbt/cbt-data /home/cbt/venvs/cbt/bin/python -m server.users add <short-name> "Shown Name" ROLE` |

## ROS 2: the face of every reply (pilot, decided 10 Dec 2026)

The site sends each reply's emotion to ROS 2; `avatar_node` sets the face, `bridge_node` sends it back
(`POST /api/robot/face`), the page shows it. Everything else of the session stays on the site. If ROS is
down or slow, the site sets the same face itself after 2 s (`CBT_ROBOT_FACE_GRACE_SECONDS`), and writes
`robot face: no answer ...` in its log. ROS gets no participant code, internal ID, condition or message.

1. **Check first what apt would change** (after adding the ROS apt source of step 2, before its last line; the site's Python lives in its own venv and is not touched):

   ```bash
   apt-get install -s ros-jazzy-ros-base python3-colcon-common-extensions | grep -E "^(Inst [^ ]+ \[|Remv)" || echo "nothing installed changes"
   ```

2. **ROS 2 Jazzy, base only** (no desktop), from the official ROS apt source:

   ```bash
   sudo apt install -y software-properties-common curl && sudo add-apt-repository -y universe
   V=$(curl -s https://api.github.com/repos/ros-infrastructure/ros-apt-source/releases/latest | grep -F tag_name | awk -F\" '{print $4}')
   curl -L -o /tmp/ros2-apt-source.deb "https://github.com/ros-infrastructure/ros-apt-source/releases/download/${V}/ros2-apt-source_${V}.noble_all.deb"
   sudo dpkg -i /tmp/ros2-apt-source.deb
   sudo apt update && sudo apt install -y ros-jazzy-ros-base python3-colcon-common-extensions
   ```

3. **Its own user, outside /home, and the build** (again after every change in `ros_ws/`):

   ```bash
   sudo useradd --system --home-dir /opt/cbt-ros --shell /usr/sbin/nologin cbtros
   sudo mkdir -p /opt/cbt-ros/home
   cd /home/cbt/cbt-persona-robot/ros_ws && sudo bash -c 'source /opt/ros/jazzy/setup.bash && colcon --log-base /opt/cbt-ros/log build --packages-select cbt_robot_bridge --build-base /opt/cbt-ros/build --install-base /opt/cbt-ros/install'
   sudo chown -R cbtros:cbtros /opt/cbt-ros
   ```

4. **The service**, then a check that the nodes run:

   ```bash
   sudo cp /home/cbt/cbt-persona-robot/deploy/cbt-ros.service /etc/systemd/system/
   sudo systemctl daemon-reload && sudo systemctl enable --now cbt-ros
   sudo journalctl -u cbt-ros -n 20      # "avatar_node ready (... set_faces=True)", "Connected to CBT server"
   ```

5. **The site in robot mode**: add `Environment=CBT_FACE=robot` to `/etc/systemd/system/cbt-site.service`,
   `sudo systemctl daemon-reload`, and restart the site **when no session is running**.

To go back: remove `CBT_FACE=robot`, restart the site (when no session runs), `sudo systemctl disable --now cbt-ros`.

## Not here yet

- The voice: add the ElevenLabs key and the voice IDs to `.env`, restart, then voice the welcome once: `sudo -u cbt env CBT_DATA_DIR=/home/cbt/cbt-data /home/cbt/venvs/cbt/bin/python -m server.voice welcome`.
