# Running the API on Azure

The API runs as a container in **Azure Container Apps**. Everything is described in
[`infra/main.bicep`](../infra/main.bicep) and deployed with [`infra/deploy.ps1`](../infra/deploy.ps1);
nothing is created by hand in the portal. After that, code merged to `main` deploys itself
([GitHub Actions](#deploying-code-changes)).

## What gets created (resource group `basketball-stats`, region North Europe)

| Resource | What it does |
| --- | --- |
| Container App `stats-api` | Runs the Docker image with an HTTPS address. Scales to zero when idle (the first request after a quiet spell waits a few seconds while it starts) and to at most one copy. |
| Container Apps environment `stats-env` | The space the app runs in; sends its logs to Log Analytics. |
| Container Registry `statsacr…` | Our Docker images, tagged with the git commit. No admin password. |
| Storage account `statsdata…` | Private blob containers: `data` with `sports_analytics.db` and the backtests' results (`projections/backtest.json`, `projections/player_backtest.json`), and `conversations` with one JSON file per `/agent` conversation (deleted after 30 days by a lifecycle rule). No public access, no storage keys: only Microsoft Entra sign-in. |
| Managed identity `stats-identity` | The app's own identity. It may pull images, read the database and write conversations, nothing else. |
| Managed identity `stats-github-deploy` | What GitHub Actions signs in as. It may push images and switch `stats-api` to a new one, nothing else: no storage, no secrets, no other resources. |
| Log Analytics `stats-logs` | The app's logs, kept 30 days, capped at 0.2 GB a day. |

At startup the app downloads the database from the blob container to its own disk
(`database/remote.py`), so SQLite reads a local file. It also downloads the two backtest files
into `data/projections/`, which the game page's track records read. Those are optional: if one
is missing, the app still starts and that track record is left out.

## Access

Every request except `/health` needs the header `X-API-Key: <SPORTS_API_KEY>`. The key is a
Container App secret; you keep a copy in `.env`. In `/docs`, click **Authorize** and paste it.

```powershell
$key = "<SPORTS_API_KEY from .env>"
Invoke-RestMethod https://<app address>/ask -Method Post -Headers @{"X-API-Key" = $key} `
    -ContentType "application/json" -Body '{"question": "Vezenkov points last 5 games"}'
```

## First deploy

1. Install the Azure CLI and sign in: `winget install Microsoft.AzureCLI`, then `az login`.
2. Add an app key to `.env`: 36 random bytes from Windows' secure random generator, written
   straight into the file without being shown:
   ```powershell
   $b = New-Object byte[] 36; [Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($b); Add-Content .env "SPORTS_API_KEY=$([Convert]::ToBase64String($b))"
   ```
3. Start Docker Desktop, then from the project root:
   ```powershell
   powershell -ExecutionPolicy Bypass -File infra\deploy.ps1
   ```
   It prints the app's address at the end. Run it again (with `-SkipDatabase` to keep the
   database already in Azure) after changing `infra/main.bicep` or a key in `.env`.
4. Give GitHub the deploy identity's ids, from the `infra` deployment's outputs:
   ```powershell
   $o = az deployment group show -g basketball-stats -n infra --query properties.outputs | ConvertFrom-Json
   gh secret set AZURE_CLIENT_ID --body $o.deployClientId.value
   gh secret set AZURE_TENANT_ID --body $o.tenantId.value
   gh secret set AZURE_SUBSCRIPTION_ID --body $o.subscriptionId.value
   ```

## Deploying code changes

Merging app code to `main` deploys it: [`.github/workflows/deploy.yml`](../.github/workflows/deploy.yml)
runs the tests, builds the image (tagged with the commit), pushes it to the registry, switches
the app to it and waits until the new revision is ready and `/health` answers. The old copy keeps
answering until then. A docs-only merge doesn't deploy; the **Run workflow** button on the
Actions tab deploys `main` by hand.

GitHub signs in with OpenID Connect, so no password or key is stored in GitHub:

- Each run asks GitHub for a short-lived signed token naming the repository and branch.
- Azure trusts that token only from this repository's `main` branch (the `github-main` federated
  credential on `stats-github-deploy`), so pull requests, forks and other repositories can't
  deploy.
- The three `AZURE_*` repository secrets are identifiers, not passwords; they're secrets only to
  keep them out of the public logs.
- The workflow never sees the app's OpenAI key or API key: the app keeps the ones it has.
  New keys still go through `deploy.ps1`.

## Keeping the data current

The daily update (`ingestion/daily_update.py`, 16:45 on the work PC; no updates run between 07:00 and 16:30) ends by sending the
database to Azure when the data changed (`ingestion/azure_upload.py`):

1. It takes a SQLite snapshot of the database, builds the compact copy (`database/compact.py`: the
   same answers in a third of the size), checks it and uploads it over the blob. The first compact
   upload is made by hand (below); until then the scheduled jobs upload nothing.
   The NBA's database (`data/nba.db`) goes up the same way as `nba.db`, also after a first upload by hand. The app
   loads it if it can; without it the site shows the European leagues only.
2. It uploads each backtest file in `data/projections/` that changed since the last upload, so a
   rerun backtest (`python -m eval.backtest_projections`, `python -m eval.backtest_player_projections`)
   reaches the site with the next upload, even on a day with no new games. Nothing else in
   `data/` is ever uploaded (the odds above all).
3. It restarts the app's revision: Azure starts a new copy, which downloads the new file, while
   the old copy keeps answering until it's ready (about a minute). If the app is asleep, it skips
   the restart: the app loads the new file when it wakes.

It signs in as the `az login` account on the PC, so no key is stored. It runs only on a PC
whose `.env` has both settings below; tests, CI and other PCs never upload.

```
SPORTS_UPLOAD_BLOB_URL=https://<storage account>.blob.core.windows.net/data/sports_analytics.db
SPORTS_AZURE_APP_ID=/subscriptions/<id>/resourceGroups/basketball-stats/providers/Microsoft.App/containerapps/stats-api
```

`data/azure-upload.json` records what was last uploaded. A day with no new data uploads
nothing, and a failed upload is retried the next day (each file on its own). When Azure wasn't updated, the task
ends with exit code 3 and the error is in `data/logs/update-<date>.log`. If the error asks you to
sign in, run `az login` again: the sign-in lapses after a long time unused. To upload by
hand: `python -m ingestion.azure_upload` (add `--force` to upload even with no new data).

## Cost

New accounts get the registry (Standard) free for 12 months, and Container Apps has a monthly
free allowance (180,000 vCPU-seconds, 2 million requests) that an idle-most-of-the-day app stays
within. Storage and logs cost cents. A budget alert in Cost Management warns by email.

## Removing everything

```powershell
az group delete --name basketball-stats
```
deletes every resource above (and stops all costs). Running `deploy.ps1` again recreates them.
