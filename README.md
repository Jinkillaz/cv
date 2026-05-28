# Daily Anime-Inspired Chibi Sticker Pipeline

This repository contains an automation process for generating a daily batch of **original, anime-inspired chibi sticker artwork** based on the top 20 currently airing anime trends, emailing numbered proofs for human review, and uploading only approved numbers to Etsy.

> Commercial listings should avoid copying protected characters, logos, titles, or exact trade dress. The default prompts intentionally generate original chibi mascots inspired by high-level themes instead of reproducing existing anime characters.

## Workflow

1. At **midnight Eastern Time** every day, the scheduler runs `python -m sticker_pipeline run-daily`.
2. The pipeline queries AniList for the top 20 currently airing anime.
3. It generates one original transparent-background chibi sticker image per anime trend.
4. It sends an email to `subconsciousthought@gmail.com` with numbered attachments.
5. A human replies to that email with approved numbers, for example:

   ```text
   APPROVED: 1, 4, 8, 12-15
   ```

6. The approval poller runs `python -m sticker_pipeline process-approvals`, reads matching replies, and uploads only approved images as draft Etsy listings.

## Configuration

Copy `.env.example` to `.env` and fill in the required credentials. The scripts read environment variables directly, so you can also provide these values through your deployment platform's secret manager.

| Variable | Purpose |
| --- | --- |
| `OPENAI_API_KEY` | Image generation API key. |
| `IMAGE_MODEL` | Image model; defaults to `gpt-image-1.5`. |
| `VERIFY_EMAIL_TO` | Human verification recipient; defaults to `subconsciousthought@gmail.com`. |
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `SMTP_FROM` | Outbound email settings. |
| `IMAP_HOST`, `IMAP_PORT`, `IMAP_USERNAME`, `IMAP_PASSWORD` | Inbox polling settings for approval replies. |
| `ETSY_API_KEY`, `ETSY_ACCESS_TOKEN`, `ETSY_SHOP_ID` | Etsy Open API v3 credentials. |
| `ETSY_TAXONOMY_ID`, `ETSY_SHIPPING_PROFILE_ID`, `ETSY_RETURN_POLICY_ID` | Required Etsy listing metadata for physical sticker drafts. |
| `ETSY_PRICE`, `ETSY_QUANTITY`, `ETSY_WHO_MADE`, `ETSY_WHEN_MADE` | Listing defaults. |

## Run locally

Install dependencies:

```bash
python -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
```

Create a dry-run batch without calling OpenAI, email, or Etsy:

```bash
python -m sticker_pipeline run-daily --dry-run --no-email
```

Poll for approvals and print what would upload:

```bash
python -m sticker_pipeline process-approvals --dry-run
```

## Scheduling at midnight Eastern Time

### Cron

Install the sample crontab from `deploy/cron.example` on the host that has your `.env` file and network access:

```bash
crontab deploy/cron.example
```

### systemd

Alternatively, copy the unit files in `deploy/systemd/` to `/etc/systemd/system/`, update paths/environment file locations, then enable the timers:

```bash
sudo systemctl enable --now sticker-pipeline-daily.timer
sudo systemctl enable --now sticker-pipeline-approvals.timer
```

## Approval reply format

The approval parser accepts any of these formats:

```text
APPROVED: 1, 2, 7
Approved numbers: 3-5, 9
all
none
```

The email subject includes a run id like `[sticker-run:2026-05-28]`; keep that subject in the reply so the poller can match approvals to the correct batch.
