"""Watches git for new release tags and runs the whole pipeline for each one.

The last processed tag is kept in out/state.json, so a restarted watcher doesn't redo old
releases. On the very first start, the newest tag counts as already processed.
"""

import json
import sys
import time
import traceback

from . import config, git_reader, sender

STATE_PATH = config.OUT_DIR / "state.json"


def load_state():
    """The last processed tag, or None on the very first start."""
    try:
        return json.loads(STATE_PATH.read_text(encoding="utf-8"))["last_processed_tag"]
    except FileNotFoundError:
        return None
    except (ValueError, KeyError, TypeError):
        raise RuntimeError(f"{STATE_PATH} is not valid. Delete it to start fresh.")


def save_state(tag):
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    STATE_PATH.write_text(json.dumps({"last_processed_tag": tag}, indent=2) + "\n", encoding="utf-8")


def process(tag, run_release, send_to=None):
    """Run the pipeline for the release ending at `tag`. Errors are printed, never raised."""
    print()
    try:
        from_ref, to_ref = git_reader.resolve_range(None, tag)
        print(f"New release detected: {from_ref} -> {to_ref}")
        draft = run_release(from_ref, to_ref)
    except RuntimeError as e:
        print(f"Error: {e}")
    except Exception:
        traceback.print_exc(file=sys.stdout)  # unexpected: show where it happened
    else:
        if not draft:
            print(f"Skipped {tag}: no app changes in {from_ref} -> {to_ref}.")
            return
        print(f"Draft ready: {draft.relative_to(config.ROOT).as_posix()}")
        if send_to:
            send_draft(draft.parent, send_to)
        return
    print(f"The pipeline failed for {tag}. To retry it: python -m agent run --to {tag}")


def send_draft(folder, send_to):
    """Send a finished draft. Errors are printed, never raised: the draft is still there."""
    try:
        sender.send(folder, send_to)
        return
    except RuntimeError as e:
        print(f"Error: {e}")
    except Exception:
        traceback.print_exc(file=sys.stdout)
    print(f"The draft wasn't sent. To send it: python -m agent send {sender.shown(folder)} --to {send_to}")


def check(last, run_release, send_to=None):
    """One look at the tags. Returns the last processed tag afterwards."""
    all_tags = git_reader.tags()
    if not all_tags or all_tags[0] == last:
        return last
    newest = all_tags[0]
    if last in all_tags:
        process(newest, run_release, send_to)
    else:
        # The processed tag was deleted: the older tags left behind are not new releases.
        print(f"\n{last} (the last processed tag) no longer exists; {newest} now counts as processed.")
    save_state(newest)  # also after a failure, so a broken release isn't retried every interval
    print("Watching for new releases...")
    return newest


def watch(interval, run_release, send_to=None):
    last = load_state()
    if last is None:
        last = git_reader.newest_tag()
        save_state(last)
        print(f"First start: {last} (the newest tag) counts as already processed.")
    print(f"Finished drafts will be sent to {send_to}." if send_to else "Drafts only: nothing is sent.")
    print(f"Watching for new releases... (every {interval:g}s; last processed: {last}; Ctrl+C to stop)")
    try:
        while True:
            try:
                last = check(last, run_release, send_to)
            except RuntimeError as e:  # e.g. git couldn't be read this time: try again next time
                print(f"Error: {e}")
            time.sleep(interval)
    except KeyboardInterrupt:
        print("\nStopped watching.")
