from __future__ import annotations

import argparse
import base64
import email
import imaplib
import json
import os
import re
import smtplib
import ssl
import textwrap
from dataclasses import asdict, dataclass
from datetime import datetime
from email.message import EmailMessage
from pathlib import Path
from typing import Iterable
from zoneinfo import ZoneInfo

import urllib.error
import urllib.request


EASTERN = ZoneInfo("America/New_York")
RUNS_DIR = Path("runs")
ANILIST_URL = "https://graphql.anilist.co"
ETSY_BASE_URL = "https://api.etsy.com/v3/application"
DEFAULT_VERIFY_EMAIL = "subconsciousthought@gmail.com"


@dataclass
class AnimeTrend:
    rank: int
    title: str
    genres: list[str]
    description: str


@dataclass
class StickerItem:
    number: int
    anime_title: str
    prompt: str
    image_path: str
    etsy_listing_id: str | None = None


@dataclass
class RunManifest:
    run_id: str
    created_at: str
    items: list[StickerItem]
    status: str = "generated"
    approved_numbers: list[int] | None = None


def env(name: str, default: str | None = None, required: bool = False) -> str:
    value = os.getenv(name, default)
    if required and not value:
        raise RuntimeError(f"Missing required environment variable: {name}")
    return value or ""


def top_airing_anime(limit: int = 20) -> list[AnimeTrend]:
    query = """
    query ($page: Int, $perPage: Int) {
      Page(page: $page, perPage: $perPage) {
        media(type: ANIME, status: RELEASING, sort: POPULARITY_DESC) {
          title { english romaji }
          genres
          description(asHtml: false)
        }
      }
    }
    """
    request = urllib.request.Request(
        ANILIST_URL,
        data=json.dumps({"query": query, "variables": {"page": 1, "perPage": limit}}).encode("utf-8"),
        headers={"Content-Type": "application/json", "Accept": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        payload = json.loads(response.read().decode("utf-8"))
    media = payload["data"]["Page"]["media"]
    trends: list[AnimeTrend] = []
    for idx, item in enumerate(media, start=1):
        title = item["title"].get("english") or item["title"].get("romaji") or f"Anime {idx}"
        description = re.sub(r"<[^>]+>", "", item.get("description") or "")
        trends.append(
            AnimeTrend(
                rank=idx,
                title=title,
                genres=item.get("genres") or [],
                description=description[:500],
            )
        )
    return trends


def sample_trends(limit: int) -> list[AnimeTrend]:
    seeds = [
        ("Airing Fantasy Adventure", ["Fantasy", "Adventure"]),
        ("Airing School Comedy", ["Comedy", "Slice of Life"]),
        ("Airing Space Action", ["Action", "Sci-Fi"]),
        ("Airing Magical Mystery", ["Mystery", "Supernatural"]),
        ("Airing Cozy Romance", ["Romance", "Drama"]),
    ]
    trends: list[AnimeTrend] = []
    for idx in range(1, limit + 1):
        title, genres = seeds[(idx - 1) % len(seeds)]
        trends.append(AnimeTrend(idx, f"{title} #{idx}", genres, "Dry-run sample trend used when live anime lookup is unavailable."))
    return trends


def make_prompt(trend: AnimeTrend) -> str:
    genre_text = ", ".join(trend.genres[:4]) or "adventure"
    return textwrap.dedent(
        f"""
        Create a commercially safe, original chibi anime-style sticker mascot inspired only by broad themes from a currently trending anime.
        Trend reference title for internal context: {trend.title}.
        Genres/themes: {genre_text}.
        Do not depict, imitate, name, or include any existing copyrighted character, logo, uniform, emblem, title text, or exact scene.
        Make a unique cute character with oversized head, expressive eyes, dynamic pose, clean bold sticker outline, transparent background,
        high detail, cheerful collectible sticker aesthetic, no words, no watermark.
        """
    ).strip()


def placeholder_png(path: Path, label: str) -> None:
    # A tiny valid transparent PNG; the manifest/email carries the identifying label in dry-runs.
    png_b64 = (
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAAEklEQVR4nGNgYGD4z8DAwMgABQIA"
        "AeIhvDMAAAAASUVORK5CYII="
    )
    path.write_bytes(base64.b64decode(png_b64))
    path.with_suffix(".txt").write_text(label + "\n", encoding="utf-8")


def generate_image(prompt: str, output_path: Path, dry_run: bool) -> None:
    if dry_run:
        placeholder_png(output_path, prompt)
        return

    from openai import OpenAI

    client = OpenAI(api_key=env("OPENAI_API_KEY", required=True))
    result = client.images.generate(
        model=env("IMAGE_MODEL", "gpt-image-1.5"),
        prompt=prompt,
        size=env("IMAGE_SIZE", "1024x1024"),
        background="transparent",
    )
    image_b64 = result.data[0].b64_json
    if not image_b64:
        raise RuntimeError("Image API response did not include base64 image data")
    output_path.write_bytes(base64.b64decode(image_b64))


def write_manifest(run_dir: Path, manifest: RunManifest) -> None:
    payload = asdict(manifest)
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "manifest.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")


def read_manifest(run_dir: Path) -> RunManifest:
    data = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
    return RunManifest(
        run_id=data["run_id"],
        created_at=data["created_at"],
        status=data.get("status", "generated"),
        approved_numbers=data.get("approved_numbers"),
        items=[StickerItem(**item) for item in data["items"]],
    )


def send_verification_email(manifest: RunManifest, run_dir: Path) -> None:
    verify_to = env("VERIFY_EMAIL_TO", DEFAULT_VERIFY_EMAIL)
    subject = f"Daily chibi sticker approvals [sticker-run:{manifest.run_id}]"
    body_lines = [
        "Please review the attached numbered sticker proofs.",
        "Reply to this email with approved numbers, for example: APPROVED: 1, 4, 8-10",
        "Reply with NONE if no images are approved, or ALL if every image is approved.",
        "",
        "Batch:",
    ]
    for item in manifest.items:
        body_lines.append(f"{item.number}. {item.anime_title}")

    message = EmailMessage()
    message["From"] = env("SMTP_FROM", env("SMTP_USERNAME", required=True))
    message["To"] = verify_to
    message["Subject"] = subject
    message.set_content("\n".join(body_lines))

    for item in manifest.items:
        image_path = run_dir / item.image_path
        message.add_attachment(
            image_path.read_bytes(),
            maintype="image",
            subtype="png",
            filename=f"{item.number:02d}_{slugify(item.anime_title)}.png",
        )

    with smtplib.SMTP(env("SMTP_HOST", required=True), int(env("SMTP_PORT", "587"))) as smtp:
        smtp.starttls(context=ssl.create_default_context())
        smtp.login(env("SMTP_USERNAME", required=True), env("SMTP_PASSWORD", required=True))
        smtp.send_message(message)


def parse_approved_numbers(text: str, max_number: int) -> list[int]:
    lowered = text.lower()
    if re.search(r"\bnone\b", lowered):
        return []
    if re.search(r"\ball\b", lowered):
        return list(range(1, max_number + 1))

    match = re.search(r"approved(?:\s+numbers)?\s*:\s*([^\n\r]+)", text, flags=re.IGNORECASE)
    source = match.group(1) if match else text
    approved: set[int] = set()
    for token in re.findall(r"\d+\s*-\s*\d+|\d+", source):
        if "-" in token:
            start, end = [int(part.strip()) for part in token.split("-", 1)]
            approved.update(range(min(start, end), max(start, end) + 1))
        else:
            approved.add(int(token))
    return sorted(number for number in approved if 1 <= number <= max_number)


def message_text(msg: email.message.Message) -> str:
    chunks: list[str] = []
    if msg.is_multipart():
        for part in msg.walk():
            if part.get_content_type() == "text/plain":
                payload = part.get_payload(decode=True) or b""
                chunks.append(payload.decode(part.get_content_charset() or "utf-8", errors="replace"))
    else:
        payload = msg.get_payload(decode=True) or b""
        chunks.append(payload.decode(msg.get_content_charset() or "utf-8", errors="replace"))
    return "\n".join(chunks)


def poll_approval_email(run_id: str, max_number: int) -> list[int] | None:
    mailbox = imaplib.IMAP4_SSL(env("IMAP_HOST", required=True), int(env("IMAP_PORT", "993")))
    try:
        mailbox.login(env("IMAP_USERNAME", required=True), env("IMAP_PASSWORD", required=True))
        mailbox.select("INBOX")
        _status, data = mailbox.search(None, "UNSEEN", f'SUBJECT "sticker-run:{run_id}"')
        ids = data[0].split()
        for msg_id in reversed(ids):
            _status, msg_data = mailbox.fetch(msg_id, "(RFC822)")
            raw = msg_data[0][1]
            msg = email.message_from_bytes(raw)
            approved = parse_approved_numbers(message_text(msg), max_number)
            mailbox.store(msg_id, "+FLAGS", "\\Seen")
            return approved
    finally:
        try:
            mailbox.logout()
        except Exception:
            pass
    return None


def etsy_headers() -> dict[str, str]:
    return {
        "x-api-key": env("ETSY_API_KEY", required=True),
        "Authorization": f"Bearer {env('ETSY_ACCESS_TOKEN', required=True)}",
    }


def upload_to_etsy(item: StickerItem, run_dir: Path, dry_run: bool) -> str:
    if dry_run:
        return f"dry-run-{item.number}"

    listing_payload = {
        "quantity": int(env("ETSY_QUANTITY", "25")),
        "title": f"Original Chibi Anime-Inspired Sticker #{item.number}",
        "description": (
            "Original chibi anime-inspired sticker artwork. This design is an original mascot "
            "and does not depict official characters, logos, or franchise artwork."
        ),
        "price": float(env("ETSY_PRICE", "4.99")),
        "who_made": env("ETSY_WHO_MADE", "i_did"),
        "when_made": env("ETSY_WHEN_MADE", "made_to_order"),
        "taxonomy_id": int(env("ETSY_TAXONOMY_ID", required=True)),
        "shipping_profile_id": int(env("ETSY_SHIPPING_PROFILE_ID", required=True)),
        "return_policy_id": int(env("ETSY_RETURN_POLICY_ID", required=True)),
    }
    create_url = f"{ETSY_BASE_URL}/shops/{env('ETSY_SHOP_ID', required=True)}/listings"
    import requests

    create_response = requests.post(create_url, headers=etsy_headers(), data=listing_payload, timeout=30)
    create_response.raise_for_status()
    listing_id = str(create_response.json()["listing_id"])

    image_url = f"{ETSY_BASE_URL}/shops/{env('ETSY_SHOP_ID', required=True)}/listings/{listing_id}/images"
    with (run_dir / item.image_path).open("rb") as handle:
        image_response = requests.post(
            image_url,
            headers=etsy_headers(),
            files={"image": (Path(item.image_path).name, handle, "image/png")},
            timeout=60,
        )
    image_response.raise_for_status()
    return listing_id


def slugify(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")[:60] or "sticker"


def run_daily(args: argparse.Namespace) -> None:
    now = datetime.now(EASTERN)
    run_id = args.run_id or now.strftime("%Y-%m-%d")
    run_dir = RUNS_DIR / run_id
    images_dir = run_dir / "images"
    images_dir.mkdir(parents=True, exist_ok=True)

    try:
        trends = top_airing_anime(limit=args.limit)
    except urllib.error.URLError:
        if not args.dry_run:
            raise
        trends = sample_trends(args.limit)
    items: list[StickerItem] = []
    for trend in trends:
        prompt = make_prompt(trend)
        image_name = f"{trend.rank:02d}_{slugify(trend.title)}.png"
        relative_path = str(Path("images") / image_name)
        generate_image(prompt, run_dir / relative_path, dry_run=args.dry_run)
        items.append(StickerItem(trend.rank, trend.title, prompt, relative_path))

    manifest = RunManifest(run_id=run_id, created_at=now.isoformat(), items=items)
    write_manifest(run_dir, manifest)
    if not args.no_email:
        send_verification_email(manifest, run_dir)
        manifest.status = "emailed_for_verification"
        write_manifest(run_dir, manifest)
    print(f"Created run {run_id} with {len(items)} image(s) at {run_dir}")


def latest_run_dir() -> Path:
    runs = sorted(path for path in RUNS_DIR.glob("*") if (path / "manifest.json").exists())
    if not runs:
        raise RuntimeError("No generated runs found")
    return runs[-1]


def process_approvals(args: argparse.Namespace) -> None:
    run_dir = RUNS_DIR / args.run_id if args.run_id else latest_run_dir()
    manifest = read_manifest(run_dir)
    approved = parse_approved_numbers(args.approved, len(manifest.items)) if args.approved else poll_approval_email(manifest.run_id, len(manifest.items))
    if approved is None:
        print(f"No approval reply found for run {manifest.run_id}")
        return

    manifest.approved_numbers = approved
    for item in manifest.items:
        if item.number in approved:
            item.etsy_listing_id = upload_to_etsy(item, run_dir, dry_run=args.dry_run)
    manifest.status = "uploaded_to_etsy" if approved else "no_images_approved"
    write_manifest(run_dir, manifest)
    print(f"Run {manifest.run_id}: approved {approved}; uploaded {len(approved)} listing(s)")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Daily anime-inspired chibi sticker pipeline")
    subparsers = parser.add_subparsers(required=True)

    daily = subparsers.add_parser("run-daily", help="Generate images and email numbered proofs")
    daily.add_argument("--limit", type=int, default=20)
    daily.add_argument("--run-id")
    daily.add_argument("--dry-run", action="store_true")
    daily.add_argument("--no-email", action="store_true")
    daily.set_defaults(func=run_daily)

    approvals = subparsers.add_parser("process-approvals", help="Read approval reply and upload approved images to Etsy")
    approvals.add_argument("--run-id")
    approvals.add_argument("--approved", help="Manual approval text, e.g. 'APPROVED: 1,3-5'")
    approvals.add_argument("--dry-run", action="store_true")
    approvals.set_defaults(func=process_approvals)
    return parser


def main(argv: Iterable[str] | None = None) -> None:
    try:
        from dotenv import load_dotenv
    except ModuleNotFoundError:
        load_dotenv = None
    if load_dotenv:
        load_dotenv()
    parser = build_parser()
    args = parser.parse_args(argv)
    args.func(args)
