# SOCMINT Coordinated Activity & Misinformation Detector

A free tool that watches a topic on **YouTube, X and Telegram** and shows you:

- what people are posting about it,
- which stories (narratives) are spreading,
- which accounts seem to work together,
- where each story started and how it moved between platforms,
- which claims go against official sources, fact-checks or news.

You can type in a keyword, hashtag, person, brand or event. It works with posts in any language and shows them in English.

> **Note:** The results are leads for a human to check. They are not proof. Always open the sources before you decide anything.

---

## What you get

| # | Output | What it contains |
|---|---|---|
| 1 | **Posts** | Every post in your date range, with its text, photos, videos, date, likes/shares/views and a link |
| 2 | **Narratives** | Posts grouped by what they say, with a chart of volume over time and per platform |
| 3 | **Coordinated accounts** | Groups of accounts that seem to act together, and the reason for each group |
| 4 | **Origin & spread** | The first accounts and posts behind each narrative, and how it spread (for example Telegram → X → YouTube) |
| 5 | **Misinformation** | Each main claim, compared with official accounts, fact-checks and news, with links to the sources |
| 6 | **Export** | JSON or CSV (with filters by category, platform and narrative) and a standalone HTML report |

Everything runs on **free tools and free APIs**.

---

## Quick start

### 1. Install (one time)

You need **Python 3.10 or newer**. On Windows, tick **"Add Python to PATH"** during install.

- **Windows:** double-click `setup_windows.bat`
- **macOS / Linux:** run `./setup_mac_linux.sh`

The setup script:
- creates a private Python environment (`.venv`),
- installs the libraries,
- downloads the browser that X collection uses,
- makes your own `config.env` from `config.env.example`.

On a slow PC, use `pip install -r requirements-lite.txt` instead. The tool still works, but it groups posts by their words instead of by their meaning.

### 2. Add your keys

Open `config.env` in a text editor. Fill in only what you have and leave the rest empty.

| Setting | Used for | Where to get it |
|---|---|---|
| `YOUTUBE_API_KEY` | YouTube | Google Cloud Console → turn on *YouTube Data API v3* → Credentials → API key |
| `X_COOKIES` | X | Log in to x.com with a **burner** account → press F12 → Application → Cookies → copy the values of `auth_token` and `ct0` → write them as `auth_token=...; ct0=...` |
| `X_USER_AGENT` | X | In the same browser, open whatismybrowser.com and copy your User-Agent |
| `X_COOKIES_2`, `X_COOKIES_3` | X (optional) | More burner accounts. The tool switches between them. |
| `X_USERNAME`, `X_PASSWORD`, `X_EMAIL` | X (optional) | Backup login. Cookies are tried first. |
| `GEMINI_API_KEY` | AI summaries (recommended) | Free key from https://aistudio.google.com/app/apikey |
| `GEMINI_API_KEY_2`, `_3` | optional | Backup keys. Used when the first key runs out of quota or is refused. |
| `FACT_CHECK_API_KEY` | optional | Turn on *Fact Check Tools API* in Google Cloud (you can use the same key as YouTube) |
| `PROXY` | optional | Only a proxy you trust. Never a free proxy. |

**Telegram needs no key.** The tool reads public channels only.

### 3. Run

- **Windows:** double-click `run_windows.bat`
- **macOS / Linux:** run `./run_mac_linux.sh`

Your browser opens at `http://localhost:8501`. Then:

1. Click **Check credentials** to test your keys.
2. Type a topic and choose a date range and the platforms.
3. Click **Run analysis**.

**Clear cache** (in the menu) removes saved results, so the next run fetches everything fresh.

### Open it from the terminal (instead of the run script)

Open a terminal in the `socmint-coord` folder (in VS Code: **Terminal → New Terminal**) and type:

**Windows**
```
.venv\Scripts\activate
streamlit run app.py
```

**macOS / Linux**
```
source .venv/bin/activate
streamlit run app.py
```

