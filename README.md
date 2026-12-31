# AI News Radar

A free website that gathers the latest AI headlines from about 30 publishers' RSS feeds and shows them in one searchable list. Every headline links to the original article. A free GitHub job refreshes it through the day. You don't need to run a server.

- **Live address (after setup):** https://siliconscoop.github.io/
- **Cost:** nothing. It uses free GitHub Pages and free GitHub Actions on a public repository. No payment method is needed anywhere.

The commands below are for a Mac. Type them in the **Terminal** app, inside the project folder.
To open Terminal in the project folder: open Terminal, type `cd ` (with a space), drag the `ai-news-site` folder onto the Terminal window, and press Return.

---

## The files you'll actually touch

| File | What it's for |
|---|---|
| `sources.yaml` | The list of news sources. Add, pause or remove sources here. |
| `config.yaml` | Site name, tagline, contact email, how long headlines are kept, topic tags. |

You don't need to edit anything else. (For the curious: `fetcher/` holds the Python scripts that read the feeds, `fetcher/templates/` the page layouts, `site/` the finished website, and `.github/workflows/update.yml` the hourly job.)

---

## 1. Preview the site on your computer

**One-time setup** (installs the three small Python libraries into a private folder called `.venv`):

```bash
python3 -m venv .venv && .venv/bin/pip install -r fetcher/requirements.txt
```

**Get fresh headlines** (takes about 10 seconds):

```bash
.venv/bin/python fetcher/fetch_feeds.py
```

The output should end with something like:

```
Done: 484 items on site (12 new), 33 sources OK, 0 broken.
```

**Preview the site:**

```bash
python3 -m http.server 8000 --directory site
```

You'll see `Serving HTTP on :: port 8000 ...`. Open **http://localhost:8000** in your browser. Press `Control + C` in Terminal to stop it.

---

## 2. Put the project on GitHub (inside your `siliconscoop` organization)

The repository **must** be named `siliconscoop.github.io` and be **Public**. That's what puts the site at `https://siliconscoop.github.io/` with no personal username in the address.

### 2a. Create the empty repository

1. Sign in to github.com.
2. Go to **https://github.com/organizations/siliconscoop/repositories/new**
3. Make sure **Owner** says **siliconscoop** (not your personal account).
4. **Repository name:** `siliconscoop.github.io`
5. Choose **Public**.
6. Leave "Add a README", ".gitignore" and "license" **unticked**. The repository must be empty.
7. Click **Create repository**.

### 2b. Upload the project

Your Mac needs permission to push to GitHub. The easiest way is the free GitHub command-line tool:

```bash
brew install gh
```

```bash
gh auth login
```

Answer the questions: **GitHub.com** → **HTTPS** → **Yes** (authenticate Git) → **Login with a web browser**. Copy the one-time code it shows, press Return, paste the code in the browser page and click **Authorize**.

Then upload the project (the project is already prepared as a git repository with a first commit):

```bash
git remote add origin https://github.com/siliconscoop/siliconscoop.github.io.git
```

```bash
git push -u origin main
```

> **Tip:** once `gh` is installed and logged in, you can just ask Claude Code to "push the site to GitHub" and it will run these steps for you.

---

## 3. Turn on GitHub Pages and run the first update

1. Open **https://github.com/siliconscoop/siliconscoop.github.io**
2. Click **Settings** (top bar) → **Pages** (left sidebar).
3. Under **Build and deployment → Source**, choose **GitHub Actions**. (There is nothing to save; it applies immediately.)
4. Click **Settings → Actions → General** (left sidebar). Scroll to **Workflow permissions**, choose **Read and write permissions**, click **Save**.
   *If this option is greyed out, change the same setting at the organization level first: https://github.com/organizations/siliconscoop/settings/actions*
5. Click the **Actions** tab (top bar). If you see a button that says "I understand my workflows, go ahead and enable them", click it.
6. In the left list click **Update news** → **Run workflow** (right side) → green **Run workflow** button.
7. Wait about 1 to 2 minutes until the run shows a green tick. Then open **https://siliconscoop.github.io/** 🎉

From now on it updates by itself. It is scheduled every hour (at 17 minutes past, UTC), but GitHub's free scheduler often skips runs, so expect an update every few hours. That's normal. For an immediate update, use **Run workflow** in the Actions tab.

---

## 4. Managing sources

### Add a source

Give it any page of the website. It finds the feed by itself, checks it works and has recent articles, and refuses duplicates:

```bash
.venv/bin/python fetcher/add_source.py https://www.example.com
```

It will ask you to pick a category (News, Research, Company Blog, India, Tools, Policy, Newsletter). Or give it directly:

```bash
.venv/bin/python fetcher/add_source.py https://www.example.com --category News --name "Example AI"
```

For a very busy feed, add `--max-per-run 15` so it can't flood the list.

If the site has no feed, you'll see **"No RSS or Atom feed was found for this site"**. That site can't be added (we only take headlines from feeds, never from web pages).

**Or just ask Claude Code:** *"add this site: https://www.example.com"*. It will run the command, and can commit and push the change for you.

After adding locally, publish the change:

```bash
git add sources.yaml && git commit -m "Add source" && git push
```

Pushing to `main` starts an update straight away.

### Pause or remove a source

Open `sources.yaml`, find the source, and change `enabled: true` to `enabled: false` to pause it. To remove it, delete its whole block (the `- name:` line and the lines under it); its headlines leave the site at the next update. A paused source keeps the headlines it already has. Commit and push as above.

