"""Keep the old module name. New code imports slack_read."""

from slack_read import *  # noqa: F401, F403
from slack_read import main

if __name__ == "__main__":
    raise SystemExit(main())
