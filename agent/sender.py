"""Sends a finished product-update email through Gmail SMTP.

A run's email.html is a draft for a person to review. For sending it is changed a little:
- the draft header (the From/To/Subject preview) is removed,
- {{first_name}} is filled in,
- the GIFs are embedded inline (multipart/related, cid: references), so they show in the email,
  or, with --asset-base-url, linked from a hosted copy instead,
- videos: the MP4s are attached if they're small enough together, with one line before the
  sign-off saying so (instead of a line under every feature). With --asset-base-url they're
  not attached; each feature keeps a "Watch with voice-over" link to the hosted copy. If
  they're too large to attach, there are no video lines at all.
A plain-text version, made from the same HTML, goes along with it.
"""

import html
import re
import smtplib
import ssl
import time
from email.message import EmailMessage, MIMEPart
from email.utils import formataddr, formatdate, make_msgid
from html.parser import HTMLParser
from pathlib import Path

from . import config

SMTP_HOST = "smtp.gmail.com"
SSL_PORT = 465
STARTTLS_PORT = 587  # fallback when port 465 can't be reached
# Seconds. Python applies a socket timeout to the whole upload of the message (one sendall
# call), not to each packet, so this must cover sending all ~10 MB on a slow connection.
SMTP_TIMEOUT = 120
FROM_NAME = "Quiz App Product Updates"
DEFAULT_NAME = "there"  # "Hi there," when no first name is given
MAX_MP4_BYTES = 15 * 1024 * 1024  # all MP4s together; over this they're left out
GMAIL_MAX_BYTES = 25 * 1024 * 1024  # Gmail refuses bigger messages (size after encoding)

EMAIL_RE = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")
TITLE_RE = re.compile(r"<title>(.*?)</title>", re.DOTALL)
DRAFT_HEADER_RE = re.compile(r"\s*<!-- Draft header.*?(?=\s*<!-- Email body)", re.DOTALL)
GIF_RE = re.compile(r'(<img\b[^>]*\bsrc=")([^"]+\.gif)(")')
IMG_SRC_RE = re.compile(r'<img\b[^>]*\bsrc="([^"]*)"')
LINK_HREF_RE = re.compile(r'<a\b[^>]*\bhref="([^"]*)"')
VIDEOS_NOTE = "🎬 Want the full walkthrough? Narrated videos of each feature are attached below."
MP4_LINK_RE = re.compile(r'<p([^>]*)>\s*<a href="([^"]+\.mp4)"[^>]*>(.*?)</a>\s*</p>', re.DOTALL)
PREHEADER_RE = re.compile(r'<div style="display:none.*?</div>', re.DOTALL)


def check_ready(recipient):
    """Fail early (before a long pipeline run) if sending can't work."""
    if not EMAIL_RE.fullmatch(recipient or ""):
        raise RuntimeError(f"Not an email address: {recipient!r}")
    missing = [key for key in ("SMTP_USER", "SMTP_APP_PASSWORD") if not getattr(config, key)]
    if missing:
        raise RuntimeError(f"{' and '.join(missing)} missing from .env (needed for sending).")


def read_draft(folder):
    """The draft's HTML without the draft header, and its subject."""
    path = Path(folder) / "email.html"
    if not path.exists():
        raise RuntimeError(f"{path} not found. Give a run's output folder, e.g. out/v1.2.")
    page = path.read_text(encoding="utf-8")
    title = TITLE_RE.search(page)
    subject = html.unescape(title.group(1)).strip() if title else ""
    if not subject:
        raise RuntimeError(f"{path} has no subject (<title>).")
    page, found = DRAFT_HEADER_RE.subn("", page)
    if found != 1:
        raise RuntimeError(f"Couldn't find the draft header in {path}.")
    return page, subject


