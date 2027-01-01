# Performance

**No load test has been run yet, and there is no traffic generator in the repository.** The bottlenecks
below are expected from reading the code and must be confirmed by measurement.

| Expected bottleneck | Why | Possible fix |
| --- | --- | --- |
| Reload after each event | Every open browser makes four API requests for each event, so one vote with 100 viewers causes about 400 requests | Update the page from the event data, which already contains the new totals |
| Vote totals | Counted from the `votes` table on every read and after every vote | Cache or maintain a counter per nomination |
| Steam lookups | Nominating and searching wait for Steam, up to 5 seconds, and the search runs on every keystroke | Debounce the search and cache results |
| Single replicas | Each service has one pod, and all share one PostgreSQL server | Add replicas to the stateless services first |

Existing safeguards: live streams are capped at 5 per user and 1000 in total, and a slow stream drops its
oldest events instead of using more memory.

## Results

TODO: THIS IS WHERE WE PUT THE RESULTS OF LOAD TESTING!

To be added after testing: scenario, number of users, throughput, p95 latency, error rate, and the
bottleneck found.
