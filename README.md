# Git Wrapped

A year-in-review poster built from your real GitHub commits, including private and org repos.

It makes two 1080x1920 cards, ready to post:

- **My Year**: total commits, longest streak, best month, best day, repo count, languages, top repo, a daily heatmap and your peak hour
- **Top Repos**: your 8 busiest repos with commit counts, main language and active days

| My Year | Top Repos |
| --- | --- |
| ![My Year card](docs/demo/wrapped-dark.png) | ![Top Repos card](docs/demo/wrapped-light-repos.png) |

*Examples above use made-up sample data.*

## What you need

- [GitHub CLI](https://cli.github.com), signed in with `gh auth login`
- Python 3.9 or newer (no packages to install)
- Google Chrome or Chromium, only for the PNG exports

## Run it

```bash
git clone https://github.com/joshsorenson/git-wrapped.git
cd git-wrapped
python3 wrapped.py
```

Results land in `out/`:

- `wrapped.html` with both cards and a Light/Dark/System toggle
- `wrapped-dark.png`, `wrapped-light.png` for the My Year card
- `wrapped-dark-repos.png`, `wrapped-light-repos.png` for the Top Repos card

It takes about a minute for a couple hundred repos.

## Options

| Flag | What it does | Default |
| --- | --- | --- |
| `--from YYYY-MM-DD` | Start date | 365 days before `--to` |
| `--to YYYY-MM-DD` | End date | Today |
| `--tz America/Chicago` | Time zone for days and hours | Your system zone |
| `--owners me,my-org` | Users and orgs to scan | You plus every org you belong to |
| `--user someone` | Make a card for another login | The account `gh` is signed in as |
| `--top 8` | Repos on the Top Repos card | 8 |
| `--forks` | Include forked repos | Off |
| `--show-private` | Show private repo and org names on the cards | Off (they show as "Private repo") |
| `--out folder` | Where files go | `./out` |
| `--no-png` | Skip the PNGs | Off |
| `--json` | Also save `stats.json` | Off |
| `--demo` | Render sample data, no GitHub needed | Off |

Calendar year example:

```bash
python3 wrapped.py --from 2026-01-01 --to 2026-12-31
```

## How it counts

- **Commits** are commits authored by you on each repo's default branch, found with the GitHub commits API. Work that only lives on other branches is not counted.
- **Repos scanned** are every repo owned by you and your orgs that was pushed to in the window, plus outside repos GitHub lists as your contributions.
- **Each commit counts once.** When a repo was created with another repo's history copied in, the same commit shows up in both. It's kept in the older repo and the copy is dropped.
- **Days and hours** use your time zone, so a late-night commit lands on the right day.
- **Languages** take each repo's language mix and weight it by how many of your commits are in that repo.
- **Streak** is the longest run of days in a row with at least one commit.

The numbers will differ from the green squares on your GitHub profile. That graph also counts PRs, issues and reviews.

## Privacy

Everything runs on your machine through your own `gh` login. Nothing is sent anywhere else.

Private repos still count toward every number, but their names show as "Private repo" and your org names stay off the page. Add `--show-private` to put the real names on the cards, and check the Top Repos card before you post it.

## License

MIT
