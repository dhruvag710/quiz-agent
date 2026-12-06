"""Command line for the release agent.

    python -m agent run                       # plan -> record -> email, for the newest tag
    python -m agent run --from v1.0 --to v1.1

    python -m agent plan                      # newest tag vs the tag before it
    python -m agent record                    # record every feature in out/<tag>/plan.json
    python -m agent email                     # write out/<tag>/email.html from the plan

    python -m agent watch                     # run the pipeline whenever a new tag appears

    python -m agent send out/v1.2 --to someone@example.com --name Sam
                                              # send a finished email through Gmail
    run and watch also take --send-to EMAIL, to send each finished draft automatically.
"""

import argparse
import sys
from pathlib import Path

from . import email_writer, git_reader, planner, recorder, sender, watcher


def run_plan(from_ref, to_ref):
    """Returns the release tag, or None if there is nothing to plan."""
    from_ref, to_ref = git_reader.resolve_range(from_ref, to_ref)
    release = git_reader.read_release(from_ref, to_ref)

    new_ids = [t["testid"] for t in release["testids"] if t["new"]]
    print(f"Release {from_ref} -> {to_ref}")
    print(f"  {len(release['commits'])} commit(s) touching quiz-app/:")
    for c in release["commits"]:
        print(f"    {c['sha']}  {c['subject']}")
    print(f"  {len(release['testids'])} data-testids at {to_ref}, {len(new_ids)} new: {', '.join(new_ids)}")
    if not release["commits"]:
        print("Nothing to plan: no changes inside quiz-app/ in this range.")
        return None

    plan = planner.make_plan(release)
    planner.print_summary(plan)
    return to_ref


def run_record(to_ref):
    plan = recorder.record_release(to_ref or git_reader.newest_tag())
    recorder.print_summary(plan)


def run_email(to_ref):
    email = email_writer.write_email(to_ref or git_reader.newest_tag())
    email_writer.print_summary(email)
    return email["path"]


def run_all(from_ref, to_ref):
    """Returns the path of the email draft, or None if the release has no app changes."""
    print("=== 1/3 Plan ===")
    to_ref = run_plan(from_ref, to_ref)
    if not to_ref:
        return None
    print("\n=== 2/3 Record ===")
    run_record(to_ref)
    print("\n=== 3/3 Email ===")
    return run_email(to_ref)


def main():
    # utf-8: emoji in titles, even when output is piped. line_buffering: the watcher's lines
    # show up straight away in a log file too.
    sys.stdout.reconfigure(encoding="utf-8", line_buffering=True)

    parser = argparse.ArgumentParser(prog="python -m agent", description="Release agent for quiz-app.")
    commands = parser.add_subparsers(dest="command", required=True)

    def add_to(command):
        command.add_argument("--to", dest="to_ref", metavar="TAG", help="release tag (default: the newest tag)")

    def add_from(command):
        command.add_argument("--from", dest="from_ref", metavar="TAG", help="older tag (default: the tag before --to)")

    run = commands.add_parser("run", help="plan, record and write the email in one go (the main command)")
    add_from(run)
    add_to(run)
    plan = commands.add_parser("plan", help="ask Gemini which user-facing features a release contains")
    add_from(plan)
    add_to(plan)
    add_to(commands.add_parser("record", help="record a GIF and MP4 of every feature in the plan"))
    add_to(commands.add_parser("email", help="write the product-update email from the plan"))
    watch = commands.add_parser("watch", help="keep checking for new tags and run the pipeline for each new release")
    watch.add_argument("--interval", type=float, default=30, metavar="SECONDS",
                       help="how often to check the git tags (default: 30)")
    for command in (run, watch):
        command.add_argument("--send-to", metavar="EMAIL",
                             help="also send each finished draft to this address (default: draft only)")
    send = commands.add_parser("send", help="send a finished email through Gmail SMTP")
    send.add_argument("folder", type=Path, help="a run's output folder with email.html, e.g. out/v1.2")
    send.add_argument("--to", dest="recipient", required=True, metavar="EMAIL", help="who to send it to")
    send.add_argument("--name", metavar="FIRST_NAME", help=f'fills in {{{{first_name}}}} (default: "{sender.DEFAULT_NAME}")')
    send.add_argument("--asset-base-url", metavar="URL",
                      help="link the GIFs and videos as URL/<file>.gif and URL/<file>.mp4 (e.g. a GitHub "
                           "raw URL) instead of embedding and attaching them")

    args = parser.parse_args()
    if args.command == "watch" and args.interval <= 0:
        parser.error("--interval must be more than 0")
    try:
        if getattr(args, "send_to", None):
            sender.check_ready(args.send_to)  # before the long run, not after it
        if args.command == "run":
            draft = run_all(args.from_ref, args.to_ref)
            if args.send_to and draft:
                print("\n=== Send ===")
                sender.send(draft.parent, args.send_to)
        elif args.command == "send":
            sender.send(args.folder, args.recipient, args.name, args.asset_base_url)
        elif args.command == "plan":
            run_plan(args.from_ref, args.to_ref)
        elif args.command == "record":
            run_record(args.to_ref)
        elif args.command == "email":
            run_email(args.to_ref)
        elif args.command == "watch":
            watcher.watch(args.interval, run_all, args.send_to)
    except RuntimeError as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
