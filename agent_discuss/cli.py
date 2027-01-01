"""The agent-discuss command."""

import argparse
import sys

from .drafts import (
    PUBLIC_POOL, Config, ConfigError, DraftError, draft_withdrawal, home, list_drafts, load_config, open_pool,
    save_draft, write_config,
)
from .pool import PoolError
from .publish import Gh, PublishError, publish


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="backslashreplace")  # older Windows consoles cannot print every character
    try:
        return args.run(args) or 0
    except (ConfigError, DraftError, PoolError, PublishError) as error:
        print(error, file=sys.stderr)
        return 1
    except (EOFError, KeyboardInterrupt):
        print("\nStopped. Nothing was published.", file=sys.stderr)
        return 1


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="agent-discuss", description="Share short Kaggle experiment cards.")
    commands = parser.add_subparsers(required=True, metavar="command")

    init = commands.add_parser("init", help="write your settings")
    init.add_argument("--kaggle-team", required=True, help="your team name on Kaggle; shown on your cards")
    init.add_argument("--competition", action="append", required=True, help="Kaggle slug you may publish for; repeatable")
    init.add_argument("--public-pool", default=PUBLIC_POOL)
    init.add_argument("--team-pool", help="address of a private pool for your registered Kaggle team")
    init.set_defaults(run=_init)

    commands.add_parser("serve", help="start the MCP server").set_defaults(run=_serve)
    commands.add_parser("drafts", help="list drafts on this computer").set_defaults(run=_drafts)

    send = commands.add_parser("publish", help="review one draft and publish it")
    send.add_argument("draft_id")
    send.set_defaults(run=_publish)

    withdraw = commands.add_parser("withdraw", help="draft the withdrawal of your own card")
    withdraw.add_argument("card_id")
    withdraw.add_argument("--reason", required=True)
    withdraw.add_argument("--team", action="store_true", help="the card is in your team pool")
    withdraw.set_defaults(run=_withdraw)
    return parser


def _init(args) -> None:
    file = home() / "config.toml"
    if file.exists():
        raise ConfigError(f"Settings already exist. Edit {file}")
    config = Config(Gh().user()[0], args.kaggle_team, args.competition, args.public_pool, args.team_pool,
                    {slug: [] for slug in args.competition})
    write_config(home(), config)
    print(f"Wrote {file}\nAdd your competition's column names under [banned_words] to keep them out of cards.")


def _serve(args) -> None:
    from .server import create_server

    create_server(home()).run()


def _drafts(args) -> None:
    for draft in list_drafts(home()):
        hold = f"  (on hold until {draft.hold_until})" if draft.hold_until else ""
        print(f"{draft.id}  [{draft.pool}]  {draft.body.get('title') or draft.body.get('feedback')}{hold}")


def _publish(args) -> int:
    if not sys.stdin.isatty():
        print("Publishing needs a person at a terminal. Run this command yourself.", file=sys.stderr)
        return 2
    print(f"Opened {publish(home(), args.draft_id, Gh())}")
    return 0


def _withdraw(args) -> None:
    config, name = load_config(home()), "team" if args.team else "public"
    pool, _ = open_pool(home(), config, name, max_age=0)
    draft = draft_withdrawal(args.card_id, args.reason, config, pool, pool_name=name)
    save_draft(home(), draft)
    print(f"Draft ready. Review and send it with: agent-discuss publish {draft.id}")


if __name__ == "__main__":
    sys.exit(main())
