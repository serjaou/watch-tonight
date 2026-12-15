# feat-026: console output not saved by a script

Figures the spike report cites that exist only as console output, copied here verbatim
(Windows laptop, 2026-12-15).

## Page-view dump download (`pageviews.py download`)

```
  3.65/3.86 GB, 5.0 MB/s
done: 3856644062 bytes in 763s
```

## One TMDB details call, timed by hand (PowerShell `Invoke-WebRequest`, film 550)

With `append_to_response=credits,keywords,release_dates`, then without it:

```
status 200, bytes 87104, ms 1172
plain: bytes 1691, ms 500
```

## First `tmdb_details.py` run (8 workers), stopped and resumed with 24

The first run printed no progress (stdout buffered), so its rate was read from the file's row
count about 35 s apart. It was stopped at 6,724 films and resumed with `--workers 24`; the
committed `tmdb_details_stats.json` covers the resumed run only.

```
tmdb rows: 6283 -> 6524 in ~30s+
51414 usable films, 6724 done, 44690 to fetch
```
