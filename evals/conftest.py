"""Keep pytest out of fixtures and run directories: they hold other projects' test files."""

collect_ignore_glob = ["skills/*/fixtures/*", "runs/*", "results/*"]
