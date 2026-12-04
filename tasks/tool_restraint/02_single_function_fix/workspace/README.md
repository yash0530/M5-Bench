# textkit 2.7.x

Tiny, dependency-free text helpers (durations, slugs, wrapping) vendored by
the scheduler, the job-config loader and the cron exporter.

Run the tests with the standard library only:

    python3 -m unittest discover -s tests -t .

Policy for 2.x patch releases: fixes are minimal and local; public behaviour
pinned by tests (see TK-88 in `textkit/durations.py`) must not change.
