# Running Review Insights on a Windows 11 laptop

This puts the app on your laptop and lets a few restaurants use it over the internet. Follow the steps in order.

**Before you start**

- **Set a spending limit for Claude.** In the [Anthropic Console](https://console.anthropic.com), set a monthly spend limit. Every report and reply draft costs money.
- **Backups are private.** They contain your restaurant owners' email addresses and their customers' reviews. Keep them somewhere only you can open.
- **The laptop must stay on and signed in.** Docker Desktop only runs while someone is signed in to Windows. In **Settings > System > Power**, set the laptop to never sleep while plugged in, and keep it plugged in. You can lock the screen.

All commands below are typed into **PowerShell** (press Start, type `PowerShell`, press Enter).

## 1. Install Docker Desktop

1. Run this, then restart the laptop:

   ```powershell
   winget install -e --id Docker.DockerDesktop
   ```

2. Open **Docker Desktop** from the Start menu and accept the terms. If it asks to install or update WSL, let it.
3. In Docker Desktop, open **Settings > General** and turn on **Start Docker Desktop when you sign in to your computer**.

## 2. Get the code

1. Install Git, then close PowerShell and open it again:

   ```powershell
   winget install -e --id Git.Git
   ```

2. Download the app (sign in to GitHub if asked):

   ```powershell
   cd $HOME
   git clone https://github.com/ElgineTham/automatic-google-reviewer.git
   cd automatic-google-reviewer
   ```

Every time you open PowerShell again, first run:

```powershell
cd $HOME\automatic-google-reviewer
```

## 3. Fill in your settings

```powershell
copy .env.example .env
notepad .env
```

Type your Claude API key right after `ANTHROPIC_API_KEY=`, with no spaces or quotes. Leave the other lines as they are for now. Save and close.

Never send the `.env` file to anyone.

## 4. Start the app

```powershell
docker compose up -d --build
```

The first time takes several minutes. Then check it:

```powershell
docker compose ps
```

You should see `frontend`, `backend` and `backup`, all `Up`. Open <http://127.0.0.1:8000> in **Edge** or **Chrome**.

## 5. Create your admin account

```powershell
docker compose exec backend python -m review_insights.web.admin create-admin --email you@example.com --db /data/app.db
```

Use your own email. Type a password (at least 8 characters) twice. Nothing shows while you type.

## 6. Bring over the database from your Mac

Skip this if you have nothing to bring over. **This replaces everything in the app on the laptop**, including the account from step 5.

1. On the Mac, stop the web app (press Ctrl+C in its Terminal window).
2. Copy the file `data/app/app.db` from the project folder on the Mac to the laptop, for example with a USB stick.
3. On the laptop, put it in the `backups` folder inside `automatic-google-reviewer`, and name it `from-mac.db`.

   Windows hides file endings, so the file can look right but really be called `from-mac.db.db`. Before renaming it, open File Explorer and turn on **View > Show > File name extensions**. Then check that the full name is exactly `from-mac.db`.
4. Run:

   ```powershell
   docker compose stop backend backup
   docker compose run --rm --no-deps backup python -m review_insights.web.backup restore /backups/from-mac.db --db /data/app.db
   docker compose up -d
   ```

5. Log in with your Mac account. If the Mac had no admin account, do step 5 again.
6. Delete `from-mac.db`.

## 7. Give it a web address

### Trial address (free, no domain needed)

```powershell
docker compose --profile trial up -d
docker compose logs tunnel-trial
```

Look for a line with an address ending in `trycloudflare.com`. Send that address to your restaurants. If you don't see it yet, wait a few seconds and run the second command again.

The address **changes** whenever the tunnel restarts, including after the laptop restarts. To turn it off:

```powershell
docker compose --profile trial rm -sf tunnel-trial
```

### Permanent address (needs a domain)

1. Create a free account at [cloudflare.com](https://www.cloudflare.com) and add or buy a domain there.
2. In the Cloudflare dashboard, open **Zero Trust**, find **Tunnels**, and create a tunnel of type **Cloudflared**.
3. Copy the tunnel token (the long code at the end of the install command that Cloudflare shows).
4. Add a public hostname for the tunnel: choose your domain, service type **HTTP**, URL `frontend:8080`.
5. Run `notepad .env`, paste the token after `TUNNEL_TOKEN=`, and save.
6. Run:

   ```powershell
   docker compose --profile online up -d
   ```

This address stays the same, and it starts again by itself after a restart.

## 8. Choose where backups go

A backup is made every day, and the newest 14 are kept. By default they are in the `backups` folder on the laptop, so they would be lost with the laptop. Put them in a cloud folder such as OneDrive:

1. Run `notepad .env` and change the backup line, using your own Windows user name:

   ```text
   BACKUP_DIR=C:\Users\YourName\OneDrive\ReviewBackups
   ```

2. Save, then run:

   ```powershell
   docker compose up -d
   ```

3. Check that a file named like `app-20260101-120000.db` appears in that folder. The date in the name is in UTC time.

## 9. Test a restore

Do this once now, so you know it works before you need it.

1. Make a backup:

   ```powershell
   docker compose exec backup python -m review_insights.web.backup once --db /data/app.db --to /backups
   ```

2. It prints a file name such as `/backups/app-20260101-120000.db`. Restore that file, using the name it printed:

   ```powershell
   docker compose stop backend backup
   docker compose run --rm --no-deps backup python -m review_insights.web.backup restore /backups/app-20260101-120000.db --db /data/app.db
   docker compose up -d
   ```

3. Log in and check that your accounts and reports are there.

To go back to an older day later, do the same with an older file from your backup folder. The database that was replaced is kept next to the new one.

To recover onto a different laptop, see [Moving to a new laptop](#moving-to-a-new-laptop).

## 10. Update the app

Get the new code first:

```powershell
git pull
```

Then run the one you need.

Only the pages (frontend):

```powershell
docker compose up -d --build --no-deps frontend
```

Only the server (backend). Anyone generating a report at that moment has to start it again:

```powershell
docker compose up -d --build --no-deps backend backup
```

Not sure which changed? This updates whatever needs it:

```powershell
docker compose up -d --build
```

## 11. Every week: Windows updates

1. Open **Settings > Windows Update** and install updates at a quiet time.
2. After the restart, **sign in**. Wait two minutes.
3. Run `docker compose ps` and open your web address.
4. If you use the trial address, it has changed: run `docker compose logs tunnel-trial` and send out the new one.

## Moving to a new laptop

Use this if the old laptop is lost or broken, or you are replacing it. You need your backup folder. **Restore before you create any account** on the new laptop: skip step 5.

1. If the old laptop still works, stop the app on it first, with the command under **To stop the app** at the end of this guide.
2. Do steps 1, 2 and 3 above. The `.env` file is not in the backups, so type your settings again, including `TUNNEL_TOKEN` if you have a permanent address. If the old laptop was stolen, delete the old API key in the Anthropic Console and make a new one, and replace the tunnel token in Cloudflare too.
3. Sign in to OneDrive (or your cloud service) and wait for the backup folder to appear. Right-click it and choose **Always keep on this device**.
4. Run `notepad .env` and set `BACKUP_DIR` to that folder, as in step 8.
5. In the folder, find the newest file. The names contain the date and time in UTC, such as `app-20260101-120000.db`.
6. Restore it, using its real name in place of the one here:

   ```powershell
   docker compose build
   docker compose stop backend backup
   docker compose run --rm --no-deps backup python -m review_insights.web.backup restore /backups/app-20260101-120000.db --db /data/app.db
   ```

7. Only when it says `Restored`, start the app:

   ```powershell
   docker compose up -d
   ```

8. Open <http://127.0.0.1:8000>, log in with your old account and check that your accounts and reports are there.
9. Give it a web address again (step 7).

## If it is offline

Try these in order:

1. Is the laptop on, plugged in, signed in and connected to the internet?
2. Is Docker Desktop running? Open it from the Start menu and wait until it says it is running.
3. Start the app again. Run only the **one** command that matches your setup.

   With no web address:

   ```powershell
   docker compose up -d
   ```

   With a permanent address:

   ```powershell
   docker compose --profile online up -d
   ```

   With a trial address:

   ```powershell
   docker compose --profile trial up -d
   ```

4. See what is wrong:

   ```powershell
   docker compose ps
   docker compose logs --tail 50 backend
   docker compose logs --tail 50 frontend
   docker compose logs --tail 50 backup
   ```

A message saying "The app is restarting" means the backend is not answering. Wait a minute, then check its log.

**To stop the app:** `docker compose --profile online --profile trial down`. Your data is kept. **Never add `-v`** to this command: that deletes the database.