def add_before_signoff(page, text):
    """Insert a paragraph just before the sign-off: the last paragraph before the footer."""
    footer = page.find("<!-- Footer")
    signoff = page.rfind("<p", 0, footer) if footer != -1 else -1
    if signoff == -1:
        raise RuntimeError("Couldn't find the sign-off in the email.")
    paragraph = (f'<p style="margin:36px 0 0; font-size:15px; line-height:24px; color:#374151;">'
                 f'{html.escape(text)}</p>\n              ')
    return page[:signoff] + paragraph + page[signoff:]


class _TextMaker(HTMLParser):
    BLOCKS = {"p", "h1", "h2", "h3", "div", "table", "tr", "li"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.href = None

    def handle_starttag(self, tag, attrs):
        if tag == "br":
            self.parts.append("\n")
        elif tag in self.BLOCKS:
            self.parts.append("\n\n")
        elif tag == "a":
            self.href = dict(attrs).get("href")

    def handle_endtag(self, tag):
        if tag in self.BLOCKS:
            self.parts.append("\n\n")
        elif tag == "a":
            if self.href and self.href.startswith(("http://", "https://")):
                self.parts.append(f": {self.href}")  # plain text can't click, so show where it goes
            self.href = None

    def handle_data(self, data):
        self.parts.append(re.sub(r"\s+", " ", data))


def html_to_text(page):
    """Plain-text version of the email: the visible text, one block per paragraph."""
    body = PREHEADER_RE.sub("", page.split("</head>", 1)[-1])
    maker = _TextMaker()
    maker.feed(body)
    maker.close()
    lines = [line.strip() for line in "".join(maker.parts).splitlines()]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip() + "\n"


def build_message(folder, recipient, name=None, asset_base_url=None):
    """Build the email for one recipient. Returns (message, details). Nothing is sent.

    asset_base_url: link the GIFs as <asset_base_url>/<file>.gif instead of embedding them, and
    each feature's video as <asset_base_url>/<file>.mp4 instead of attaching it.
    """
    folder = Path(folder)
    check_ready(recipient)
    page, subject = read_draft(folder)
    name = (name or "").strip() or DEFAULT_NAME
    page = page.replace("{{first_name}}", html.escape(name))

    if asset_base_url and not re.match(r"https?://", asset_base_url):
        raise RuntimeError(f"--asset-base-url must start with https:// or http://, got {asset_base_url!r}")

    # MP4s, one of three ways:
    # - hosted (--asset-base-url): a "Watch with voice-over" link under each GIF, nothing attached
    # - attached (under 15 MB together): no line per feature, one note before the sign-off
    # - skipped (too large): no video lines at all
    mp4s = [folder / m.group(2) for m in MP4_LINK_RE.finditer(page)]
    for path in mp4s:
        if not path.exists():
            raise RuntimeError(f"{path} is missing.")
    mp4_bytes = sum(path.stat().st_size for path in mp4s)
    if not mp4s:
        mp4_mode = None
    elif asset_base_url:
        mp4_mode = "hosted"
    elif mp4_bytes < MAX_MP4_BYTES:
        mp4_mode = "attached"
    else:
        mp4_mode = "skipped"

    def mp4_line(m):
        if mp4_mode != "hosted":
            return ""
        url = html.escape(f"{asset_base_url.rstrip('/')}/{Path(m.group(2)).name}", quote=True)
        return m.group(0).replace(f'href="{m.group(2)}"', f'href="{url}"', 1)

    page = MP4_LINK_RE.sub(mp4_line, page)
    if mp4_mode == "attached":
        page = add_before_signoff(page, VIDEOS_NOTE)

    # GIFs: embedded and referenced by Content-ID (cid:name@quizapp), or linked from a hosted URL.
    gifs = {}  # src in the draft -> content id (embedded) or URL (hosted)

    def gif_src(m):
        src = m.group(2)
        if src not in gifs:
            if not (folder / src).exists():
                raise RuntimeError(f"{folder / src} is missing.")
            if asset_base_url:
                gifs[src] = f"{asset_base_url.rstrip('/')}/{Path(src).name}"
            else:
                cid = f"{re.sub(r'[^A-Za-z0-9._-]', '-', Path(src).stem)}@quizapp"
                while cid in gifs.values():  # two GIFs with the same name in different folders
                    cid = "x" + cid
                gifs[src] = cid
        return f"{m.group(1)}{gifs[src] if asset_base_url else 'cid:' + gifs[src]}{m.group(3)}"

    page = GIF_RE.sub(gif_src, page)

    # Every <img> must now point at an embedded part or a full URL: a relative media/ path
    # would show as an empty box in the inbox.
    img_srcs = IMG_SRC_RE.findall(page)
    embedded = set() if asset_base_url else set(gifs.values())
    for src in img_srcs:
        if src.startswith("cid:") and src[4:] in embedded:
            continue
        if asset_base_url and src.startswith(asset_base_url.rstrip("/") + "/"):
            continue
        raise RuntimeError(f"<img src=\"{src}\"> was not rewritten to an embedded or hosted image.")
    mp4_links = [href for href in LINK_HREF_RE.findall(page) if href.endswith(".mp4")]
    for href in LINK_HREF_RE.findall(page):
        if href != "#" and not re.match(r"(https?|mailto):", href):
            raise RuntimeError(f"<a href=\"{href}\"> points at a local file, which won't open from an email.")

    # MIME layout (what Outlook sends, and Gmail shows inline):
    # multipart/mixed
    #   multipart/related; type="multipart/alternative"
    #     multipart/alternative: text/plain, text/html
    #     image/gif (Content-ID <name@quizapp>), one per GIF
    #   video/mp4 attachments
    alternative = MIMEPart()
    alternative.set_content(html_to_text(page))
    alternative.add_alternative(page, subtype="html")
    body = alternative
    if not asset_base_url:
        body = MIMEPart()
        body.make_related()
        body.set_param("type", "multipart/alternative")
        body.attach(alternative)
        for src, cid in gifs.items():
            body.add_related((folder / src).read_bytes(), maintype="image", subtype="gif",
                             cid=f"<{cid}>", filename=Path(src).name, disposition="inline",
                             headers=[f"X-Attachment-Id: {cid}"])  # Gmail adds this to its own inline images

    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = formataddr((FROM_NAME, config.SMTP_USER))
    msg["To"] = recipient
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = make_msgid(domain=config.SMTP_USER.split("@")[-1])
    msg["MIME-Version"] = "1.0"
    msg.make_mixed()
    msg.attach(body)
    if mp4_mode == "attached":
        for path in mp4s:
            video = MIMEPart()
            video.set_content(path.read_bytes(), maintype="video", subtype="mp4",
                              filename=path.name, disposition="attachment")
            msg.attach(video)

    size = len(msg.as_bytes())
    if size > GMAIL_MAX_BYTES:
        raise RuntimeError(f"The email would be {size / 1e6:.1f} MB; Gmail's limit is 25 MB.")
    return msg, {
        "subject": subject,
        "recipient": recipient,
        "name": name,
        "gifs": len(gifs),
        "gifs_hosted": bool(asset_base_url),
        "img_srcs": img_srcs,
        "mp4s": len(mp4s),
        "mp4_bytes": mp4_bytes,
        "mp4_mode": mp4_mode,
        "mp4_links": mp4_links,
        "bytes": size,
    }


def describe(details):
    print(f"  Subject: {details['subject']}")
    print(f"  To:      {details['recipient']} (greeting: Hi {details['name']},)")
    print(f"  GIFs:    {details['gifs']} {'linked from the hosted URL' if details['gifs_hosted'] else 'embedded inline'}")
    print("  <img> src values in the HTML:")
    for src in details["img_srcs"]:
        print(f"    {src}")
    mode = details["mp4_mode"]
    if mode == "attached":
        print(f"  MP4s:    {details['mp4s']} attached ({details['mp4_bytes'] / 1e6:.1f} MB); "
              "one line before the sign-off points to them")
    elif mode == "hosted":
        print(f"  MP4s:    not attached; a link under each GIF:")
        for href in details["mp4_links"]:
            print(f"    {href}")
    elif mode == "skipped":
        print(f"  MP4s:    left out, {details['mp4_bytes'] / 1e6:.1f} MB together is over "
              f"{MAX_MP4_BYTES // (1024 * 1024)} MB (no video lines)")
    print(f"  Size:    {details['bytes'] / 1e6:.1f} MB")


def shown(folder):
    """The folder as the user would type it: relative to the repo when it's inside."""
    path = Path(folder).resolve()
    return path.relative_to(config.ROOT).as_posix() if path.is_relative_to(config.ROOT) else path.as_posix()


def describe_error(error, secrets=()):
    """'Type: message' for an error and everything that caused it, with any secret masked.

    smtplib reports a failed upload as "Server not connected" and keeps the real socket error
    (a timeout, a reset connection...) only as the exception's context, so walk the chain.
    """
    parts, seen = [], set()
    while error is not None and id(error) not in seen:
        seen.add(id(error))
        parts.append(f"{type(error).__name__}: {error}" if str(error) else type(error).__name__)
        error = error.__cause__ or error.__context__
    text = "; caused by ".join(parts)
    for secret in secrets:
        if secret:
            text = text.replace(secret, "********")
    return text


def connect(context):
    """Open a connection to Gmail: SSL on port 465, or port 587 + STARTTLS if 465 can't be reached.

    Returns (client, needs_starttls). Only connecting falls back: once a message is being sent,
    nothing is retried, so it can never be sent twice.
    """
    print(f"  Connecting to {SMTP_HOST}:{SSL_PORT} (SSL)...")
    try:
        return smtplib.SMTP_SSL(SMTP_HOST, SSL_PORT, timeout=SMTP_TIMEOUT, context=context), False
    except OSError as e:
        print(f"  Couldn't connect on port {SSL_PORT}: {describe_error(e)}")
        print(f"  Trying {SMTP_HOST}:{STARTTLS_PORT} with STARTTLS...")
        return smtplib.SMTP(SMTP_HOST, STARTTLS_PORT, timeout=SMTP_TIMEOUT), True


def send(folder, recipient, name=None, asset_base_url=None):
    """Build the email from `folder` and send it to one recipient through Gmail."""
    msg, details = build_message(folder, recipient, name, asset_base_url)
    print(f"Sending {shown(folder)}/email.html")
    describe(details)
    password = config.SMTP_APP_PASSWORD.replace(" ", "")  # Google shows App Passwords in groups of 4
    secrets = (config.SMTP_APP_PASSWORD, password)
    megabytes = details["bytes"] / 1e6
    context = ssl.create_default_context()
    stage, started = "connecting", time.monotonic()
    try:
        client, needs_starttls = connect(context)
        with client as s:  # log in and send in this one session; leaving the block sends QUIT
            if needs_starttls:
                stage = "starting TLS"
                s.starttls(context=context)
            stage = "logging in"
            s.login(config.SMTP_USER, password)
            stage = f"uploading the message ({megabytes:.1f} MB)"
            print(f"  Logged in. Uploading {megabytes:.1f} MB (time limit {SMTP_TIMEOUT} s)...")
            s.send_message(msg)
    except smtplib.SMTPAuthenticationError as e:
        raise RuntimeError(f"Gmail didn't accept the login ({describe_error(e, secrets)}). Check SMTP_USER "
                           "and SMTP_APP_PASSWORD in .env (it must be an App Password, not the Google "
                           "account password).") from None
    except (smtplib.SMTPException, OSError) as e:
        seconds = time.monotonic() - started
        raise RuntimeError(f"Sending failed while {stage}, after {seconds:.0f} s: "
                           f"{describe_error(e, secrets)}") from None
    print(f"Sent to {recipient} in {time.monotonic() - started:.0f} s.")
