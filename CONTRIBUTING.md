# Contributing to Trial Desk

Bug reports, evaluation cases, and improvements to the registry client or UI are welcome.

## Development setup

```bash
pip install -e ".[test]"
pytest -q
trial-desk eval --planner keyword
```

## Guidelines

- Keep all registry query calls validated in code so uncited claims cannot surface in the UI.
- Add offline unit tests using recorded fixtures for any new parser, filter, or route change.
