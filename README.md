<div align="center">

# איפה · Eifo

### Which service is showing the thing I want to watch?

That's the whole idea. You have a film or a series in mind, or you just want something
good tonight - Eifo tells you where in Israel you can actually watch it, and whether it's
worth your evening.

<sub>*Eifo* (איפה) is Hebrew for **"where?"** - the question and the entire feature list.
For the pedants: **EIFO Indexes Films Online**.</sub>

[![CI](https://github.com/barakbl/eifo/actions/workflows/ci.yml/badge.svg)](https://github.com/barakbl/eifo/actions/workflows/ci.yml)
[![tests](https://img.shields.io/badge/tests-3862%20passing-brightgreen)](https://github.com/barakbl/eifo/actions/workflows/ci.yml)
[![licence: MIT](https://img.shields.io/badge/licence-MIT-blue.svg)](LICENSE)
[![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-blue.svg)](https://www.python.org/)

</div>

---

> [!IMPORTANT]
> **This was built for personal use.** It is a hobby project that scratches one person's
> itch, published in case it scratches yours. It is not a product, it carries no warranty,
> and nobody is on call for it.
>
> **This project is not affiliated with, endorsed by, or connected to any of the services
> it lists or any of the data providers it reads.** Every name and trademark belongs to its
> owner.
>
> **Anyone running it is responsible for their own compliance.** Your use of the data it
> retrieves is governed by the terms of the services it comes from - TMDB, JustWatch, IMDb,
> Rotten Tomatoes, Seret and each streaming service. Read them. See
> [Data, attribution and fair use](#data-attribution-and-fair-use).

---

## What it does

Israeli streaming is split across a dozen services, and no two of them agree on what they
carry. Eifo collects their catalogs into one place, enriches every title with the ratings
people actually trust, and puts a search box in front of it.

- **One catalog, not a dozen tabs.** FreeTV, the Israeli catalogs of Netflix, Disney+,
  Prime Video, Apple TV, HBO Max, MUBI and Crunchyroll, the free broadcaster VODs from
  Mako, Kan Box and Reshet 13, the Tel Aviv Cinematheque's rentals, and the Israeli Film
  Archive - whose 940-film collection is half free to watch. The other Israeli operators
  (yes+, HOT, Partner TV) publish nothing an honest client can
  read (Sting TV's public section pages are read as a partial catalog), and Cellcom TV shows only a "top now" chart (a partial catalog, plugin planned) - [Coverage](#coverage) says why.
- **Filter by what you already pay for.** Tick your services once; the catalog narrows to
  what you can watch tonight without buying anything new. "Everything" stays one tap away.
- **Picks for you, with the reason.** Rate what you loved and the **For you** tab offers
  titles like them - on your services, available now, nothing you have seen - each saying
  why: *because you rated Reservoir Dogs 10*. Best match first, to sort by score, year or
  what just arrived and narrow by service, genre, length and score. Every title page ends
  with **More like this**.
  Worked out on your own server from ratings, genres, directors and cast; no AI, and
  nothing leaves the machine.
- **Filter by the evening you have.** Two hours free is a filter, not a guess: pick a
  ceiling - an hour and a half, two hours, two and a half - and the catalog keeps to films
  that fit it. A series' runtime is one episode, a different claim, so series stay out of
  that answer.
- **Ratings worth trusting, side by side.** IMDb, Rotten Tomatoes (critics and audience),
  TMDB and the Israeli site Seret - one chip per site, under its own logo, with both of
  its figures where it reports two and a link back to the page they came from, plus a
  weighted aggregate that **shows its working** rather than asking you to take a number on
  faith. A score from a handful of voters counts half, and below a floor counts for
  nothing at all: it is still shown with its vote count, it just does not get to outvote
  twelve thousand people. Israeli titles get a separate Israeli score, because local
  critics and global audiences rarely rate the same film the same way.
- **Bilingual search that actually works.** Hebrew and English over one FTS5 index, with
  prefix matching as you type. "פאודה" and "Fauda" find the same series, and "סנדק" finds
  "הסנדק" - Hebrew glues its definite article to the front of the word, and nobody thinks
  of it as part of the name. What comes first is decided by how well the *name* matches,
  in rungs you can predict: the exact title, then the titles that begin with what you
  typed, then the ones where it is a word further along, and only then the ones that
  merely start with the same letters. Popularity orders each rung and never jumps
  between them, so typing a title in full puts it first however obscure it is. The
  suggestions come from the same set as the results, filters and all - a dropdown that
  offers titles the grid then says do not exist is worse than no dropdown.
- **Who made it, and what else they made.** Every title page carries a metadata panel:
  director, cinematographer and cast, alongside language, country and running time. Every
  name links to that person's page, which lists everything the catalog credits them with,
  grouped by whether they directed it, shot it or appeared in it. Israeli titles get their
  credits from the archives that hold them, since TMDB carries little Israeli cinema, and
  those are the credits that exist nowhere else.
- **Small things that save a click.** Runtime comes with a four-dot scale, so you can tell
  a 95-minute film from a three-hour one without reading the number. Countries carry their
  flag. The cast list shows the billed leads and keeps the rest one tap away.
- **It remembers what left.** A title that vanished from a service is badged, not deleted -
  and a service Eifo no longer tracks is badged differently, because "it's gone" and "we
  can't vouch for this any more" are different facts.
- **Personal lists.** Sign in with Google or X to keep watched and want-to-watch lists -
  a title can be on both, because something seen and worth seeing again is not a
  contradiction - rate in five stars and their halves, and write private notes. Notes are
  private always, including on a public profile, and formatted: headings, bold, italic,
  underline, strikethrough, links, emoji and a direction per paragraph, and each one
  downloads as an RTF file. The server rewrites every note from scratch before storing it,
  so only that formatting can ever reach the page.
- **Filed from the grid, not from a page each.** Both list buttons sit on the poster in the
  catalog, so a page of results can be worked through without opening any of it - and
  because the state is drawn on every card, what you have already seen reads across the
  whole grid at once.
- **Private by default.** New accounts are invisible. Going public is an explicit choice
  with copy that spells out exactly what becomes visible - and your email, sign-in identity,
  notes and chosen services never do.
- **Runs on a Raspberry Pi.** One SQLite file, one container, no cluster, no queue, no
  external observability stack.

Accounts are optional. Leave the OAuth credentials unset and Eifo serves the catalog to
everyone with no sign-in at all.

## A look at it

<div align="center">

<img src="docs/screenshots/app.jpg" width="90%" alt="The Eifo catalog - a grid of posters with search and service filters" />

<sub><b>Browse the whole catalog - search as you type, filter by service, Hebrew or English.</b></sub>

<br /><br />

<table>
  <tr>
    <td width="50%" valign="top">
      <img src="docs/screenshots/home.jpg" alt="The services filter open, each service with its colour dot, a checkbox and its title count" />
      <br /><sub><b>Filter by the services you actually pay for - each with its title count.</b></sub>
    </td>
    <td width="50%" valign="top">
      <img src="docs/screenshots/my-list.jpg" alt="A personal list showing rated titles" />
      <br /><sub><b>Keep watched and want-to-watch lists, with your own rating on each.</b></sub>
    </td>
  </tr>
</table>

<br />

<img src="docs/screenshots/length.jpg" width="70%" alt="The more-filters panel open, a Length row of three chips with up to an hour and a half chosen, and the catalog behind it down to 10,643 titles" />

<sub><b>Say how long you have. The length filter keeps to films that fit the evening - a series' runtime is one episode, so it stays out of the answer.</b></sub>

<br /><br />

<img src="docs/screenshots/suggest.jpg" width="45%" alt="The search box with 'godfather' typed, suggesting The Godfather first and its two sequels after it, each with its poster, year and score" />

<sub><b>Search as you type, across both languages - and the people who made them, who are otherwise reachable only through a title they worked on. What you meant comes first: an exact match, then its sequels, then everything else that merely contains the words.</b></sub>

<br /><br />

<img src="docs/screenshots/title.jpg" width="90%" alt="A title page: a weighted score, ratings from IMDb, TMDB and Rotten Tomatoes as one chip each, a star rating, watched and want-to-watch buttons, and where to watch it" />

<sub><b>Every title: its ratings side by side, a private note, and where to watch it in Israel.</b></sub>

<br /><br />

<img src="docs/screenshots/manage.jpg" width="90%" alt="The Manage tab: completeness percentages across the catalog, and a table of every source with its coverage, last sync and on-off switch" />

<sub><b>The operator's tab, for anyone running their own: how complete the catalog is, and one row per service - coverage, last sync, and the switch that turns it on.</b></sub>

<br /><br />

<img src="docs/screenshots/members.jpg" width="90%" alt="The Members panel: an invite box with a role, and one row per address - the one from the configuration file marked as such and with no buttons, the others with promote and remove" />

<sub><b>Who can sign in, on a private instance. An address named in the configuration file is always an administrator and cannot be changed from here - everyone else is invited, promoted and removed from this panel.</b></sub>

<br /><br />

<img src="docs/screenshots/members-only.jpg" width="70%" alt="A signed-out visitor to a members-only instance: the catalog replaced by 'This catalog is for members' and a sign-in button" />

<sub><b>With <code>EIFO_MEMBERS_ONLY</code> set, a signed-out visitor gets this instead of the catalog - and every endpoint and every poster behind it answers 401, not just the page.</b></sub>

<br /><br />

<img src="docs/screenshots/sidecar.png" width="30%" alt="The macOS menu-bar app: a coloured status dot and a menu with the running fetch, a Stop item, the nightly schedule, and web-server controls" />

<sub><b>The sidecar - a macOS menu-bar companion. A coloured LED for the catalog's health, what fetch is running now and a way to stop it, and one-click control of the nightly run and the local web server.</b></sub>

</div>

## Coverage

Which services Eifo can read, and how, grouped by what kind of service it is. **✅** has its
own catalog surface and per-title data; **◐** is tracked but with a caveat (coverage or
freshness; a service whose plugin declares itself `partial` - it reads only part of the
catalog - is also flagged **Partial catalog** in the services filter and the Manage tab);
**❌** has a real catalog but no surface an honest client can reach without a
paying subscriber's login - so Eifo leaves it alone rather than spoof a browser or ride
someone's subscription ([why](#data-attribution-and-fair-use)).

| Service | Supported | Plugin | Notes |
|---|---|---|---|
| **Israeli operators** | | | *Paid subscriptions, sold here* |
| **FreeTV** | ✅ Yes | `freetv` | Public RedGalaxy JSON API - no key needed to read the catalog. The largest single source. `platform=BROWSER` is an undocumented convention, so a portal change could break it. |
| **Cellcom TV** | ◐ Partial (planned) | `cellcom_tv` (not built yet) | Real VOD library, but only inside the subscriber app. The one public surface is the "top now in VOD" chart on [cellcom.co.il](https://cellcom.co.il/production/Private/cellcomtv/content/); a plugin would read only that chart, so it would be a **partial catalog** - a title missing from Eifo may still be on Cellcom. No plugin exists yet. |
| **HOT / NEXT** | ❌ No | - | Catalog API is reachable, but returns nothing without a paying subscriber's credential. |
| **yes+** | ❌ No | - | Host resets honest clients at the TLS handshake, and the catalog needs subscriber auth. |
| **Sting TV** | ◐ Partial | `sting_tv` | The public section pages on stingtv.co.il (movies, series, kids, docu, israeli) list a few hundred titles as server-rendered tiles: five requests. Tiles carry a Hebrew name and a poster only - no year, no per-title page (links go to the section) - and the kind comes from the section. A series tile's season ("- עונה 4") is dropped from the name so the show matches one title. Overlaps `yes`. |
| **Partner TV** | ❌ No | - | App host is closed to honest clients; the web player is login-gated. |
| **Global streamers** | | | *Israeli catalogs* |
| **Netflix** (IL) | ✅ Yes | `tmdb-providers` | Availability from JustWatch via the [TMDB API](#install) - **free key required**. The "watch" link goes to TMDB's per-title page, not the service's player; refreshed daily. |
| **Prime Video** (IL) | ✅ Yes | `tmdb-providers` | As Netflix - JustWatch via TMDB, free key. |
| **Apple TV** (IL) | ✅ Yes | `tmdb-providers` | As Netflix - JustWatch via TMDB, free key. The subscription only - Apple's storefront is a separate source, below. |
| **HBO Max** (IL) | ✅ Yes | `tmdb-providers` | As Netflix - JustWatch via TMDB, free key. |
| **MUBI** (IL) | ✅ Yes | `tmdb-providers` | As Netflix - JustWatch via TMDB, free key. Films only. |
| **Crunchyroll** (IL) | ✅ Yes | `tmdb-providers` | As Netflix - JustWatch via TMDB, free key. |
| **Disney+** (IL) | ✅ Yes | `disney_plus` | Reads Disney's public per-region sitemaps - no key. (Absent from JustWatch's IL data, so it needs its own plugin.) |
| **Rent, buy and archive** | | | *Paid per title, price shown; some titles free* |
| **Apple TV Store** (IL) | ◐ Partial | `tmdb-providers` | Rent and buy, and by a long way the largest catalog JustWatch reports for Israel: 17,799 films against the subscription's 110. Two things make it the most expensive source here. Whether a film is rented, sold or both is asked per title rather than assumed, because a discover listing cannot tell them apart. And TMDB stops paging any one query at 10,000 results, so the catalog is read one release year at a time - eighty listings instead of one, which reaches **17,770 of the 17,799** (the rest carry no release date, and no filter selects them). A full sync is about eighteen minutes and roughly 18,700 requests, so it is **off unless you switch it on**. Partial because no price is stored yet: nothing that reports these prices is reachable without breaking somebody's robots.txt. Films only. |
| **Cinematheque VOD** (Tel Aviv) | ✅ Yes | `cinematheque_vod` | Israeli and international arthouse film, paid for per title. One request reads the whole current offering; each title's price comes from the ticketing system and is shown beside the link, which goes to the film's page (synopsis and trailer) rather than straight to a checkout. Prices differ per film, and the occasional free one is badged free rather than as a rental at zero. |
| **Lev VOD** (לב בבית) | ✅ Yes | `lev_vod` | The Lev cinema chain's rental library: ~360 arthouse films at ₪19.90, watchable for 48 hours. The same ticketing platform as the Cinematheque, but this one answers in JSON - one request lists the whole chain, and the VOD rows are the ones at its virtual venue. Two requests per film after that: its own record (release year, countries, director and cast, all in Hebrew) and its price. Posters cost nothing, being addressed by film rather than by filename. Nearly every title names itself in English too, which is the difference between a matcher guessing and being told. |
| **Cellcom TV** | ◐ Partial | `cellcom_tv` | Reads the operator's public content API (the HTML page renders nothing without JavaScript): the showcase on its "world of content" page, about a dozen hand-picked titles with a Hebrew name and a picture. No year, English title or movie/series flag, so TMDB settles those. A showcase, not the library. |
| **yes** | ◐ Partial | `yes` | yes has no public API and the yes+ host resets honest clients, so this reads the two lobby pages on the marketing site (movies, series): about 300 titles from two requests, kind from the URL. It cannot say whether a title is on yes VOD, yes+ or STING. |
| **HOT** | ◐ Partial | `hot` | Declared and **off by default**: HOT publishes no catalog without a login (its web player needs a phone code, its VOD pages list no titles), so a sync reports that rather than inventing one. |
| **Israel Film Archive** (Jerusalem) | ✅ Yes | `israel_film_archive` | The national archive streaming its own digitised collection: 969 films from 1920 onwards, about half of them free to watch and badged free; the rest rent at ₪15, priced from their own pages. Two shelves, and both are read - the Israeli collection under `/movie/` and the international one it licenses under `/general_film/`, which is where Tarkovsky and Kurosawa live. Nothing on the site lists the collection, so this is the heaviest sync here - the sitemaps, then one page per film, about 16 minutes at one request a second. |
| **Broadcaster VODs** | | | *Free to watch* |
| **Mako VOD** (Keshet 12) | ◐ Partial | `mako` | **Scrapes** the site's embedded catalog data (no key) - may break if Mako changes its page. Series/programmes only, no films. |
| **Kan Box** (Kan 11) | ◐ Partial | `kan` | Public broadcaster. The site 403s non-browser clients, so a stock headless Chromium reads the three server-rendered lobby pages (kan-box, series, digital) - one page view each per sync, nothing else. The Docker image ships the browser; from a checkout, `playwright install chromium`. |
| **Reshet 13** | ◐ Partial | `reshet13` | The site 403s non-browser clients, so the same stock headless Chromium as `kan` reads the two public screens (all shows, news) and their embedded catalog data - one page view each per sync, nothing else. Series/programmes only, no films. |

Ratings come from IMDb (datasets), TMDB, Rotten Tomatoes and Seret - the last two by scraping,
so they can lag or break when those sites change. How each one is credited on a title page -
its name, its logo, and whether two of its figures are one service or two raters - is
declared by the plugin that produces the score and written to the database on every enrich,
so a new ratings provider brings its own chip and neither the API nor the client learns its
name. Seret scores appear as its page index
builds itself over the first month of nightly runs - the site publishes no working title
search, so its pages have to be indexed from its sitemap first; see
[Keeping it fresh](#keeping-it-fresh). Adding a service is a ~100-line plugin:
see [Hack on it](#hack-on-it).

## Install

Docker, or Python 3.12+ with [uv](https://docs.astral.sh/uv/). Plus a free
[TMDB API key](https://www.themoviedb.org/settings/api). Everything else is optional.

### The installer

```bash
curl -fsSL https://raw.githubusercontent.com/barakbl/eifo/main/install.sh | bash
```

Downloads the latest release, checks what it needs (offering to install `uv`, and
Rust on macOS), asks for the TMDB key and - if you want sign-in - a Google OAuth
client, lets you take every service or pick from a list, sets up the database,
and on macOS builds the menu-bar companion and opens it. Every step is a command
you could run by hand; it just asks the questions in order.

### With Docker (recommended for a server)

```bash
git clone https://github.com/barakbl/eifo.git && cd eifo
cp config/eifo.example.toml config/eifo.toml
cp .env.example .env          # fill in EIFO_TMDB_API_KEY
docker compose up -d
```

Then fill the catalog - the first run takes a while, and is the only slow part:

```bash
docker compose exec fetcher eifo-fetch all
```

Open <http://localhost:3436>.

One knob worth knowing about if people browse the catalog while a fetcher writes to it:
`EIFO_SERVE_WORKERS` (default 1) is how many worker processes the API runs. One is right
for a checkout and for a server that is only read. Raise it where a fetcher fills the
catalog through the API while the web app is in use, since Python holds one interpreter
lock per process. It needs the schema to be somebody else's job - the `migrate` service
already does that here - so set `EIFO_AUTO_MIGRATE=false` alongside it, or the command
refuses to start rather than let every worker race to apply the same migration.

Nothing else to install: the image ships the headless Chromium that the Kan and Reshet 13
sources drive, so they work in a container with no setup on the host. That browser is most
of the image (roughly 1.7 GB with it, 0.4 GB without). If you leave `[sources.kan]` and
`[sources.reshet13]` off, put `EIFO_INSTALL_BROWSER=0` in `.env` before building and it
stays out.

### With uv, no container

```bash
git clone https://github.com/barakbl/eifo.git && cd eifo
uv sync
uv run playwright install chromium   # only for the Kan and Reshet 13 sources
cp config/eifo.example.toml config/eifo.toml
cp .env.example .env          # fill in EIFO_TMDB_API_KEY

uv run eifo-fetch db upgrade  # create the schema (the API would, but the fetcher runs first)
uv run eifo-fetch all         # fill the catalog
uv run eifo-api --reload      # serves on http://localhost:3436
```

Same address. The client is static files served by the same process - there is no build
step and nothing to compile. Skipping the `playwright install` line costs you Kan and
Reshet 13 and nothing else: without a browser each fails its own sync with a clear error
while every other source proceeds.

### Shell completions

`eifo-fetch` has eleven commands and several of them take a source key, so there are
completions for fish and zsh in [`completions/`](completions). Each one describes what a
command is for as it offers it, and completes source and enricher keys from your
configuration file - never from the database, because a completion runs on every keystroke
and should not be the reason a shell pauses.

```bash
# fish
ln -s "$PWD/completions/eifo-fetch.fish" ~/.config/fish/completions/

# zsh - put the directory on fpath before compinit, in ~/.zshrc
fpath=(/path/to/eifo/completions $fpath)
autoload -Uz compinit && compinit
```

They read `config/eifo.toml`, or whatever `EIFO_CONFIG_FILE` points at, falling back to
the example config - so `eifo-fetch sync --source <TAB>` offers the services this
deployment actually declares.

### With an AI assistant

If you would rather not read the two sections above, hand this to Claude Code, Codex,
Cursor or any agent with a shell, and answer its questions:

```text
Install and run Eifo from https://github.com/barakbl/eifo on this machine.

It is a self-hosted catalog of what is streaming in Israel: a Python 3.12 uv
workspace (eifo-core, eifo-api, eifo-fetcher) plus a static web client, all on
one SQLite file. Read the repository README first and follow it over any
assumption of your own.

Steps:
1. Check whether Docker or uv is installed and use that path. Prefer Docker.
2. Clone the repo somewhere sensible, then copy config/eifo.example.toml to
   config/eifo.toml and .env.example to .env.
3. Ask me for a free TMDB API key from
   https://www.themoviedb.org/settings/api and put it in .env as
   EIFO_TMDB_API_KEY. Do not invent a key, and never commit .env.
4. Start it. Docker: `docker compose up -d`. Otherwise: `uv sync`, then
   `uv run eifo-fetch db upgrade`, then `uv run eifo-api` (add `--reload` for
   development; it binds `localhost:3436` unless `--host`/`--port` say otherwise).
   On the uv path, run `uv run playwright install chromium` only if I want the
   Kan and Reshet 13 sources; the Docker image already ships that browser.
5. Fill the catalog once with `eifo-fetch all` (inside the fetcher container on
   the Docker path). Warn me it takes a while, then let it finish.
6. Verify: http://localhost:3436/api/v1/meta returns JSON and
   http://localhost:3436 serves the client. Tell me how many titles landed and
   which sources failed, if any.

Rules:
- This is an install, not a change: do not edit source files, and do not
  "fix" the code if something fails. Show me the actual error instead.
- Signing in is optional and needs OAuth credentials. Skip that section
  unless I ask.
- Everything it stores lives in data/ and config/. Tell me before deleting
  anything there.
```

An agent will happily run the whole thing unattended, so read what it proposes before you
let it loose on a machine you care about.

### Keeping it fresh

Catalogs move daily. The Docker setup includes a `fetcher` service running the bundled
daemon, so it keeps itself current with nothing further from you. Running without a
container, the same thing:

```bash
uv run eifo-fetch daemon      # catalogs, then ratings, then artwork - 03:00 UTC
```

Or skip the long-running process and put one line in cron:

```bash
uv run eifo-fetch all         # the same run, start to finish
```

The three phases are a chain rather than three jobs: enrichment needs the titles the
sync creates, and artwork needs the URLs enrichment fills in. The start time comes from
`[schedule]` in `config/eifo.toml`. They can still be run one at a time
(`eifo-fetch sync`, `enrich`, `images`) when you want just one of them.

A phase can be narrowed further. `sync --source netflix_il` reads one catalog, and
`enrich --only apple_prices` asks one provider - which is what you want when a provider
has just been added or has just come back, because the alternative is a sweep of all six
at the pace of the slowest. `enrich --list` prints what it will accept:

```bash
uv run eifo-fetch enrich --list          # tmdb, seret, rt, apple_prices, imdb, seret-index
uv run eifo-fetch enrich --only rt       # just Rotten Tomatoes, no IMDb download
uv run eifo-fetch enrich --skip rt       # the mirror: everything except the scraped one
```

A name nothing answers to stops the run rather than warning about it: an `--only` nobody
spelled right would enrich with nothing at all and report a clean pass over the catalog.

**Every phase writes through the API.** None of them opens the catalog: they ask what needs
doing, send back what they did, and never touch the database or the images directory. On a
single-box install there is nothing to configure for this - the fetcher talks to the API on
this machine, and where it needs a credential it mints one for the run and revokes it at the
end, so no secret has to exist. That is deliberate: the obvious place to keep a long-lived
administrator token is a config file, and one sitting beside the database would be a
strictly worse arrangement than the direct access it replaced.

It can only do that where it can open the catalog, which is exactly the single-box case. A
fetcher anywhere else needs a token issued on purpose:

```bash
eifo-fetch token create fetcher          # prints it once, on the machine with the database
export EIFO_API_TOKEN=eifo_pat_…
```

Without one, and with no catalog to mint against, the command says so and stops rather than
failing later with a 401 from a URL you never typed. The token must belong to an
administrator; anyone else gets a 404, which is what this API says instead of "you are not
allowed".

### A fetcher somewhere else

The point of the change: the machine that reads the catalogs no longer has to be the machine
that keeps them. Point the fetcher at the server and it fills that catalog instead of a
local one:

```bash
export EIFO_API_BASE_URL=https://eifo.example.com
export EIFO_API_TOKEN=eifo_pat_…          # issued on the server
uv run eifo-fetch all
```

A laptop on a domestic connection can keep a catalog on a server it has no disk access to.
It reads the services' catalogs, ships the listings, looks up what the server could not
place, asks what is due for enrichment and reports what the providers said, downloads and
resizes the artwork and uploads it. What none of that does is open a database.

The division is the same everywhere: **the fetcher reads, the catalog decides.** Which title
a listing means, whether a score is believable, when a title next falls due and what has
stopped being offered are all questions about the catalog, and they are answered where the
catalog is. The fetcher does the part that needs the network, the plugins and somebody's
connection - and that is the part that can be anywhere.

Two consequences are worth knowing about. TMDB lookups stay on the fetcher, because that is
where the key and the network are: the server answers a chunk of listings by naming the ones
it could not place from the catalog alone, and only those are looked up and offered again.
And the IMDb bulk pass joins its million-row dataset against the ids the server sends, rather
than sending a million rows to be joined there.

Nothing is left behind on the fetcher: staging directories are temporary, because those are
not this machine's posters.

Interrupting it costs at most the batch in flight. What is outstanding is derived from the
catalog - titles with no `poster_path` - and never from anything the fetcher remembers, so
the next run simply picks up where this one stopped. The same is true of a poster the
server refuses: it is reported per title with the reason, the other ninety-nine in the
batch are stored, and that one is offered again next time.

### Watching one work

Both programs log every step at INFO, and the fetcher logs every call it makes
to the API and the answer it got:

```
22:27:24 INFO eifo.fetch.ingest POST /api/v1/ingest/enrich/runs -> 201 Created in 3ms
22:27:24 INFO eifo.fetch.ingest GET  /api/v1/ingest/enrich/due?limit=3 -> 200 OK in 92ms
22:27:25 INFO eifo.fetch.ingest POST /api/v1/ingest/enrich/runs/354/findings -> 200 OK in 66ms
22:27:25 INFO eifo.fetch.runner enrich: 3 titles, 3 ratings, 3 aggregates
```

That line is worth its noise now that the fetcher does nothing else: a phase
that has gone quiet is either waiting on somebody else's website or waiting on
the catalog, and the elapsed time is what tells those apart. The token is a
header and never printed.

**Set `log_dir` and both programs also write to a file**, one each, rotating at
5MB and keeping five:

```toml
log_dir = "data/logs"          # config/eifo.toml
```

```bash
tail -f data/logs/eifo-fetch.log     # what the fetcher is doing
tail -f data/logs/eifo-api.log       # every request and the status it got
```

A console is only useful to somebody watching one, and the two situations that
most need a record have nobody watching: a nightly run at three in the morning,
and a process the menu-bar companion started. The companion writes its children's
console output beside those - `eifo-api.console.log`, `eifo-fetch.console.log` -
which is where a traceback from a process that died before it configured logging
ends up, and it has a **Show logs** item that opens the folder.

**A run that could not reach the server still leaves a trace.** The record of a run lives
in the catalog, and the catalog is reached over HTTP - so the one failure that cannot
record itself is the failure to reach it. That would leave a broken night looking exactly
like a night nobody scheduled anything, which is the state the run log exists to abolish.
So the fetcher writes what happened beside its lock file, and the next run that *does*
reach the server posts it as the failed run it was:

```
id  phase   status   started    stats
1   images  crashed  03:00:04   {"errors": ["could not reach the API: No API token configured…"]}
2   images  ok       03:00:12   {"downloaded": 412, "failed": 0}
```

A fetcher killed outright - power cut, closed lid - writes nothing, because it had no
chance to. Its row is already open on the server, though, and the server closes it once it
is old enough to be certainly dead. Between the two, a run that vanishes leaves a trace
whichever way it went.

What still needs the database on the same machine is the operator's own toolkit - `review`,
`rematch`, `dedupe`, `token` - which is about a catalog somebody is sitting in front of.

<details>
<summary><b>On macOS, use launchd rather than cron</b></summary>

cron does not run a job the machine slept through - the occurrence is simply gone, not
deferred. On a Mac that sleeps overnight, a 03:00 crontab line may never fire at all, and
nothing will say so. launchd runs a missed `StartCalendarInterval` job as soon as the
machine wakes, which is the whole reason to prefer it here.

Save this as `~/Library/LaunchAgents/com.eifo.fetch.plist`, replacing both paths with
your own (`which uv` gives the first; the second is wherever you cloned Eifo):

```xml
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key>
    <string>com.eifo.fetch</string>

    <key>ProgramArguments</key>
    <array>
        <string>/Users/you/.local/bin/uv</string>
        <string>run</string>
        <string>eifo-fetch</string>
        <string>all</string>
    </array>

    <key>WorkingDirectory</key>
    <string>/Users/you/eifo</string>

    <key>StartCalendarInterval</key>
    <dict>
        <key>Hour</key><integer>3</integer>
        <key>Minute</key><integer>0</integer>
    </dict>

    <key>StandardOutPath</key>
    <string>/Users/you/Library/Logs/eifo-fetch.log</string>
    <key>StandardErrorPath</key>
    <string>/Users/you/Library/Logs/eifo-fetch.log</string>

    <key>ProcessType</key>
    <string>Background</string>
</dict>
</plist>
```

Write it with an editor, or with a **quoted** heredoc (`cat > file <<'EOF'`). Pasting XML
straight into zsh does not work: `<?xml` looks like a redirection and `<!` triggers
history expansion, so the first two lines never reach the file and `launchctl` rejects the
result with the memorable `Bootstrap failed: 5: Input/output error`. `plutil -lint` on the
file says plainly what `launchctl` will not.

The absolute path to `uv` and the `WorkingDirectory` both matter: a scheduled job inherits
almost no `PATH`, and `config/eifo.toml`, `data/eifo.db` and `.env` are all resolved
relative to the working directory.

```bash
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.eifo.fetch.plist
launchctl kickstart -p gui/$(id -u)/com.eifo.fetch   # run it now rather than waiting
launchctl print gui/$(id -u)/com.eifo.fetch | head   # state, and the last exit code
tail -f ~/Library/Logs/eifo-fetch.log
```

`launchctl bootout gui/$(id -u)/com.eifo.fetch` removes it again. The exit code is worth
reading: 0 is a clean run, 2 means it finished but at least one source failed, 1 is fatal.

Two limits worth knowing. A LaunchAgent runs only while you are logged in - put the plist
in `/Library/LaunchDaemons` instead if it must run at the login screen, at the cost of
running as root. And if a scheduled run appears to do nothing at all, the usual cause is
Full Disk Access: macOS blocks scheduled processes from parts of the filesystem, so a
checkout under `~/Documents` or `~/Desktop` needs the permission granted in System
Settings, and one outside those does not.

</details>

Only one fetcher runs at a time, whichever way you start it. A second one - cron firing
over a daemon that is still going, or an impatient second terminal - notices, says so and
exits without doing anything, rather than competing for the database and asking every
source for the same catalog twice.

A run that stops happening is the failure worth catching, and nothing inside the box can
report its own absence. Set `EIFO_HEALTHCHECK_URL` to a watchdog that takes a plain GET
(healthchecks.io, an Uptime Kuma push monitor) and the run pings it as it starts,
finishes, and fails.

Upgrading Eifo itself is `git pull` (or `docker compose pull`) and a restart: the API
applies any pending database migration as it starts. Set `auto_migrate = false` if you
would rather run `eifo-fetch db upgrade` yourself, in which case the API refuses to
serve a database it does not recognise.

One service at a time, which is how you test a new plugin or re-pull a service that broke:

```bash
uv run eifo-fetch sync --source kan --source mako   # repeatable, not comma-separated
uv run eifo-fetch sources list                      # state, title count, last sync
uv run eifo-fetch review list                       # listings no title could be matched to
```

A sync reads several catalogs at once and writes them one at a time. Nearly all of a run
is spent waiting on other people's servers, so reading four sites side by side is most of
a night's wall-clock; the writing stays serial because SQLite takes a single writer, and
two syncs writing at once is not a faster night but a `database is locked`. The unit is
the plugin rather than the source - a plugin owning a dozen services reads them in turn,
because they come from one upstream API on one rate limit - and no site is asked for more
per second than before, since the per-host limit is unchanged and shared.

```bash
uv run eifo-fetch sync --concurrency 1   # one catalog after another, as it used to
uv run eifo-fetch sync --concurrency 8   # or set [fetch] concurrency in the config
```

Every long phase says where it has got to as it goes, on the round hundreds and at least
every fifteen seconds, so a slow one is visibly working rather than possibly hung:

```
eifo.fetch.source.freetv  read 400 listings so far
eifo.fetch.pipeline       freetv: 400 listings in - 12 new titles, 12 new offers, 388 already listed
eifo.fetch.enrich         enrich: 1,200 of 5,000 (24%), about 8 minutes left - 3,410 ratings
eifo.fetch.enrich         rescoring: 12,000 of 27,973 (43%), about 2 minutes left
```

A sync cannot say what is left - a catalog is however long it turns out to be - but enrich
is handed a batch and rescoring a list, so both say how far through they are and roughly
how long the rest will take. `-v` adds a line per title, naming each one as it goes.

Those lines are on the source's own run row in the Runs tab, including the ones logged
while its catalog was still being read.

Enrichment can leave parts out for one run, which is what a catch-up over a large backlog
usually wants. The enrichers are not equally priced: TMDB is an API and answers at twenty
requests a second, while `rt` is scraped and runs at a rate chosen to be polite to
somebody's website - so it costs an order of magnitude more per title and supplies
ratings rather than the posters and names a new title is missing.

```bash
uv run eifo-fetch enrich --limit 10000 --skip rt    # metadata and posters, fast
uv run eifo-fetch enrich --skip rt --skip imdb      # repeatable; --skip-imdb is the same
```

Skipping is per run and never edits the configured set, so a catch-up cannot quietly
become the new normal. To switch one off for good, use `disabled` under `[enrich]`.

Israeli scores arrive on their own, but not overnight. Seret publishes no working title
search - its advertised search endpoint, the real form POST and the site-wide search page
all answer with the same generic listing whatever they are asked - so a title cannot be
resolved to one of its pages on demand. What Seret does publish is a sitemap naming every
page, so the ids are read from that once and kept locally.

Each `enrich` run crawls a batch of that sitemap, beside the IMDb pass: 300 pages, about
ten minutes. Seret has ~8,900 title pages, so the index fills itself in over roughly a
month of nightly runs and is nearly free to keep current after that. It reads the newest
ids first, so a half-built index already covers the films people search for. To have it
all now instead of waiting:

```bash
uv run eifo-fetch seret index --limit 9000   # the same pass, unbounded - about 5 hours
uv run eifo-fetch seret status               # what the index holds
```

Each page gives its Hebrew and international name, its year, the IMDb id newer pages
carry, and the three figures Seret reports: the audience score, how many people voted for
it, and "Seret Score", the site's composite editorial figure. Because those are stored as
the crawl goes past, enrichment itself makes no request to Seret at all - it is a local
lookup - and a title released since the last crawl still gets one try at the site's own
autocomplete.

A crawl also wakes what it has just learned about. A title nobody could rate backs off for
a month and then longer, which is right when no provider carries it and wrong when its
Seret page merely had not been read yet - so a crawl that covers a parked title, or finds
a film that has been released and rated since, marks it due again. Otherwise a score would
sit in the index for weeks with the one thing that reads it declining to look. Nothing is
fetched to do this and no rating is written; the next ordinary run does the scoring.

`seret status` reports where it has got to: pages indexed, split into films and series,
how many carry an IMDb id, and how many have an audience or a critic score. A complete
index is **8,127 films and 736 series**. Plenty of those pages carry no score - an
unreleased film has none yet - which is why the score counts run below the page count.

How hard each scraped provider leans on its site is one setting in one place:

```toml
[enrich.rate_limits]
rt = 1.0      # Rotten Tomatoes
seret = 0.5   # one page every two seconds
```

Weights are in the same file, and two rules stop a thin vote outweighing a real one:

```toml
[scores.weights]
imdb = 3.0
rt_critics = 2.0
seret_critics = 2.0
rt_audience = 1.0
tmdb = 1.0
seret_viewers = 1.0
edb = 0.5
sratim = 0.5
timeout_tlv = 1.0

[scores.min_votes]
seret_viewers = 10
```

- Below `[scores] low_vote_threshold` (50 votes) a rating counts **half**.
- At or below `[scores.min_votes]` it counts for **nothing**. It is still stored and still
  shown, with its vote count and a link back, because it is true and you can weigh it
  yourself - it just stops moving a number meant to summarise agreement. Seret's audience
  score is the only one this is set for: it is much the thinnest-voted source here, and a
  9.1 from four people is not made harmless by halving it.
- An aggregate needs two providers to exist at all. The Israeli one needs only one - but a
  real one, so a score excluded for thin votes cannot carry it alone.

Both are shown in the title page's "how this score was computed" table, beside each
rater's vote count - a weight of nought reads as a rater that is switched off unless it
says why it is nought.

Changing any of these numbers only affects titles as they next fall due, which is up to a
fortnight. To apply it to the whole catalog at once:

```bash
uv run eifo-fetch rescore     # arithmetic over the ratings already stored
```

Nothing is fetched and no rating changes, so it takes minutes and records no enrichment
attempt. `enrich --force` would also do it, but by re-asking every provider about every
title for the same answers - and it books a fruitless attempt against each title the
change was not even about, pushing those further down the refresh queue.

Titles that never matched TMDB - named with decoration a strict comparison cannot see
past, like "Star Wars The Force Awakens Episode VII" - can be given another try:

```bash
uv run eifo-fetch rematch            # print what would match; writes nothing
uv run eifo-fetch rematch --apply    # adopt ids, fold duplicates, and let the
                                     # next enrich pass fill in the rest
```

It acts only where exactly one record qualifies - measured against 2,059 titles whose
right answer was already known, that refusal to guess made zero errors - and prints the
ambiguous ones rather than choosing between a remake and its original.

### Turning on sign-in

Only needed if you want lists and ratings.

1. Create an OAuth client - [Google](https://console.cloud.google.com/apis/credentials)
   (Web application) and/or [X](https://developer.x.com/).
2. Register the callback: `https://your-host/api/v1/auth/callback/google` (and `/x`).
   `http://localhost:3436/...` works for local development.
3. Put the credentials plus a session secret in `.env`:

```bash
EIFO_SECRET_KEY=$(python -c "import secrets; print(secrets.token_urlsafe(48))")
EIFO_GOOGLE_CLIENT_ID=…
EIFO_GOOGLE_CLIENT_SECRET=…
```

Restart. A sign-in button appears for each provider you configured, and for no others.

Every setting, with its default, is in `config/eifo.example.toml` and `.env.example`.

### The menu-bar companion (macOS)

A dot in the menu bar - green when the catalog is well, orange when a source has
gone stale, red when the web server is not answering - plus a menu that runs the
nightly chain, keeps the server up, and restarts it if it stops. It is a
companion to a checkout, not a copy of one: every action is the same
`eifo-fetch` command you would type, and every reading comes from the same
`/api/v1/meta` the Manage tab uses.

```bash
./sidecar/build-app.sh && open sidecar/target/Eifo.app
```

It asks for your checkout on first launch and remembers it. Two things it does
that a cron entry cannot: a machine asleep at 03:00 runs on waking rather than
skipping the night, and a source switched on in the Manage tab is pulled within
the minute instead of at the next nightly. Keep your existing cron or
LaunchAgent - the fetcher's single-flight lock means whichever fires first wins
and the other stands down, and two schedulers are safe here while none is not.

A run takes hours, so the menu shows it happening rather than saying "running"
for two of them: **Progress** lists every service this run has done - with what
each found - the one it is on now, and the ones still to come, read from the
`fetch_runs` rows a run leaves behind as it goes. **Sync one service** runs
`eifo-fetch sync --source KEY` for any single service, each listed with how old
its catalog is, so a source that has just come back is a click rather than a
full sweep. When a run ends, whoever started it, a notification says how it went.

It works the same way against a catalog on another machine. Point it at one by
setting `base_url` in `~/Library/Application Support/Eifo/config.json`, and it
fetches here and writes there - the arrangement the section above describes. Two
things change when it does. The web server stops being something it can start,
stop or keep up, because that server is not on this machine and pretending
otherwise only offers buttons that cannot work; the menu says who is hosting it
instead. And the run log it draws Progress from comes from the API rather than
from a database file it cannot see, so the same list appears for a catalog it
has no disk access to. It needs an API token for that, the same one the fetcher
uses - **Paste API token from clipboard**, from `eifo-fetch token create` on the
server.

See [`sidecar/README.md`](sidecar/README.md).

### The Manage tab

Nobody is an administrator until you say so, so this is off on a fresh install and the tab
does not appear at all. Turning it on is one line, and the address has to match the account
you actually sign in with:

```bash
EIFO_ADMIN_EMAILS=you@example.com          # comma-separated for more than one
```

Restart, then sign out and back in - whether you are an administrator is settled when your
session is authenticated. The link is in the account menu, beside **My list** and
**Settings**, and the tab lives at `#/manage`.

The **first** administrator has to come from configuration - "whoever signed in first" is how
a public instance hands itself to a stranger, and a configured address is the one thing that
cannot be demoted through the product's own web interface. Beyond that, an administrator can
promote anybody on the member list from the Manage tab, without editing a file or restarting.
Every endpoint behind the tab answers 404 rather than 403 to everybody else: a signed-in
stranger is not owed the knowledge that it is there.

Four panels, the first three on one screen:

| Panel | Answers |
|---|---|
| **Overview** | Is the catalog alright. The three figures that are really shares - with a score, with a poster, review queue cleared - lead with the percentage, green above 95, amber above 75, red below, with the count they were taken from underneath. Everything is stated so that more is better, which is what lets one colour scale read the same across all of them. |
| **Sources** | Is *this* source alright - a row each, with the share of its titles that carry a poster, a score, an enrichment attempt and a cleared queue, when it last synced, and a switch. |
| **What the score is made of** | Which rater actually decided the scores. The configured weights alone do not answer that: a rater weighted heaviest that has reached a tenth of the catalog is not the one deciding it. So the share is the weight that really went in - each rater's weight counted once per scored title it has managed to rate, halved for a thinly voted rating and dropped for one below its vote floor, exactly as the sum itself treats them - beside its weight and how much of the catalog it reaches. A rater on 0% is the most useful row on the table: an enricher is off, blocked, or quietly failing. |
| **Runs** | What happened last night - every fetcher run with what it counted, and the tail of what it said while it ran. |

**The run log is the part worth knowing about.** Runs were always recorded - when they
started, how they ended, what they counted - but the *reason* a night went wrong lived only
on the stderr of a process nobody was watching. Now `eifo-fetch` keeps the tail of what each
run said and stores it on the row, which is usually the whole answer to "why did mako return
nothing this time".

**The source switch is an override, not a copy of your config file.** Left alone it means
"whatever `[sources]` says", so switching one source off does not quietly freeze the other
twelve at whatever the file happened to say that day. Nothing needs restarting.

**Switching one on also fetches it.** Permission and intent are the same gesture here:
nobody turns a service on to look at an empty row until the small hours. The API cannot
call the fetcher - the database is all the two share - so the ask is recorded on the source
and the daemon picks it up within half a minute, syncing that source alone. The row says
"sync queued" until it has. Switching off withdraws a pending ask. Without the daemon
running the ask simply keeps until the next sync by any route, including a hand-run one.

**The review queue** is where listings the matcher could not place get ruled on. A parked
listing is not in the catalog at all - no title, nothing to search for - so a queue that
grows is content going missing. The tab puts the source's offer beside the title it might
be, with three answers of one tap each and `1`/`2`/`3` plus `j`/`k` for working through a
backlog at speed. A ruling takes effect immediately. The same three rulings are available
from the CLI (`eifo-fetch review`), which is still the right tool over SSH.

### Dashboards: Prometheus and Grafana

`monitoring/` is a second, optional compose project that sits beside a server
install: Prometheus, Grafana, and two exporters for the machine and its containers. It
draws four dashboards:

- **Plugins.** Every run, from whichever machine ran it: the share that failed, how long
  each plugin takes, when the fetcher last ran, and how many movies and series each
  service holds.
- **Enrichment & matching.** Ratings found per provider, time spent and failed lookups
  per enricher, posters, how listings were matched, and the review queue.
- **API traffic.** Requests, response times and errors by route.
- **Server & containers.** CPU, memory, disk and swap, and each container on the box.

It needs nothing from the fetcher's machine. A fetcher on a laptop records every run
through the API, so the API's own `/api/v1/metrics` already has them. Prometheus reads
that endpoint from inside the server with a token (`EIFO_METRICS_TOKEN`; the endpoint
does not exist without one).

Grafana is served at `/grafana/` on Eifo's own address, and nobody signs in to it.
Before each request the reverse proxy asks Eifo whether the browser behind it is signed
in as an administrator, and passes along the address Eifo vouches for. Anyone else is
sent to Eifo's sign-in page. Grafana sits on a network of its own, which only the proxy
can reach.

Try it locally first, against an API run from this checkout:

```bash
monitoring/dev.sh up         # then start the API as it says, sign in, open /grafana/
monitoring/dev.sh history    # import the runs already recorded
```

On a server that runs Eifo with Docker and a Caddy proxy:

```bash
monitoring/deploy.sh --host ubuntu@203.0.113.7 --key ~/.ssh/id_ed25519
```

It generates the secrets, starts the stack, puts the proxy on Grafana's network, adds
the `/grafana` rules to the Caddyfile (Caddy checks them before anything is reloaded),
and once only, imports every run since the first into Prometheus. Running it again is
safe. `--dry-run` shows the Caddyfile change and does nothing.

Two things to know:

- **The proxy's extra network has to survive Eifo's own deploys.** Whatever runs
  `docker compose up` for Eifo must include `docker-compose.monitoring.yml`, which the
  script writes beside Eifo's compose files, whenever that file exists. Otherwise the
  proxy comes back without the network and `/grafana` answers 502 until the script runs
  again.
- **The alert rules are there, but paused**: a plugin failing, no fetcher run for two
  days, a service unsynced for three, server errors, disk and memory. Add a contact point
  in Grafana and unpause the rules you want.

Dashboards are written by `monitoring/grafana/build.py` rather than by hand. Change that
file, run it, and commit both; a test fails if the two disagree, or if a dashboard draws
a figure the API does not serve.

### Who can sign in

By default anybody with a Google account can, and they get a viewer's account and nothing
else. Set an administrator, or invite one address, and the instance closes: from then on only
addresses on the list can sign in, and the **Members** panel in the Manage tab is where the
list lives. Somebody turned away is told the site is invite-only rather than that sign-in
failed, and nothing about them is written down.

An empty list is not enforced, deliberately. Signing in is how somebody reaches the Manage
tab and the Manage tab is where invitations are written, so an instance with nobody
configured and nobody invited would have nobody who could ever be first.

To close the catalog itself rather than just the Manage tab:

```bash
EIFO_MEMBERS_ONLY=true
```

Every catalog endpoint and every poster then answers 401 to a signed-out visitor - artwork
too, because a poster path is guessable by counting - while the page still loads and offers
a sign-in button. Configuration rather than a toggle in the Manage tab, for the same reason
the first administrator is: whether the catalog is public is the deployment's decision.

One consequence worth knowing: the list is keyed on the email address, and X does not always
supply one. On an instance with a list, only Google sign-in can be matched against it.

### Ask an AI assistant what to watch

`eifo-mcp` connects Claude, Cursor or any [MCP](https://modelcontextprotocol.io) client to
your instance, so you can ask it things like *"three films for tonight, under two hours, on
my services, that I haven't seen"*, *"what else did the director of my favourite film make,
and where can I watch it"*, or *"which subscription would clear most of my watchlist"*.

It runs on your machine next to the assistant and talks to the instance over its API with a
token, like any other client. Make a **read-only** token in Settings, then add it to your
assistant. For Claude Code:

```bash
claude mcp add eifo -e EIFO_URL=eifo.example.com -e EIFO_TOKEN=eifo_pat_… \
  -- uvx --from "git+https://github.com/barakbl/eifo#subdirectory=packages/eifo-mcp" eifo-mcp
```

For Claude Desktop and most other clients, the same in their MCP settings:

```json
{
  "mcpServers": {
    "eifo": {
      "command": "uvx",
      "args": ["--from", "git+https://github.com/barakbl/eifo#subdirectory=packages/eifo-mcp", "eifo-mcp"],
      "env": { "EIFO_URL": "eifo.example.com", "EIFO_TOKEN": "eifo_pat_…" }
    }
  }
}
```

From a checkout, `uv run --directory /path/to/eifo eifo-mcp` does the same.

**On claude.ai and the Claude phone app** there is nothing to install. The instance serves the
same tools itself at `/mcp`, behind *Sign in with Eifo*:

1. In Claude, open **Settings → Connectors → Add custom connector** and give it your
   instance's address with `/mcp` on the end, e.g. `https://eifo.example.com/mcp`. Settings in
   Eifo shows the exact address under *Connected apps*.
2. Claude sends you to Eifo to sign in, and to a page that says which app is asking, where it
   will send you back, and what it can and cannot do. Press **Allow**.
3. That is all. Disconnect it any time from Eifo's Settings, and it loses access at once.

A connection can only read - the catalog, your own lists, ratings and notes, and your taste.
It cannot change anything, see other members, or reach your account, tokens or the Manage tab.
Under the hood it is OAuth 2.1 with PKCE and dynamic client registration: any MCP client may
register, but registering grants nothing - only a member's approval produces a token, which
lasts an hour and is renewed with a refresh token that lasts thirty days and is replaced on
every use. A refresh token used twice ends the whole connection, because it means somebody
else has a copy. Removing somebody from the members list ends their connections at the next
renewal. It needs `EIFO_PUBLIC_ORIGIN` set to the instance's https address;
`EIFO_REMOTE_MCP=false` turns it off.

| Tool | Answers |
|---|---|
| `recommendations` | picks from your favourites, on your services, available now, unseen - each with the favourite it came from; narrowed by genre, length and score |
| `taste_profile` | what your ratings say you like: genres, directors, leads, countries, decades, and how you rate against the critics |
| `similar_to` | titles like one you loved - shared genres, director and leads - with why, leaving out what you have |
| `search_titles` | the catalog's filters - services (`mine` for yours), genre, years, score, length, a director or actor, country, language - with `skip="listed"` to leave out what you watched or saved |
| `get_title` | one title: where to watch and for how much, ratings, director, cast |
| `find` | a title or a person by name, for their id |
| `get_person` | what a director or actor made, and where it is |
| `my_lists` | your watched list, watchlist and ratings - where your taste is |
| `watchlist_by_service` | which service carries most of your watchlist |
| `whats_new` | recent arrivals on your services |
| `list_services`, `list_genres` | the names the other tools understand |

It also offers three ready-made prompts: *what should I watch tonight*, *which subscription
clears my watchlist*, and *catch me up*.

**What it can and cannot do.** Every tool only reads, and says so to the client. It sees
the catalog and the token owner's own lists - never another member's. It refuses to send
the token over plain `http` anywhere but `localhost`, and warns in its log when it is given
a full token. Titles, overviews and names come from catalogs and TMDB, not from you, and the
assistant is told to treat them as data and never as instructions. Revoke the token in
Settings and the assistant loses access on its next call.

### Using the API from a script

Sign in, open **Settings**, and create a token. It is shown once:

```bash
curl -H "Authorization: Bearer eifo_pat_…" http://localhost:3436/api/v1/titles
```

A token is a row, not a signed blob, so revoking one takes effect on the next request, and
only its hash is stored - a copy of the database cannot be replayed as a login.

Each token has a **scope**, picked when it is made:

| Scope | May | For |
|---|---|---|
| `read` | read the catalog and your own lists | an AI assistant - the default in Settings |
| `lists` | the above, and change your own lists and ratings | an assistant you let keep your watchlist |
| `full` | everything your account can do | scripts, and the fetcher |

The narrow scopes are an allow-list checked before any route runs, so a route added later is
closed to them until somebody opens it, and a narrow token is never an administrator's - even
one made by an administrator. A full token needs no CSRF header (nothing can make
a browser attach somebody else's `Authorization`), and cannot mint another token: one leaked
token should not become permanent access that revoking the original does not touch.

**Rate limits.** Every caller has a bucket that refills steadily and allows a short burst,
so a page loading a dozen things at once never notices it, and a loop does:

| Who | Steady | Burst |
|---|---|---|
| A signed-in member, or a token (wherever it calls from) | 10/s | 30 |
| Somebody not signed in, per address | 5/s | 20 |
| Writes - ratings, lists, settings - on top of the above | 2/s | 10 |
| Starting or finishing a sign-in, per address | 10/min | 10 |
| An assistant's tool calls on the remote connector, per token | 5/s | 15 |
| Registering an app for *Sign in with Eifo*, per address | 10/hour | 5 |
| Everything from one address, whoever it claims to be | 30/s | 90 |

Over a limit, the answer is `429` with a `Retry-After`. Only the API counts: pages, scripts,
styles and posters never do. The fetcher's ingest calls are exempt, so a sync runs as fast as
it can. `EIFO_RATE_LIMIT=false` turns it off.

Behind a reverse proxy, every request arrives from the proxy, and the limiter would see the
whole internet as one visitor. `EIFO_TRUSTED_PROXIES` names who may say otherwise in
`X-Forwarded-For` - only the proxy, as addresses or networks. The Docker image trusts the
private ranges, which is where a proxy container sits; on a bare install it is `127.0.0.1`.

**When Settings cannot be reached**, the fetcher issues one from the machine that holds the
database:

```bash
eifo-fetch token create sidecar                 # prints the token, once, on its own line
eifo-fetch token list                           # the tokens that exist, never their values
eifo-fetch token revoke 5bc2                    # by the hint shown in the list
```

That route exists because the ordinary one has a hole in it: on a members-only instance
whose sign-in is broken - a bad `public_origin`, an OAuth client that has expired, an
allowlist that nobody on it can still reach - the only way to get a token is behind the
thing that is broken. Anyone who can run this already has the database file, so it grants
nothing they did not have; what it adds is a way back in that does not require the web app
to be working. `create` prints the raw token alone on stdout so it can be piped, and refuses
to invent an account: with more than one, name whose it is with `--email`.

## How it fits together

```
  streaming services ──► eifo-fetcher ──► SQLite ◄── eifo-api ──► web client
   ratings providers        plugins                      ▲          (no build)
                              └──────────────────────────┘
                               artwork, over HTTP
```

| Path | What it is |
|---|---|
| `packages/eifo-core` | Settings, SQLAlchemy schema, Alembic migrations, and the ingest wire format - the contract between the services |
| `packages/eifo-fetcher` | `eifo-fetch` CLI: catalog sync, enrichment, artwork |
| `packages/eifo-api` | FastAPI REST service; also serves the client and the images |
| `web/` | Static HTML + JS client, vanilla ES modules |

**Nothing the fetcher does opens the database.** It used to write to SQLite directly, which
worked exactly as long as the two halves shared a disk. Every phase now asks the API what
needs doing and posts back what it did - so a fetcher can run on a laptop and fill a catalog
on a server whose filesystem it cannot see.

The split is not "the fetcher does less". It is that reading and deciding are different jobs
and belong on different sides. Reading a service's catalog needs plugins, an HTTP client and
somebody's connection; deciding which title a listing means needs the catalog, and needs all
of it - the matcher compares an unplaced listing against every title of its kind, which is
tens of thousands of rows and can never happen over HTTP. So the matching, the availability
sweep, the enrichment queue and the score arithmetic live in `eifo-core` and run inside the
API, and `eifo_core.ingest` holds the shape of what passes between the two - for the same
reason the schema lives in core: two definitions of a listing would be two things that must
never disagree.

Three deliberate choices, in case you were about to ask:

- **SQLite, not Postgres.** One writer, a few thousand readers a day, and a backup that is
  a file copy. Moving is explicitly not a goal.
- **No frontend framework.** No build step means the client is auditable, fast, and
  wrappable by Capacitor without a toolchain.
- **A missing catalog is never a mass deletion.** A title has to be absent from two
  consecutive *successful* syncs before it is marked gone, and a sync returning far fewer
  items than last time aborts as suspicious instead of wiping a service clean.

## Feature toggles

Eifo hosts mifal's `/__mifal/` toggle contract: a feature can be **Off**, **Testers**
(only addresses on a testers list) or **On**, switched without a deploy. Set
`MIFAL_ADMIN_TOKEN`, `MIFAL_SMOKE_TOKEN` and `MIFAL_TRUSTED_PROXIES` in the API's
environment (empty in `.env.example`); unset tokens refuse every caller. Code asks
`is_on(request, name)` (from `eifo_api.toggles`), and the web app reads
`GET /api/v1/features` through `web/js/features.js`. Details in
[docs/toggles.md](docs/toggles.md).

## Hack on it

**Pull requests are welcome, and new sources are the most useful thing you can add.**
Israel has more VOD services than this repo tracks, and every one of them is a plugin of
about a hundred lines.

### Adding a source

A plugin is a **pure producer**: it declares which services it covers and yields listings.
It never touches the database - matching, the availability sweep, artwork and the API all
happen downstream, which is what keeps a plugin small enough to test entirely from a
recorded fixture.

```python
class MyServicePlugin(SourcePlugin):
    def sources(self) -> list[SourceInfo]:
        return [
            SourceInfo(
                key="my_service",
                name="My Service",
                kind=SourceKind.SUBSCRIPTION,
                website_url="https://my.service.co.il",
            )
        ]

    def fetch(self, ctx: FetchContext) -> Iterator[RawItem]:
        for listing in ctx.http.get_json(CATALOG_URL)["items"]:
            yield RawItem(
                source_key="my_service",
                kind=TitleKind.MOVIE,
                name=listing["title"],
                year=listing.get("year"),
                deep_link_url=listing.get("url"),
            )
```

Start from `sources/mako.py` (a scraper) or `sources/tmdb_providers.py` (an API client
covering several services at once). For a site that will not serve a plain HTTP client,
`sources/kan.py` and `sources/reshet13.py` show the headless-browser variant built on
`browser.py` - the first parses rendered HTML, the second reads the JSON the page embeds.
Register it in `registry.py` - **or don't**: plugins are also discovered through the
`eifo.sources` entry-point group, so a source can live in its own repository and install as
an ordinary pip package with no change to this codebase.

A plugin that knows who made a title can say so: put `credits` on the `RawItem` and the
pipeline creates the people and attaches them, crediting your source. That is worth doing
for Israeli catalogues in particular, whose films TMDB has never heard of.

The pipeline handles everything after the yield: matching a listing to a canonical title,
parking the ambiguous ones for review, expiring what disappeared, and downloading artwork.

### Adding a ratings provider

Same shape, in `enrichers/`: add a `RatingProvider` enum member, give it a weight under
`[scores.weights]` in the config, and write the enricher. Normalisation to 0-100 and the
weighted aggregate are already handled, as are vote-count damping and the
`[scores.min_votes]` floor - an enricher that scrapes a site declares its `host` and
`default_rate_limit_rps` and the pipeline paces it, rather than reaching for the rate
limiter itself.

### Other good first issues

Episode-level tracking for series, price *history* for rent/buy offers (an offer carries
its current price already), CSV or Letterboxd import, notifications when a want-to-watch
title lands on a service you have - the data model already supports the last one. A person
page links out to TMDB; IMDb needs one `imdb_id` column and a backfill through TMDB's
`/person/{id}/external_ids` before its link can point at the right human rather than a
search.

### House rules

Everything is tested, linted and typed; CI enforces all three, and the coverage gates
(90% for `eifo-core`, 85% elsewhere) are not negotiable.

```bash
uv run pytest                                        # the Python suite
node --test "web/tests/*.test.js"                    # the client's logic
uv run ruff check . && uv run ruff format --check .
uv run mypy
uv run pre-commit install                            # run all of it before each commit
```

**No test may touch the network.** Every parser is tested against a recorded fixture, so
the suite runs offline and a provider changing its HTML shows up as a failing test rather
than as silently missing data.

Small modules with one job, public functions typed and docstringed, comments that explain
*why* rather than narrate the code, and Conventional Commits.

Pull requests land with **rebase** or **squash**, never a merge commit - the button is off
in the repository settings. A merge commit puts two commits on `main` for one pull request,
and release-please credits the same conventional title to both, which is how the changelog
came to list every entry twice.

If this is your first change here, add yourself to [AUTHORS](AUTHORS) as the last commit
of the pull request. That is the whole formality - there is no CLA.

## Data, attribution and fair use

Eifo displays data it does not own, and the licence in this repository covers the **code
only**. If you run your own instance, the obligations are yours:

- **TMDB** - metadata, artwork and cast/crew credits. Requires your own API key and carries
  an attribution requirement. This product uses the TMDB API but is not endorsed or
  certified by TMDB.
- **JustWatch** - streaming availability, reached via TMDB's provider data, with an
  attribution requirement.
- **IMDb** - ratings come from the official datasets, which are licensed for
  **personal and non-commercial use only**. No scraping.
- **Rotten Tomatoes**, **Seret** and the streaming services - scraped politely: one
  identifying user agent, `robots.txt` honoured, rate-limited, and no catalog is ever
  redistributed as a bulk download. The Israeli Film Archive is also where the director
  credits on its own films come from; each credit records the source that supplied it.

The API serves these credits from `GET /api/v1/meta` and the client displays them. **Do
not remove them.** If you intend to run this commercially, don't - the data licences above
do not permit it.

## Licence

[MIT](LICENSE) for the code, and everyone who has worked on it is credited in
[AUTHORS](AUTHORS). The data is not mine to license - see the section above.
