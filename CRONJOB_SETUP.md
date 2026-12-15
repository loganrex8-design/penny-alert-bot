# Make the GitHub schedule reliable with cron-job.org (free, about 10 minutes)

GitHub often runs scheduled workflows hours late. cron-job.org (free) can ask GitHub to run a workflow
every few minutes, and GitHub starts those requests right away. Everything is done in your browser.

## Step 1. Create a limited GitHub token (3 min)
This token can **only** start workflows in this one repository. It can't read your other repos or change code.

1. Open **[github.com/settings/personal-access-tokens/new](https://github.com/settings/personal-access-tokens/new)**.
2. **Token name:** `cron-job pinger`.
3. **Expiration:** pick the longest option offered (you'll need to make a new token when it expires).
4. **Repository access:** choose **Only select repositories**, then pick **penny-alert-bot**.
5. **Permissions** → **Repository permissions** → find **Actions** → set it to **Read and write**. Leave everything else alone.
6. Click **Generate token**, then **copy the token** (starts with `github_pat_`). It's shown only once. Keep it in a private note until step 2 is done, then delete the note.

## Step 2. Create the cron-job.org jobs (7 min)
1. Sign up free at **[console.cron-job.org/signup](https://console.cron-job.org/signup)** and confirm your email.
2. Click your account name (top right) → **Settings** → set **Timezone** to `America/Winnipeg` → Save.
3. Click **Create cronjob** and fill in:
   - **Title:** `Price scan`
   - **URL:** `https://api.github.com/repos/loganrex8-design/penny-alert-bot/actions/workflows/scan.yml/dispatches`
   - **Execution schedule:** choose **Custom**. Minutes: every 5 (`0,5,10,...,55`). Hours: `8` to `15`. Days of week: Monday to Friday. (The market is open 8:30 AM to 3:00 PM Winnipeg time; runs outside that just stop right away.)
   - Open the **Advanced** tab:
     - **Request method:** `POST`
     - **Headers:** add these three (Key → Value):
       - `Authorization` → `Bearer ` followed by your token (one space after Bearer)
       - `Accept` → `application/vnd.github+json`
       - `Content-Type` → `application/json`
     - **Request body:** `{"ref":"main"}`
   - Click **Create**.
4. Click **Create cronjob** again for the news/filings/contracts checks:
   - **Title:** `Scheduled checks`
   - **URL:** `https://api.github.com/repos/loganrex8-design/penny-alert-bot/actions/workflows/checks.yml/dispatches`
   - **Execution schedule:** every 15 minutes, every day, all hours.
   - **Advanced:** same method and three headers as above.
   - **Request body:** `{"ref":"main"}` (the same as the price scan job)
   - Click **Create**.

## Step 3. Check it works
- In cron-job.org, open a job and click **Test run** (or wait for the next run). A good result is **"204 No Content"**.
- In GitHub's **Actions** tab you'll see new runs marked **workflow_dispatch**.
- Common errors: **401** = the token was pasted wrong (check there's exactly one space after `Bearer`); **403** = the token doesn't have Actions "Read and write"; **404** = the URL or repository choice is wrong; **422** = the request body is mistyped.

GitHub's own schedule stays on as a backup. Running a little extra is harmless: the bot remembers what it already alerted on.