### See which sources are broken

```bash
.venv/bin/python fetcher/check_sources.py
```

This prints a table showing each source's status (OK / SLOW / BROKEN), how many items it has and the date of its newest item. On the live site, `https://siliconscoop.github.io/data/status.json` shows the hourly job's view. A source that fails **7 runs in a row** shows up there under `"needs_attention"`. One broken source never stops the others from updating.

---

## 5. Change the site name, tagline, email or retention

Open `config.yaml` in any text editor (TextEdit works: right-click → Open With → TextEdit) and change:

- `site_name`: the name at the top of every page (currently "AI News Radar")
- `tagline`: the line under the name
- `contact_email`: **replace `contact@example.com`** with the address you want shown on the About page for takedown requests
- `retention_days`: how many days headlines are kept (default 30)
- `max_items`: the maximum number of headlines kept (default 2000)
- `topics`: the topic tags and the words that trigger them

Save, then commit and push:

```bash
git add config.yaml && git commit -m "Update settings" && git push
```

The site regenerates within a couple of minutes.

---

## 6. Privacy: keep your personal GitHub account out of sight

- **Site address and pages:** the site lives at `siliconscoop.github.io` and no page mentions your personal username.
- **Commits:** this project is set to commit as **"siliconscoop bot"** with the address `bot@siliconscoop.invalid` (an address that deliberately goes nowhere), so your real email never enters the history. The hourly job commits as `github-actions[bot]`. Check with `git config user.email` inside this folder.
- **Keep your email private:** GitHub → your avatar → **Settings → Emails** → tick **"Keep my email addresses private"** and **"Block command line pushes that expose my email"**.
- **Hide your organization membership:** go to **https://github.com/orgs/siliconscoop/people**, find yourself, and set visibility to **Private**.
- Note: GitHub's own activity views (for example the repository's "Activity" page) may still show which account pushed. The website itself never shows this.

---

## 7. Optional later: a custom domain (paid, not needed)

If you buy a domain (for example `ainewsradar.com`, around $10 to $15 a year from any registrar):

1. In the repository: **Settings → Pages → Custom domain**, type your domain, click **Save**.
2. At your domain registrar, add the DNS records GitHub shows you. For a root domain that's four `A` records pointing to `185.199.108.153`, `185.199.109.153`, `185.199.110.153`, `185.199.111.153`. For `www`, a `CNAME` record pointing to `siliconscoop.github.io`.
3. After it works, tick **Enforce HTTPS** on the same Pages screen.
4. Change `site_url` in `config.yaml` to your new address.

All links inside the site are relative, so nothing else needs changing.

---

## 8. Troubleshooting

**The workflow failed (red ✗ in the Actions tab).** Click the failed run, then the red step, to see the message.
- *"Permission denied" or "403" when saving data:* repeat step 3.4 (Read and write permissions).
- *Error in "Deploy to GitHub Pages":* make sure step 3.3 (Source: GitHub Actions) is done.
- *Error in "Run tests":* a code change broke something. Ask Claude Code to look at it.
- Click **Re-run jobs** to try again. A one-off network hiccup usually fixes itself on the next hourly run.

**The site shows "No headlines yet" or "Couldn't load the headlines".** The first workflow run may not have finished. Check the Actions tab for a green tick, then refresh with `Cmd + Shift + R`.

**"Last updated" says many hours ago.** Check the Actions tab. GitHub pauses scheduled jobs in repositories with no activity for 60 days. If you see a banner saying so, click **Enable workflow**. (The hourly data commits normally count as activity.)

**A source is broken.** Run `check_sources.py` (section 4). Sites sometimes move their feed. Try `add_source.py` with the site's homepage to find the new address, then update the `feed:` line in `sources.yaml` or set `enabled: false`.

**I want to run the automated tests.**

```bash
.venv/bin/pip install pytest && .venv/bin/python -m pytest tests
```

---

## How it works (short version)

Every hour GitHub Actions runs `fetcher/fetch_feeds.py`. It reads each enabled feed in parallel (15-second timeout, one retry, an honest User-Agent, and polite `ETag`/`Last-Modified` caching). It keeps only the headline, link, source, date and a plain-text excerpt of up to 200 characters, finds a picture for each story, removes tracking parameters and duplicates, merges with existing history, drops anything older than `retention_days`, and writes `site/data/items.json`, `site/data/status.json`, `site/feed.xml`, the HTML pages, `sitemap.xml` and `robots.txt`. If anything changed, the job commits it and publishes the `site/` folder to GitHub Pages. **Visitor count:** the badge on the front page uses [Abacus](https://abacus.jasoncameron.dev/), a free counter service with no account. Each browser is counted once, and only on the live site, not in a local preview. If the service is down, the badge hides itself. The number is for fun: it is public, and anyone determined could inflate it.

**Pictures:** the picture in the feed is used when there is one. Otherwise the fetcher reads the top of the article page once for its share picture (the one chat apps show for a link), if the site's `robots.txt` allows it. Only the picture's address is saved; visitors' browsers load it from the publisher. Stories with no picture, or only a site logo shared by several stories, show a coloured tile. To stop page checks for one source, add `preview_images: false` to it in `sources.yaml`.

The page itself is plain HTML, CSS and JavaScript reading one JSON file, with no server and no tracking.