After the first line you will see `(.venv)` at the start of the line. That means the environment is active.
Your browser opens at `http://localhost:8501`. To stop the tool, press **Ctrl+C** in the terminal.

If the `.venv` folder is in a different place (for example, the folder above), change the path in the first line, e.g. `..\.venv\Scripts\activate`.

---

## The dashboard

| Tab | What it shows |
|---|---|
| **Overview** | A short summary, the main numbers and all narratives |
| **Posts** | All posts, in English first, with the original language on a toggle |
| **Narratives** | Each narrative with its charts and example posts |
| **Coordinated accounts** | Each group, why it was flagged, its accounts and posts, and a clickable network graph |
| **Origin & spread** | The first posts and the path across platforms, with time gaps |
| **Misinformation** | Each claim, its result, the reason and the sources |
| **Export** | Download the results as CSV, JSON or HTML |

---

## How it works

### Coordinated accounts
A group is shown only when its accounts share **at least two signals**. The signals are:
- the same or nearly the same text,
- posts made within a short time of each other,
- accounts created around the same time,
- the same profile photo,
- accounts that keep boosting each other.

### Misinformation check
A claim is judged only by **evidence**. The writing style and the language are never used.

1. The main claim of each narrative is taken out.
2. Evidence is collected from:
   - official accounts listed in `trusted_sources.txt`,
   - fact-checks (Google Fact Check API and fact-checker RSS feeds),
   - news (Google News and GDELT).
3. A free multilingual model finds fact-checks about the same claim, even in another language.
4. A second free model (NLI) checks whether each source **supports** or **contradicts** the claim.
5. Numbers in posts (money, deaths, arrests) are compared with official and news numbers.
6. Gemini can give a second opinion (optional).
7. Images are checked with fact-check image search, reuse across accounts and an image-text model.

To avoid false alarms:
- A claim is marked as contradicted only when an official account or a fact-check says so, or when two news sources agree.
- Posts from official and verified accounts are never flagged.
- AI images or illustrations used in genuine news are not flagged as fake.

The free ML models (about 1.2 GB) download the first time and then run offline on your CPU. On a slow PC, set `USE_ML_MODELS=0` in `config.env`.

---

## Settings you may want to change

All of these are in `config.env`:

| Setting | What it does |
|---|---|
| `DISPLAY_TIMEZONE` | Time zone for all times, e.g. `Europe/London`. Empty = your computer's time zone. |
| `NEWS_REGION` | Google News edition used as evidence, e.g. `US:en`, `GB:en`, `IN:en` |
| `TRUST_VERIFIED` | `official` (default) = government and organisation badges are trusted. `all` = paid blue ticks too. `none` = no one. |
| `USE_ML_MODELS` | `1` = use the free ML models, `0` = switch them off |

To get better results for your country or topic, add official accounts, news sites and fact-checkers to `trusted_sources.txt`, for example `x:state_police_handle` or `telegram:channel_name`.

---

## Project layout

```
app.py               Dashboard (Streamlit)
cli.py               Command-line version
pipeline.py          Runs collection and analysis in order
collectors/          YouTube, X and Telegram collectors
analysis/            Narratives, coordination, origins, misinformation check
core/                Settings, cache, credential check
report/              HTML report and network graph
tests/               Tests (run: python -m pytest)
trusted_sources.txt  Official accounts, sites and fact-check feeds
config.env.example   Template for your own config.env
```

---

## Known limits

- **X search is not complete.** X hides some posts from search, especially from new or low-trust accounts, and free access has rate limits.
- **New incidents** are hard to check, because news and fact-checks appear later. Adding official accounts to `trusted_sources.txt` helps most.
- The free ML models can make mistakes. Always read the sources.
- Platforms change their websites often, so a collector may need an update now and then.

---

## Responsible use

- Collect **public** content only, and use **burner** accounts for X.
- **Never upload `config.env` or the `data/` folder.** `data/x_accounts.db` holds your X cookies. Both are already in `.gitignore`.
- Automated collection may be against a platform's terms of service. You are responsible for how you use this tool.
- The tool never bypasses CAPTCHAs.
