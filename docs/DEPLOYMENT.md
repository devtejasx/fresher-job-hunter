# Putting it online

* **[Part 1: the website](#part-1-the-website)**: free, about 10 minutes, no passwords or keys.
* **[Part 2: your own email alerts](#part-2-your-own-email-alerts)**: optional.

All commands are for Windows PowerShell, run from the project folder:

```powershell
cd C:\PROJECT\asd\fresher-job-hunter
.\.venv\Scripts\Activate.ps1
```

---

# Part 1: the website

```
GitHub  -- every morning at 6:00 IST: reads the job boards, saves the new list -->  Vercel
(keeps the code)                                                          (shows the website)
```

### 1. Check it on your computer

```powershell
python -m pytest
python main.py web
```

Open <http://127.0.0.1:8000>. Stop it with Ctrl+C.

### 2. Put the code on GitHub

```powershell
git add .
git status
```

Look at the list: `.env`, `data\jobs.db` and `logs\app.log` must **not** be in it (a test checks
this too). `web/data/openings.json` **must** be in it. Then:

```powershell
git commit -m "Fresher Job Hunter"
gh repo create fresher-job-hunter --public --source . --push
```

Private works as well: use `--private` instead.

### 3. Put the site on Vercel

```powershell
vercel link
vercel git connect
vercel --prod
```

`link` creates the project (accept the suggested answers), `git connect` makes Vercel update the
site whenever GitHub changes, and `--prod` publishes it and prints its address.

**Without the command line:** open <https://vercel.com/new>, choose the repository, press *Deploy*.
Vercel may first ask for a code that it sends to your email. All settings are already in the
project (`pyproject.toml`, `vercel.json`), so there is nothing to fill in.

### 4. Check the daily refresh

```powershell
gh workflow run "Refresh openings"
gh run watch
```

After a few minutes the repository has a new commit "Refresh openings (automatic)" and the start
page says "checked today" above the newest openings. From now on this happens every morning by itself.

### Good to know

* **Cost:** nothing. GitHub Actions and Vercel's Hobby plan are free at this size, and the refresh
  uses no Firecrawl credits. Vercel's Hobby plan is for personal, non-commercial sites.
* **Your own domain:** Vercel -> the project -> Settings -> Domains.
* **Is it alive?** `https://<your-site>/healthz` shows the number of openings and the last refresh.
* **Changing the site later:** run `git pull` first, because GitHub adds a commit every day. If you
  also refreshed on your computer, drop that copy first: `git checkout web/data/openings.json`.
* A refresh that can read fewer than half of the boards keeps yesterday's list and shows as failed
  on the Actions tab.

---

# Part 2: your own email alerts

These use Firecrawl credits and your Gmail account, and run separately from the website.

### Set up Gmail (one time, about 5 minutes)

Gmail does **not** accept your normal password from programs. You need an *App Password*:

1. Open <https://myaccount.google.com/security> and turn on **2-Step Verification**.
2. Open <https://myaccount.google.com/apppasswords>, type a name such as
   `fresher-job-hunter`, and click **Create**.
3. Google shows 16 letters, like `abcd efgh ijkl mnop`. Copy them.
4. Open `.env` in a text editor and fill in:

   ```
   GMAIL_ADDRESS=your.name@gmail.com
   GMAIL_APP_PASSWORD=abcd efgh ijkl mnop
   ALERT_TO=                      # empty = send to yourself
   ```

5. Test it:

   ```powershell
   python -m scripts.phase5_send_alerts --test-email
   ```

   You should get an email titled `[Fresher Jobs] Test email - settings work`.
   Check the Spam folder the first time and mark it "Not spam".

To preview any email **without sending**, add `--dry-run`. The email is saved to
`data/outbox/` and you can open the `.html` file in your browser.

Never paste the App Password into chat, code or GitHub. If it leaks, delete it on the
App Passwords page and create a new one.

### Choose how they run

Pick **one**. Running two at once doubles credit use and can send the same alert twice, because
each keeps its own database.

| Option | Runs when the laptop is off? | Best for |
|---|---|---|
| A. `python main.py schedule` | No, and the window must stay open | trying it out |
| B. Windows Task Scheduler | No, but it runs when the PC is next on | everyday use |
| C. GitHub Actions | **Yes** | "set and forget" |

### Option A: the built-in scheduler

```powershell
python main.py schedule
```

It searches right away, then every `RUN_EVERY_HOURS` hours, and sends the digest every day at
`DIGEST_TIME` (IST). Stop it with **Ctrl+C**. If the laptop sleeps through a run, one
catch-up run happens on wake (never several).

### Option B: Windows Task Scheduler (recommended)

Runs `python main.py daily` every day at 8 PM: it refreshes the openings on this computer, searches, and
sends your alerts and digest. If the PC was
off or asleep at 8 PM, it runs as soon as the PC is back on.

```powershell
$project  = "C:\PROJECT\asd\fresher-job-hunter"
$action   = New-ScheduledTaskAction -Execute "$project\.venv\Scripts\python.exe" -Argument "main.py daily" -WorkingDirectory $project
$trigger  = New-ScheduledTaskTrigger -Daily -At 8pm
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -RunOnlyIfNetworkAvailable
Register-ScheduledTask -TaskName "FresherJobHunter" -Action $action -Trigger $trigger -Settings $settings
```

Run it once now to test, then check the result:

```powershell
Start-ScheduledTask -TaskName "FresherJobHunter"
Get-ScheduledTaskInfo -TaskName "FresherJobHunter"    # LastTaskResult 0 = success
Get-Content logs\app.log -Tail 20
```

To remove it later:

```powershell
Unregister-ScheduledTask -TaskName "FresherJobHunter" -Confirm:$false
```

### Option C: GitHub Actions

The workflow `daily-job-alerts.yml` is **off** until you switch it on. In your repository on
GitHub (from part 1), add the secrets. Each command asks for the value, so it never appears on
screen or in your command history:

```powershell
gh secret set FIRECRAWL_API_KEY
gh secret set GMAIL_ADDRESS
gh secret set GMAIL_APP_PASSWORD
```

Then switch it on:

```powershell
gh variable set EMAIL_ALERTS --body on
gh workflow run "Daily job alerts"
```

It runs every day at 20:00 IST. To pause it: `gh variable set EMAIL_ALERTS --body off`.

### Credits (Firecrawl free plan: 1,000)

| What | Credits |
|---|---|
| One listing page (per company per run) | ~5 |
| One NEW job page | ~5 |
| A job already in the database | 0 |
| Alerts, digest, `--refilter`, `status` | 0 |

With 6 companies, one run costs about **35 credits**, so **one run a day uses about 1,000
credits a month**. That is why the default is `RUN_EVERY_HOURS=24`. Every run stops at
`MAX_CREDITS_PER_RUN` (default 150), whatever happens. Check your balance at
<https://www.firecrawl.dev/app>.

---

# Looking after it

| Task | How |
|---|---|
| Add a company to the website | add a line to `config/boards.toml`, then `python main.py openings` |
| Add a skill | add a line to `config/skills.toml`, then `python main.py openings` |
| Add a company to your alerts | add a `[[companies]]` block to `config/companies.toml` |
| See what is stored and any problems | `python main.py status` |
| Read what happened | `logs\app.log` |

# When something goes wrong

| What you see | What to do |
|---|---|
| The site shows 0 openings | `web/data/openings.json` is missing: run `python main.py openings`, commit and push it |
| "Checked 3 days ago" | open the Actions tab on GitHub and look at the last "Refresh openings" run |
| `Not read today: <company>` | one board did not answer. Normal now and then; its openings stay for 5 days |
| The same company fails every day | it changed its board. Fix or delete its line in `config/boards.toml` |
| `Only N of 285 boards could be read` | no internet, or the boards are refusing requests. The old list is kept; try later |
| A job shows wrong experience | the rules misread it. The company's page always decides; the rules are in `openings/requirements.py` |
| Vercel does not publish the daily commit | the commit author must be you. The workflow does this; check you did not change that step |
| `FIRECRAWL_API_KEY is not set` | only for alerts: copy `.env.example` to `.env` and paste your key |
| `Email is not set up` / `Gmail rejected the login` | only for alerts: use the 16-letter App Password from "Set up Gmail" |
| `database is locked` | another program has `data\jobs.db` open: close it |
| `Cannot run scripts ... Activate.ps1` | run `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` once |

# Safety checklist

- [x] The website stores and logs nothing about visitors, sets no cookies and loads nothing from
      other companies.
- [x] Text from job boards and from visitors is escaped, and only the site's own files may run
      (Content-Security-Policy). Oversized requests are refused.
- [x] The website needs no secrets. Alert secrets live in `.env` (git-ignored) or GitHub Secrets.
- [x] robots.txt is respected, requests are spaced out, and companies that opt out are skipped.
- [x] Log files uploaded by GitHub contain no email addresses, so the repository can be public.
