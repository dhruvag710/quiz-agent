"""Command line for the release agent.

    python -m agent run                       # plan -> record -> email, for the newest tag
    python -m agent run --from v1.0 --to v1.1

    python -m agent plan                      # newest tag vs the tag before it
    python -m agent record                    # record every feature in out/<tag>/plan.json
    python -m agent email                     # write out/<tag>/email.html from the plan

    python -m agent watch                     # run the pipeline whenever a new tag appears
"""

import argparse
import sys

from . import email_writer, git_reader, planner, recorder, watcher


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

    args = parser.parse_args()
    if args.command == "watch" and args.interval <= 0:
        parser.error("--interval must be more than 0")
    try:
        if args.command == "run":
            run_all(args.from_ref, args.to_ref)
        elif args.command == "plan":
            run_plan(args.from_ref, args.to_ref)
        elif args.command == "record":
            run_record(args.to_ref)
        elif args.command == "email":
            run_email(args.to_ref)
        elif args.command == "watch":
            watcher.watch(args.interval, run_all)
    except RuntimeError as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
