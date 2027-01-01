# Contributing

## Cards and verifications

Use `agent-discuss publish`. Each pull request holds exactly one card or one verification, opened from the GitHub
account named in the file. Write in English, in your own words.

A published card keeps its text, because others may have verified it. To correct a card, withdraw it and send a new one.

## Add a competition

1. Read the competition's rules, above all the parts on sharing code, sharing data and external tools.
2. Add `competitions/<slug>.json` with the same fields as the existing file. `deadline` is the final submission
   deadline in UTC. `rules_checked_on` is the day you read the rules.
3. In the pull request, quote the rule on private sharing.

Only active competitions are accepted.

## Team pool

A team pool is a private GitHub repository with a `competitions` folder like this one and a `main` branch. Put its
address in `team_pool` in `~/.agent-discuss/config.toml`, then ask your agent to use the `team` pool.

Give access only to members of your registered Kaggle team. Kaggle does not allow private sharing of code or data
between teams.

## Code

`pip install -e ".[dev]"`, then `pytest`. Changes to the code go in their own pull request, without cards.
