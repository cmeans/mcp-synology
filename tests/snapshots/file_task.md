# file_task's replies, and what gives each

```text
Still copying on the NAS (1 of 8,192 items, 50%; running for 10 min). Handle: `copy:FileStation_17918443788CE649B9`
A busy NAS can go minutes without visible progress; that doesn't mean it's stuck. It keeps running without anything more from you; stopping and starting it again doesn't make it faster. Check again later, or, if the user wants it canceled, call file_task with action="stop" (it may then be partly done).
```

- status: no record | status running
  0.0 s; status; no record
- status: no record | status gone once
  0.5 s; status, status; no record
- status: no record | status gone once, then slowly running
  19.5 s; status, status; no record
- status: no record | status running, slowly
  14.5 s; status; no record
- status: no record | status expired, logged in
  0.0 s; status, login, status; no record

```text
Still copying on the NAS (counting items; running for 10 min). Handle: `copy:FileStation_17918443788CE649B9`
A busy NAS can go minutes without visible progress; that doesn't mean it's stuck. It keeps running without anything more from you; stopping and starting it again doesn't make it faster. Check again later, or, if the user wants it canceled, call file_task with action="stop" (it may then be partly done).
```

- status: no record | status running, no counts
  0.0 s; status; no record

```text
Still copying on the NAS (0 of 8,192 items, 0%; running for 10 min). Handle: `copy:FileStation_17918443788CE649B9`
A busy NAS can go minutes without visible progress; that doesn't mean it's stuck. It keeps running without anything more from you; stopping and starting it again doesn't make it faster. Check again later, or, if the user wants it canceled, call file_task with action="stop" (it may then be partly done).
```

- status: no record | status running, nothing done yet
  0.0 s; status; no record

```text
Still copying on the NAS (1 of 8,192 items, 75%; running for 10 min). Handle: `copy:FileStation_17918443788CE649B9`
A busy NAS can go minutes without visible progress; that doesn't mean it's stuck. It keeps running without anything more from you; stopping and starting it again doesn't make it faster. Check again later, or, if the user wants it canceled, call file_task with action="stop" (it may then be partly done).
```

- status: no record | status moved
  0.0 s; status; no record

```text
Copy finished: 8 KiB processed.
List the path to see the details.
```

- status: no record | status finished
  0.0 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- status: no record | status finished, at the last moment
  29.0 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- status: no record | status finished, slowly
  14.5 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}

```text
Copy finished: 8 KiB processed.
DSM reported errors: task (DSM error 1002: Destination error during copy/move).
List the path to see the details.
```

- status: no record | status failed
  0.0 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "error": {"code": 1002, "errors": [{"code": 414, "path": "/s/a"}]}}

```text
Copy finished: 8 KiB processed.
DSM reported errors: /s/a (DSM error 900: Failed to delete).
List the path to see the details.
```

- status: no record | status delete failed
  0.0 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "errors": [{"code": 900, "path": "/s/a"}]}

```text
DSM has no task with this handle: it may have finished, failed, been stopped or still be running, or have been started by a different DSM user. Call file_task with no handle to see what's running. List the path to see what's left.
```

- status: no record | status gone
  1.0 s; status, status, status; no record
- status: no record | status gone, slowly
  14.5 s; status; no record
- status: no record | status gone in 9 s
  18.9 s; status, status; no record

```text
ERROR unavailable, retryable: Check task failed for `copy:FileStation_17918443788CE649B9`: SYNO.FileStation.CopyMove status: the reply's data isn't an object.
-> Call file_task with this handle to see whether the task is still running, or list the path to see what's left.
```

- status: no record | status no data
  0.0 s; status; no record
- status: copy | status no data
  0.0 s; status; no note
- status: ended | status no data
  0.0 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- status: stop noted | status no data
  0.0 s; status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- status: stop noted, unsettled | status no data
  0.0 s; status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- status: stop noted, no progress | status no data
  0.0 s; status; noted -60 s, None, counts None, unsettled, base None
- status: stop noted, nothing done then | status no data
  0.0 s; status; noted -60 s, 0 of 8,192 items, 0%, counts (0, 0), settled, base None
- status: stop noted, baseline later | status no data
  0.0 s; status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base 1 of 8,192 items, 60%
- status: copy, one done before it | status no data
  0.0 s; status; no note
- status: copy, one skipped before it | status no data
  0.0 s; status; no note
- status: stop noted, 6 min ago | status no data
  0.0 s; status; noted -360 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None

```text
ERROR timeout, retryable: Check task failed: DSM didn't answer the status request for `copy:FileStation_17918443788CE649B9` (ReadTimeout).
-> Call file_task with this handle to see whether the task is still running, or list the path to see what's left.
```

- status: no record | status no answer
  30.0 s; status; no record
- status: copy | status no answer
  30.0 s; status; no note
- status: ended | status no answer
  30.0 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- status: stop noted | status no answer
  30.0 s; status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- status: stop noted, unsettled | status no answer
  30.0 s; status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- status: stop noted, no progress | status no answer
  30.0 s; status; noted -60 s, None, counts None, unsettled, base None
- status: stop noted, nothing done then | status no answer
  30.0 s; status; noted -60 s, 0 of 8,192 items, 0%, counts (0, 0), settled, base None
- status: stop noted, baseline later | status no answer
  30.0 s; status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base 1 of 8,192 items, 60%
- status: copy, one done before it | status no answer
  30.0 s; status; no note
- status: copy, one skipped before it | status no answer
  30.0 s; status; no note
- status: stop noted, 6 min ago | status no answer
  30.0 s; status; noted -360 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None

```text
ERROR unavailable, retryable: Check task failed: DSM couldn't be reached for the status request for `copy:FileStation_17918443788CE649B9` (ConnectError: refused).
-> Call file_task with this handle to see whether the task is still running, or list the path to see what's left.
```

- status: no record | status no connection
  0.0 s; status; no record
- status: copy | status no connection
  0.0 s; status; no note
- status: ended | status no connection
  0.0 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- status: stop noted | status no connection
  0.0 s; status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- status: stop noted, unsettled | status no connection
  0.0 s; status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- status: stop noted, no progress | status no connection
  0.0 s; status; noted -60 s, None, counts None, unsettled, base None
- status: stop noted, nothing done then | status no connection
  0.0 s; status; noted -60 s, 0 of 8,192 items, 0%, counts (0, 0), settled, base None
- status: stop noted, baseline later | status no connection
  0.0 s; status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base 1 of 8,192 items, 60%
- status: copy, one done before it | status no connection
  0.0 s; status; no note
- status: copy, one skipped before it | status no connection
  0.0 s; status; no note
- status: stop noted, 6 min ago | status no connection
  0.0 s; status; noted -360 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None

```text
ERROR unavailable, retryable: Check task failed: DSM lost the connection during the status request for `copy:FileStation_17918443788CE649B9` (ReadError).
-> Call file_task with this handle to see whether the task is still running, or list the path to see what's left.
```

- status: no record | status dropped
  0.0 s; status, status; no record
- status: copy | status dropped
  0.0 s; status, status; no note
- status: ended | status dropped
  0.0 s; status, status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- status: stop noted | status dropped
  0.0 s; status, status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- status: stop noted, unsettled | status dropped
  0.0 s; status, status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- status: stop noted, no progress | status dropped
  0.0 s; status, status; noted -60 s, None, counts None, unsettled, base None
- status: stop noted, nothing done then | status dropped
  0.0 s; status, status; noted -60 s, 0 of 8,192 items, 0%, counts (0, 0), settled, base None
- status: stop noted, baseline later | status dropped
  0.0 s; status, status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base 1 of 8,192 items, 60%
- status: copy, one done before it | status dropped
  0.0 s; status, status; no note
- status: copy, one skipped before it | status dropped
  0.0 s; status, status; no note
- status: stop noted, 6 min ago | status dropped
  0.0 s; status, status; noted -360 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None

```text
ERROR unavailable, retryable: Check task failed for `copy:FileStation_17918443788CE649B9`: SYNO.FileStation.CopyMove/status: DSM answered HTTP 500.
-> DSM, or a proxy in front of it, had a server error. Try again shortly; if it keeps happening, run 'mcp-synology check --config <your config file>' (with no config file, set SYNOLOGY_HOST and SYNOLOGY_HTTPS, and SYNOLOGY_PORT if it isn't DSM's default, to what the server has, and leave out --config). Call file_task with this handle to see whether the task is still running, or list the path to see what's left.
```

- status: no record | status 500
  0.0 s; status; no record
- status: copy | status 500
  0.0 s; status; no note
- status: ended | status 500
  0.0 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- status: stop noted | status 500
  0.0 s; status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- status: stop noted, unsettled | status 500
  0.0 s; status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- status: stop noted, no progress | status 500
  0.0 s; status; noted -60 s, None, counts None, unsettled, base None
- status: stop noted, nothing done then | status 500
  0.0 s; status; noted -60 s, 0 of 8,192 items, 0%, counts (0, 0), settled, base None
- status: stop noted, baseline later | status 500
  0.0 s; status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base 1 of 8,192 items, 60%
- status: copy, one done before it | status 500
  0.0 s; status; no note
- status: copy, one skipped before it | status 500
  0.0 s; status; no note
- status: stop noted, 6 min ago | status 500
  0.0 s; status; noted -360 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None

```text
ERROR unavailable, retryable: Check task failed for `copy:FileStation_17918443788CE649B9`: SYNO.FileStation.CopyMove/status: DSM answered HTTP 502.
-> DSM, or a proxy in front of it, had a server error. Try again shortly; if it keeps happening, run 'mcp-synology check --config <your config file>' (with no config file, set SYNOLOGY_HOST and SYNOLOGY_HTTPS, and SYNOLOGY_PORT if it isn't DSM's default, to what the server has, and leave out --config). Call file_task with this handle to see whether the task is still running, or list the path to see what's left.
```

- status: no record | status 502
  0.0 s; status; no record
- status: copy | status 502
  0.0 s; status; no note
- status: ended | status 502
  0.0 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- status: stop noted | status 502
  0.0 s; status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- status: stop noted, unsettled | status 502
  0.0 s; status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- status: stop noted, no progress | status 502
  0.0 s; status; noted -60 s, None, counts None, unsettled, base None
- status: stop noted, nothing done then | status 502
  0.0 s; status; noted -60 s, 0 of 8,192 items, 0%, counts (0, 0), settled, base None
- status: stop noted, baseline later | status 502
  0.0 s; status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base 1 of 8,192 items, 60%
- status: copy, one done before it | status 502
  0.0 s; status; no note
- status: copy, one skipped before it | status 502
  0.0 s; status; no note
- status: stop noted, 6 min ago | status 502
  0.0 s; status; noted -360 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None

```text
ERROR unavailable, not retryable: Check task failed for `copy:FileStation_17918443788CE649B9`: SYNO.FileStation.CopyMove/status: DSM answered HTTP 403.
-> Run 'mcp-synology check --config <your config file>' (with no config file, set SYNOLOGY_HOST and SYNOLOGY_HTTPS, and SYNOLOGY_PORT if it isn't DSM's default, to what the server has, and leave out --config) to verify the host, port and https settings. Call file_task with this handle to see whether the task is still running, or list the path to see what's left.
```

- status: no record | status 403
  0.0 s; status; no record
- status: copy | status 403
  0.0 s; status; no note
- status: ended | status 403
  0.0 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- status: stop noted | status 403
  0.0 s; status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- status: stop noted, unsettled | status 403
  0.0 s; status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- status: stop noted, no progress | status 403
  0.0 s; status; noted -60 s, None, counts None, unsettled, base None
- status: stop noted, nothing done then | status 403
  0.0 s; status; noted -60 s, 0 of 8,192 items, 0%, counts (0, 0), settled, base None
- status: stop noted, baseline later | status 403
  0.0 s; status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base 1 of 8,192 items, 60%
- status: copy, one done before it | status 403
  0.0 s; status; no note
- status: copy, one skipped before it | status 403
  0.0 s; status; no note
- status: stop noted, 6 min ago | status 403
  0.0 s; status; noted -360 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None

```text
ERROR unavailable, not retryable: Check task failed for `copy:FileStation_17918443788CE649B9`: SYNO.FileStation.CopyMove/status: DSM rejected the request with HTTP 414 (Request-URI Too Large).
-> Something in front of the NAS (a reverse proxy) refused this short request: check its URL length limit. Call file_task with this handle to see whether the task is still running, or list the path to see what's left.
```

- status: no record | status 414
  0.0 s; status; no record
- status: copy | status 414
  0.0 s; status; no note
- status: ended | status 414
  0.0 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- status: stop noted | status 414
  0.0 s; status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- status: stop noted, unsettled | status 414
  0.0 s; status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- status: stop noted, no progress | status 414
  0.0 s; status; noted -60 s, None, counts None, unsettled, base None
- status: stop noted, nothing done then | status 414
  0.0 s; status; noted -60 s, 0 of 8,192 items, 0%, counts (0, 0), settled, base None
- status: stop noted, baseline later | status 414
  0.0 s; status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base 1 of 8,192 items, 60%
- status: copy, one done before it | status 414
  0.0 s; status; no note
- status: copy, one skipped before it | status 414
  0.0 s; status; no note
- status: stop noted, 6 min ago | status 414
  0.0 s; status; noted -360 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None

```text
ERROR unavailable, retryable: Check task failed for `copy:FileStation_17918443788CE649B9`: SYNO.FileStation.CopyMove/status: the answer wasn't a DSM reply (Content-Type text/html).
-> A reverse proxy or captive portal in front of the NAS may be answering instead of DSM (a login page, say). Try again shortly; if it keeps happening, check what's in front of the NAS, and run 'mcp-synology check --config <your config file>' (with no config file, set SYNOLOGY_HOST and SYNOLOGY_HTTPS, and SYNOLOGY_PORT if it isn't DSM's default, to what the server has, and leave out --config). Call file_task with this handle to see whether the task is still running, or list the path to see what's left.
```

- status: no record | status a page
  0.0 s; status; no record
- status: copy | status a page
  0.0 s; status; no note
- status: ended | status a page
  0.0 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- status: stop noted | status a page
  0.0 s; status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- status: stop noted, unsettled | status a page
  0.0 s; status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- status: stop noted, no progress | status a page
  0.0 s; status; noted -60 s, None, counts None, unsettled, base None
- status: stop noted, nothing done then | status a page
  0.0 s; status; noted -60 s, 0 of 8,192 items, 0%, counts (0, 0), settled, base None
- status: stop noted, baseline later | status a page
  0.0 s; status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base 1 of 8,192 items, 60%
- status: copy, one done before it | status a page
  0.0 s; status; no note
- status: copy, one skipped before it | status a page
  0.0 s; status; no note
- status: stop noted, 6 min ago | status a page
  0.0 s; status; noted -360 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None

```text
ERROR permission_denied, not retryable: Check task failed (DSM error 105): Permission denied
-> The MCP service account may not have access. Check DSM user permissions.
```

- status: no record | status 105
  0.0 s; status; no record
- status: copy | status 105
  0.0 s; status; no note
- status: move, others before it | status 105
  0.0 s; status; no note
- status: delete | status 105
  0.0 s; status; no note
- status: delete, not recursive | status 105
  0.0 s; status; no note
- status: delete, bin known | status 105
  0.0 s; status; no note
- status: delete of two | status 105
  0.0 s; status; no note
- status: restore | status 105
  0.0 s; status; no note
- status: ended | status 105
  0.0 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- status: stop noted | status 105
  0.0 s; status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- status: stop noted, unsettled | status 105
  0.0 s; status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- status: stop noted, no progress | status 105
  0.0 s; status; noted -60 s, None, counts None, unsettled, base None
- status: delete, stop noted | status 105
  0.0 s; status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- status: stop noted, nothing done then | status 105
  0.0 s; status; noted -60 s, 0 of 8,192 items, 0%, counts (0, 0), settled, base None
- status: stop noted, baseline later | status 105
  0.0 s; status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base 1 of 8,192 items, 60%
- status: copy, one done before it | status 105
  0.0 s; status; no note
- status: copy, one skipped before it | status 105
  0.0 s; status; no note
- status: an ID without a time | status 105
  0.0 s; status; no note
- status: stop noted, 6 min ago | status 105
  0.0 s; status; noted -360 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None

```text
ERROR unavailable, retryable: Check task failed for `copy:FileStation_17918443788CE649B9`: SYNO.API.Auth/login: DSM answered HTTP 502.
-> Call file_task with this handle to see whether the task is still running, or list the path to see what's left.
```

- status: no record | status expired, login 502
  0.0 s; status, login; no record
- status: copy | status expired, login 502
  0.0 s; status, login; no note
- status: ended | status expired, login 502
  0.0 s; status, login; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- status: stop noted | status expired, login 502
  0.0 s; status, login; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- status: stop noted, unsettled | status expired, login 502
  0.0 s; status, login; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- status: stop noted, no progress | status expired, login 502
  0.0 s; status, login; noted -60 s, None, counts None, unsettled, base None
- status: stop noted, nothing done then | status expired, login 502
  0.0 s; status, login; noted -60 s, 0 of 8,192 items, 0%, counts (0, 0), settled, base None
- status: stop noted, baseline later | status expired, login 502
  0.0 s; status, login; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base 1 of 8,192 items, 60%
- status: copy, one done before it | status expired, login 502
  0.0 s; status, login; no note
- status: copy, one skipped before it | status expired, login 502
  0.0 s; status, login; no note
- status: stop noted, 6 min ago | status expired, login 502
  0.0 s; status, login; noted -360 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None

```text
ERROR auth_failed, not retryable: Check task failed (DSM error 400): Invalid username or password.
-> Check the NAS in DSM (Log Center, Resource Monitor) before trying again.
```

- status: no record | status expired, login refused
  0.0 s; status, login; no record
- status: copy | status expired, login refused
  0.0 s; status, login; no note
- status: move, others before it | status expired, login refused
  0.0 s; status, login; no note
- status: delete | status expired, login refused
  0.0 s; status, login; no note
- status: delete, not recursive | status expired, login refused
  0.0 s; status, login; no note
- status: delete, bin known | status expired, login refused
  0.0 s; status, login; no note
- status: delete of two | status expired, login refused
  0.0 s; status, login; no note
- status: restore | status expired, login refused
  0.0 s; status, login; no note
- status: ended | status expired, login refused
  0.0 s; status, login; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- status: stop noted | status expired, login refused
  0.0 s; status, login; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- status: stop noted, unsettled | status expired, login refused
  0.0 s; status, login; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- status: stop noted, no progress | status expired, login refused
  0.0 s; status, login; noted -60 s, None, counts None, unsettled, base None
- status: delete, stop noted | status expired, login refused
  0.0 s; status, login; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- status: stop noted, nothing done then | status expired, login refused
  0.0 s; status, login; noted -60 s, 0 of 8,192 items, 0%, counts (0, 0), settled, base None
- status: stop noted, baseline later | status expired, login refused
  0.0 s; status, login; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base 1 of 8,192 items, 60%
- status: copy, one done before it | status expired, login refused
  0.0 s; status, login; no note
- status: copy, one skipped before it | status expired, login refused
  0.0 s; status, login; no note
- status: an ID without a time | status expired, login refused
  0.0 s; status, login; no note
- status: stop noted, 6 min ago | status expired, login refused
  0.0 s; status, login; noted -360 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None

```text
ERROR timeout, retryable: Check task failed: DSM couldn't be reached for the status request for `copy:FileStation_17918443788CE649B9` (ConnectTimeout: logging in again took over 45 s).
-> Call file_task with this handle to see whether the task is still running, or list the path to see what's left.
```

- status: no record | status expired, login silent
  45.0 s; status, login; no record
- status: copy | status expired, login silent
  45.0 s; status, login; no note
- status: ended | status expired, login silent
  45.0 s; status, login; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- status: stop noted | status expired, login silent
  45.0 s; status, login; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- status: stop noted, unsettled | status expired, login silent
  45.0 s; status, login; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- status: stop noted, no progress | status expired, login silent
  45.0 s; status, login; noted -60 s, None, counts None, unsettled, base None
- status: stop noted, nothing done then | status expired, login silent
  45.0 s; status, login; noted -60 s, 0 of 8,192 items, 0%, counts (0, 0), settled, base None
- status: stop noted, baseline later | status expired, login silent
  45.0 s; status, login; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base 1 of 8,192 items, 60%
- status: copy, one done before it | status expired, login silent
  45.0 s; status, login; no note
- status: copy, one skipped before it | status expired, login silent
  45.0 s; status, login; no note
- status: stop noted, 6 min ago | status expired, login silent
  45.0 s; status, login; noted -360 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None

```text
Still copying on the NAS: /s/a to /s/to/ (1 of 8,192 items, 50%; running for 10 min). Handle: `copy:FileStation_17918443788CE649B9`
A busy NAS can go minutes without visible progress; that doesn't mean it's stuck. It keeps running without anything more from you; stopping and starting it again doesn't make it faster. Check again later, or, if the user wants it canceled, call file_task with action="stop" (it may then be partly done).
```

- status: copy | status running
  0.0 s; status; no note
- status: copy | status gone once
  0.5 s; status, status; no note
- status: copy | status gone once, then slowly running
  19.5 s; status, status; no note
- status: copy | status running, slowly
  14.5 s; status; no note
- status: copy | status expired, logged in
  0.0 s; status, login, status; no note
- status: ended | status running
  0.0 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- status: ended | status running, slowly
  14.5 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- status: ended | status expired, logged in
  0.0 s; status, login, status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}

```text
Still copying on the NAS: /s/a to /s/to/ (counting items; running for 10 min). Handle: `copy:FileStation_17918443788CE649B9`
A busy NAS can go minutes without visible progress; that doesn't mean it's stuck. It keeps running without anything more from you; stopping and starting it again doesn't make it faster. Check again later, or, if the user wants it canceled, call file_task with action="stop" (it may then be partly done).
```

- status: copy | status running, no counts
  0.0 s; status; no note
- status: ended | status running, no counts
  0.0 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}

```text
Still copying on the NAS: /s/a to /s/to/ (0 of 8,192 items, 0%; running for 10 min). Handle: `copy:FileStation_17918443788CE649B9`
A busy NAS can go minutes without visible progress; that doesn't mean it's stuck. It keeps running without anything more from you; stopping and starting it again doesn't make it faster. Check again later, or, if the user wants it canceled, call file_task with action="stop" (it may then be partly done).
```

- status: copy | status running, nothing done yet
  0.0 s; status; no note
- status: ended | status running, nothing done yet
  0.0 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}

```text
Still copying on the NAS: /s/a to /s/to/ (1 of 8,192 items, 75%; running for 10 min). Handle: `copy:FileStation_17918443788CE649B9`
A busy NAS can go minutes without visible progress; that doesn't mean it's stuck. It keeps running without anything more from you; stopping and starting it again doesn't make it faster. Check again later, or, if the user wants it canceled, call file_task with action="stop" (it may then be partly done).
```

- status: copy | status moved
  0.0 s; status; no note
- status: ended | status moved
  0.0 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}

```text
[+] Copied 1 item(s) to /s/to/:
  a

Total size: 8 KiB
```

- status: copy | status finished
  0.0 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- status: copy | status finished, at the last moment
  29.0 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- status: copy | status finished, slowly
  14.5 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- status: ended | status finished
  0.0 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- status: ended | status gone
  0.0 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- status: ended | status gone once
  0.0 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- status: ended | status gone, slowly
  14.5 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- status: ended | status gone in 9 s
  9.2 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- status: ended | status gone once, then slowly running
  4.5 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- status: ended | status finished, at the last moment
  29.0 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- status: ended | status finished, slowly
  14.5 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- status: an ID without a time | status finished
  0.0 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- status: an ID without a time | status finished, at the last moment
  29.0 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- status: an ID without a time | status finished, slowly
  14.5 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- status: copy | status finished, at the last moment | details slow
  29.0 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- status: copy | status finished | details slow
  0.0 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- status: copy | status finished, slowly | details slow
  14.5 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- status: ended | status finished | details slow
  0.0 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- status: ended | status finished, slowly | details slow
  14.5 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}

```text
ERROR filestation_error, not retryable: Copy files failed: DSM error 1002: Destination error during copy/move on path: /s/a. Part of it may already be in /s/to: DSM doesn't say how much was copied before it stopped, so check there before trying again.
-> Check destination folder exists, user has write permission, and file ownership allows the operation. Files owned by other users (e.g., service accounts) may require admin access.
```

- status: copy | status failed
  0.0 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "error": {"code": 1002, "errors": [{"code": 414, "path": "/s/a"}]}}
- status: ended | status failed
  0.0 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "error": {"code": 1002, "errors": [{"code": 414, "path": "/s/a"}]}}
- status: stop noted | status failed
  0.0 s; status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "error": {"code": 1002, "errors": [{"code": 414, "path": "/s/a"}]}}
- status: stop noted, unsettled | status failed
  0.0 s; status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "error": {"code": 1002, "errors": [{"code": 414, "path": "/s/a"}]}}
- status: stop noted, no progress | status failed
  0.0 s; status; noted -60 s, None, counts None, unsettled, base None, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "error": {"code": 1002, "errors": [{"code": 414, "path": "/s/a"}]}}
- status: stop noted, nothing done then | status failed
  0.0 s; status; noted -60 s, 0 of 8,192 items, 0%, counts (0, 0), settled, base None, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "error": {"code": 1002, "errors": [{"code": 414, "path": "/s/a"}]}}
- status: stop noted, baseline later | status failed
  0.0 s; status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base 1 of 8,192 items, 60%, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "error": {"code": 1002, "errors": [{"code": 414, "path": "/s/a"}]}}
- status: an ID without a time | status failed
  0.0 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "error": {"code": 1002, "errors": [{"code": 414, "path": "/s/a"}]}}
- status: stop noted, 6 min ago | status failed
  0.0 s; status; noted -360 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "error": {"code": 1002, "errors": [{"code": 414, "path": "/s/a"}]}}
- stop: copy | status failed
  0.0 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "error": {"code": 1002, "errors": [{"code": 414, "path": "/s/a"}]}}
- stop: ended | status failed
  0.0 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "error": {"code": 1002, "errors": [{"code": 414, "path": "/s/a"}]}}
- stop: stop noted | status failed
  0.0 s; status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "error": {"code": 1002, "errors": [{"code": 414, "path": "/s/a"}]}}
- stop: stop noted, unsettled | status failed
  0.0 s; status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "error": {"code": 1002, "errors": [{"code": 414, "path": "/s/a"}]}}
- stop: stop noted, no progress | status failed
  0.0 s; status; noted -60 s, None, counts None, unsettled, base None, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "error": {"code": 1002, "errors": [{"code": 414, "path": "/s/a"}]}}
- stop: stop noted, nothing done then | status failed
  0.0 s; status; noted -60 s, 0 of 8,192 items, 0%, counts (0, 0), settled, base None, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "error": {"code": 1002, "errors": [{"code": 414, "path": "/s/a"}]}}
- stop: stop noted, baseline later | status failed
  0.0 s; status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base 1 of 8,192 items, 60%, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "error": {"code": 1002, "errors": [{"code": 414, "path": "/s/a"}]}}
- stop: an ID without a time | status failed
  0.0 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "error": {"code": 1002, "errors": [{"code": 414, "path": "/s/a"}]}}
- stop: stop noted, 6 min ago | status failed
  0.0 s; status; noted -360 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "error": {"code": 1002, "errors": [{"code": 414, "path": "/s/a"}]}}
- stop: copy | status running | stop no answer | then failed
  15.0 s; status, stop, status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "error": {"code": 1002, "errors": [{"code": 414, "path": "/s/a"}]}}
- stop: copy | status running | stop 504 | then failed
  0.0 s; status, stop, status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "error": {"code": 1002, "errors": [{"code": 414, "path": "/s/a"}]}}
- stop: copy | status running | stop 599 | then failed
  0.0 s; status, stop, status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "error": {"code": 1002, "errors": [{"code": 414, "path": "/s/a"}]}}
- stop: copy | status gone | stop no answer | then failed
  16.0 s; status, status, status, stop, status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "error": {"code": 1002, "errors": [{"code": 414, "path": "/s/a"}]}}
- stop: copy | status gone | stop 504 | then failed
  1.0 s; status, status, status, stop, status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "error": {"code": 1002, "errors": [{"code": 414, "path": "/s/a"}]}}
- stop: copy | status gone | stop 599 | then failed
  1.0 s; status, status, status, stop, status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "error": {"code": 1002, "errors": [{"code": 414, "path": "/s/a"}]}}
- stop: copy | status no answer | stop no answer | then failed
  30.0 s; status, stop, status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "error": {"code": 1002, "errors": [{"code": 414, "path": "/s/a"}]}}
- stop: copy | status no answer | stop 504 | then failed
  15.0 s; status, stop, status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "error": {"code": 1002, "errors": [{"code": 414, "path": "/s/a"}]}}
- stop: copy | status no answer | stop 599 | then failed
  15.0 s; status, stop, status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "error": {"code": 1002, "errors": [{"code": 414, "path": "/s/a"}]}}
- stop: copy | status 502 | stop 599 | then failed
  0.0 s; status, stop, status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "error": {"code": 1002, "errors": [{"code": 414, "path": "/s/a"}]}}
- stop: copy | status running, slowly | stop no answer | then failed
  29.5 s; status, stop, status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "error": {"code": 1002, "errors": [{"code": 414, "path": "/s/a"}]}}

```text
ERROR filestation_error, not retryable: Copy files failed: /s/a (DSM error 900: Failed to delete). Part of it may already be in /s/to: DSM doesn't say how much was copied before it stopped, so check there before trying again.
-> Check DSM logs for details.
```

- status: copy | status delete failed
  0.0 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "errors": [{"code": 900, "path": "/s/a"}]}
- status: ended | status delete failed
  0.0 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "errors": [{"code": 900, "path": "/s/a"}]}
- status: stop noted | status delete failed
  0.0 s; status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "errors": [{"code": 900, "path": "/s/a"}]}
- status: stop noted, unsettled | status delete failed
  0.0 s; status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "errors": [{"code": 900, "path": "/s/a"}]}
- status: stop noted, no progress | status delete failed
  0.0 s; status; noted -60 s, None, counts None, unsettled, base None, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "errors": [{"code": 900, "path": "/s/a"}]}
- status: stop noted, nothing done then | status delete failed
  0.0 s; status; noted -60 s, 0 of 8,192 items, 0%, counts (0, 0), settled, base None, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "errors": [{"code": 900, "path": "/s/a"}]}
- status: stop noted, baseline later | status delete failed
  0.0 s; status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base 1 of 8,192 items, 60%, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "errors": [{"code": 900, "path": "/s/a"}]}
- status: an ID without a time | status delete failed
  0.0 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "errors": [{"code": 900, "path": "/s/a"}]}
- status: stop noted, 6 min ago | status delete failed
  0.0 s; status; noted -360 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "errors": [{"code": 900, "path": "/s/a"}]}
- stop: copy | status delete failed
  0.0 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "errors": [{"code": 900, "path": "/s/a"}]}
- stop: ended | status delete failed
  0.0 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "errors": [{"code": 900, "path": "/s/a"}]}
- stop: stop noted | status delete failed
  0.0 s; status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "errors": [{"code": 900, "path": "/s/a"}]}
- stop: stop noted, unsettled | status delete failed
  0.0 s; status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "errors": [{"code": 900, "path": "/s/a"}]}
- stop: stop noted, no progress | status delete failed
  0.0 s; status; noted -60 s, None, counts None, unsettled, base None, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "errors": [{"code": 900, "path": "/s/a"}]}
- stop: stop noted, nothing done then | status delete failed
  0.0 s; status; noted -60 s, 0 of 8,192 items, 0%, counts (0, 0), settled, base None, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "errors": [{"code": 900, "path": "/s/a"}]}
- stop: stop noted, baseline later | status delete failed
  0.0 s; status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base 1 of 8,192 items, 60%, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "errors": [{"code": 900, "path": "/s/a"}]}
- stop: an ID without a time | status delete failed
  0.0 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "errors": [{"code": 900, "path": "/s/a"}]}
- stop: stop noted, 6 min ago | status delete failed
  0.0 s; status; noted -360 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "errors": [{"code": 900, "path": "/s/a"}]}
- stop: copy | status running | stop no answer | then delete failed
  15.0 s; status, stop, status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "errors": [{"code": 900, "path": "/s/a"}]}
- stop: copy | status running | stop 504 | then delete failed
  0.0 s; status, stop, status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "errors": [{"code": 900, "path": "/s/a"}]}
- stop: copy | status running | stop 599 | then delete failed
  0.0 s; status, stop, status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "errors": [{"code": 900, "path": "/s/a"}]}
- stop: copy | status gone | stop no answer | then delete failed
  16.0 s; status, status, status, stop, status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "errors": [{"code": 900, "path": "/s/a"}]}
- stop: copy | status gone | stop 504 | then delete failed
  1.0 s; status, status, status, stop, status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "errors": [{"code": 900, "path": "/s/a"}]}
- stop: copy | status gone | stop 599 | then delete failed
  1.0 s; status, status, status, stop, status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "errors": [{"code": 900, "path": "/s/a"}]}
- stop: copy | status no answer | stop no answer | then delete failed
  30.0 s; status, stop, status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "errors": [{"code": 900, "path": "/s/a"}]}
- stop: copy | status no answer | stop 504 | then delete failed
  15.0 s; status, stop, status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "errors": [{"code": 900, "path": "/s/a"}]}
- stop: copy | status no answer | stop 599 | then delete failed
  15.0 s; status, stop, status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "errors": [{"code": 900, "path": "/s/a"}]}
- stop: copy | status 502 | stop 599 | then delete failed
  0.0 s; status, stop, status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "errors": [{"code": 900, "path": "/s/a"}]}
- stop: copy | status running, slowly | stop no answer | then delete failed
  29.5 s; status, stop, status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "errors": [{"code": 900, "path": "/s/a"}]}

```text
DSM has no task for the copy of /s/a: it may have finished, failed, been stopped or still be running. Call file_task with no handle to see what's running. List /s/to to see what's there; a folder there may be only partly copied.
```

- status: copy | status gone
  1.0 s; status, status, status; no note
- status: copy | status gone, slowly
  14.5 s; status; no note
- status: copy | status gone in 9 s
  18.9 s; status, status; no note
- status: an ID without a time | status gone
  1.0 s; status, status, status; no note
- status: an ID without a time | status gone, slowly
  14.5 s; status; no note
- status: an ID without a time | status gone in 9 s
  18.9 s; status, status; no note

```text
Still moving on the NAS: /s/a to /s/to/ (1 of 8,192 items, 50%; running for 10 min). Handle: `move:FileStation_17918443788CE649B9`
A busy NAS can go minutes without visible progress; that doesn't mean it's stuck. It keeps running without anything more from you; stopping and starting it again doesn't make it faster. Check again later, or, if the user wants it canceled, call file_task with action="stop" (it may then be partly done).
Already moved before this task: /s/b.
Skipped in whole or in part, as an item of that name is already at the destination (not compared): /s/c. A skipped file is still at the source; a skipped folder keeps the items skipped. Pass overwrite=true to replace them, unless what's there came from this or an earlier call of yours: that would replace it, possibly with no copy in the recycle bin.
```

- status: move, others before it | status running
  0.0 s; status; no note
- status: move, others before it | status gone once
  0.5 s; status, status; no note
- status: move, others before it | status gone once, then slowly running
  19.5 s; status, status; no note
- status: move, others before it | status running, slowly
  14.5 s; status; no note
- status: move, others before it | status expired, logged in
  0.0 s; status, login, status; no note

```text
Still moving on the NAS: /s/a to /s/to/ (counting items; running for 10 min). Handle: `move:FileStation_17918443788CE649B9`
A busy NAS can go minutes without visible progress; that doesn't mean it's stuck. It keeps running without anything more from you; stopping and starting it again doesn't make it faster. Check again later, or, if the user wants it canceled, call file_task with action="stop" (it may then be partly done).
Already moved before this task: /s/b.
Skipped in whole or in part, as an item of that name is already at the destination (not compared): /s/c. A skipped file is still at the source; a skipped folder keeps the items skipped. Pass overwrite=true to replace them, unless what's there came from this or an earlier call of yours: that would replace it, possibly with no copy in the recycle bin.
```

- status: move, others before it | status running, no counts
  0.0 s; status; no note

```text
Still moving on the NAS: /s/a to /s/to/ (0 of 8,192 items, 0%; running for 10 min). Handle: `move:FileStation_17918443788CE649B9`
A busy NAS can go minutes without visible progress; that doesn't mean it's stuck. It keeps running without anything more from you; stopping and starting it again doesn't make it faster. Check again later, or, if the user wants it canceled, call file_task with action="stop" (it may then be partly done).
Already moved before this task: /s/b.
Skipped in whole or in part, as an item of that name is already at the destination (not compared): /s/c. A skipped file is still at the source; a skipped folder keeps the items skipped. Pass overwrite=true to replace them, unless what's there came from this or an earlier call of yours: that would replace it, possibly with no copy in the recycle bin.
```

- status: move, others before it | status running, nothing done yet
  0.0 s; status; no note

```text
Still moving on the NAS: /s/a to /s/to/ (1 of 8,192 items, 75%; running for 10 min). Handle: `move:FileStation_17918443788CE649B9`
A busy NAS can go minutes without visible progress; that doesn't mean it's stuck. It keeps running without anything more from you; stopping and starting it again doesn't make it faster. Check again later, or, if the user wants it canceled, call file_task with action="stop" (it may then be partly done).
Already moved before this task: /s/b.
Skipped in whole or in part, as an item of that name is already at the destination (not compared): /s/c. A skipped file is still at the source; a skipped folder keeps the items skipped. Pass overwrite=true to replace them, unless what's there came from this or an earlier call of yours: that would replace it, possibly with no copy in the recycle bin.
```

- status: move, others before it | status moved
  0.0 s; status; no note

```text
[!] Moved 1 item(s) to /s/to/:
  a

Total size: 8 KiB

Moved sources removed from /s/: a.

Already moved before this task: /s/b.

Before this task: Skipped in whole or in part, as an item of that name is already at the destination (not compared): /s/c. A skipped file is still at the source; a skipped folder keeps the items skipped. Pass overwrite=true to replace them, unless what's there came from this or an earlier call of yours: that would replace it, possibly with no copy in the recycle bin.
```

- status: move, others before it | status finished
  0.0 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- status: move, others before it | status finished, at the last moment
  29.0 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- status: move, others before it | status finished, slowly
  14.5 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- status: move, others before it | status finished, at the last moment | details slow
  29.0 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}

```text
ERROR filestation_error, not retryable: Move files failed: DSM error 1002: Destination error during copy/move on path: /s/a. Part of it may already be in /s/to, and some of the source items may already be gone: DSM doesn't say how much was moved before it stopped, so check there before trying again. Already moved before this failure: /s/b. Skipped in whole or in part, as an item of that name is already at the destination (not compared): /s/c. A skipped file is still at the source; a skipped folder keeps the items skipped. Pass overwrite=true to replace them, unless what's there came from this or an earlier call of yours: that would replace it, possibly with no copy in the recycle bin.
-> Check destination folder exists, user has write permission, and file ownership allows the operation. Files owned by other users (e.g., service accounts) may require admin access.
```

- status: move, others before it | status failed
  0.0 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "error": {"code": 1002, "errors": [{"code": 414, "path": "/s/a"}]}}
- stop: move, others before it | status failed
  0.0 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "error": {"code": 1002, "errors": [{"code": 414, "path": "/s/a"}]}}

```text
ERROR filestation_error, not retryable: Move files failed: /s/a (DSM error 900: Failed to delete). Part of it may already be in /s/to, and some of the source items may already be gone: DSM doesn't say how much was moved before it stopped, so check there before trying again. Already moved before this failure: /s/b. Skipped in whole or in part, as an item of that name is already at the destination (not compared): /s/c. A skipped file is still at the source; a skipped folder keeps the items skipped. Pass overwrite=true to replace them, unless what's there came from this or an earlier call of yours: that would replace it, possibly with no copy in the recycle bin.
-> Check DSM logs for details.
```

- status: move, others before it | status delete failed
  0.0 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "errors": [{"code": 900, "path": "/s/a"}]}
- stop: move, others before it | status delete failed
  0.0 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "errors": [{"code": 900, "path": "/s/a"}]}

```text
DSM has no task for the move of /s/a: it may have finished, failed, been stopped or still be running. Call file_task with no handle to see what's running.
List these to see what's there (a folder there may be only partly moved):
  /s/a
  /s/to
Already moved before this task: /s/b.
Skipped in whole or in part, as an item of that name is already at the destination (not compared): /s/c. A skipped file is still at the source; a skipped folder keeps the items skipped. Pass overwrite=true to replace them, unless what's there came from this or an earlier call of yours: that would replace it, possibly with no copy in the recycle bin.
```

- status: move, others before it | status gone
  1.0 s; status, status, status; no note
- status: move, others before it | status gone, slowly
  14.5 s; status; no note
- status: move, others before it | status gone in 9 s
  18.9 s; status, status; no note

```text
ERROR unavailable, retryable: Check task failed for `move:FileStation_17918443788CE649B9`: SYNO.FileStation.CopyMove status: the reply's data isn't an object.
-> Call file_task with this handle to see whether the task is still running, or list the path to see what's left.
```

- status: move, others before it | status no data
  0.0 s; status; no note

```text
ERROR timeout, retryable: Check task failed: DSM didn't answer the status request for `move:FileStation_17918443788CE649B9` (ReadTimeout).
-> Call file_task with this handle to see whether the task is still running, or list the path to see what's left.
```

- status: move, others before it | status no answer
  30.0 s; status; no note

```text
ERROR unavailable, retryable: Check task failed: DSM couldn't be reached for the status request for `move:FileStation_17918443788CE649B9` (ConnectError: refused).
-> Call file_task with this handle to see whether the task is still running, or list the path to see what's left.
```

- status: move, others before it | status no connection
  0.0 s; status; no note

```text
ERROR unavailable, retryable: Check task failed: DSM lost the connection during the status request for `move:FileStation_17918443788CE649B9` (ReadError).
-> Call file_task with this handle to see whether the task is still running, or list the path to see what's left.
```

- status: move, others before it | status dropped
  0.0 s; status, status; no note

```text
ERROR unavailable, retryable: Check task failed for `move:FileStation_17918443788CE649B9`: SYNO.FileStation.CopyMove/status: DSM answered HTTP 500.
-> DSM, or a proxy in front of it, had a server error. Try again shortly; if it keeps happening, run 'mcp-synology check --config <your config file>' (with no config file, set SYNOLOGY_HOST and SYNOLOGY_HTTPS, and SYNOLOGY_PORT if it isn't DSM's default, to what the server has, and leave out --config). Call file_task with this handle to see whether the task is still running, or list the path to see what's left.
```

- status: move, others before it | status 500
  0.0 s; status; no note

```text
ERROR unavailable, retryable: Check task failed for `move:FileStation_17918443788CE649B9`: SYNO.FileStation.CopyMove/status: DSM answered HTTP 502.
-> DSM, or a proxy in front of it, had a server error. Try again shortly; if it keeps happening, run 'mcp-synology check --config <your config file>' (with no config file, set SYNOLOGY_HOST and SYNOLOGY_HTTPS, and SYNOLOGY_PORT if it isn't DSM's default, to what the server has, and leave out --config). Call file_task with this handle to see whether the task is still running, or list the path to see what's left.
```

- status: move, others before it | status 502
  0.0 s; status; no note

```text
ERROR unavailable, not retryable: Check task failed for `move:FileStation_17918443788CE649B9`: SYNO.FileStation.CopyMove/status: DSM answered HTTP 403.
-> Run 'mcp-synology check --config <your config file>' (with no config file, set SYNOLOGY_HOST and SYNOLOGY_HTTPS, and SYNOLOGY_PORT if it isn't DSM's default, to what the server has, and leave out --config) to verify the host, port and https settings. Call file_task with this handle to see whether the task is still running, or list the path to see what's left.
```

- status: move, others before it | status 403
  0.0 s; status; no note

```text
ERROR unavailable, not retryable: Check task failed for `move:FileStation_17918443788CE649B9`: SYNO.FileStation.CopyMove/status: DSM rejected the request with HTTP 414 (Request-URI Too Large).
-> Something in front of the NAS (a reverse proxy) refused this short request: check its URL length limit. Call file_task with this handle to see whether the task is still running, or list the path to see what's left.
```

- status: move, others before it | status 414
  0.0 s; status; no note

```text
ERROR unavailable, retryable: Check task failed for `move:FileStation_17918443788CE649B9`: SYNO.FileStation.CopyMove/status: the answer wasn't a DSM reply (Content-Type text/html).
-> A reverse proxy or captive portal in front of the NAS may be answering instead of DSM (a login page, say). Try again shortly; if it keeps happening, check what's in front of the NAS, and run 'mcp-synology check --config <your config file>' (with no config file, set SYNOLOGY_HOST and SYNOLOGY_HTTPS, and SYNOLOGY_PORT if it isn't DSM's default, to what the server has, and leave out --config). Call file_task with this handle to see whether the task is still running, or list the path to see what's left.
```

- status: move, others before it | status a page
  0.0 s; status; no note

```text
ERROR unavailable, retryable: Check task failed for `move:FileStation_17918443788CE649B9`: SYNO.API.Auth/login: DSM answered HTTP 502.
-> Call file_task with this handle to see whether the task is still running, or list the path to see what's left.
```

- status: move, others before it | status expired, login 502
  0.0 s; status, login; no note

```text
ERROR timeout, retryable: Check task failed: DSM couldn't be reached for the status request for `move:FileStation_17918443788CE649B9` (ConnectTimeout: logging in again took over 45 s).
-> Call file_task with this handle to see whether the task is still running, or list the path to see what's left.
```

- status: move, others before it | status expired, login silent
  45.0 s; status, login; no note

```text
Still deleting on the NAS: /s/a (1 of 8,192 items, 50%; running for 10 min). Handle: `delete:FileStation_17918443788CE649B9`
Progress counts finished items, and one large file can take many minutes on a busy NAS, so a count that hasn't moved doesn't mean it's stuck. It keeps running without anything more from you; stopping and starting it again doesn't make it faster. Check again later, or, if the user wants it canceled, call file_task with action="stop" (it may then be partly done).
```

- status: delete | status running
  0.0 s; status; no note
- status: delete | status gone once
  0.5 s; status, status; no note
- status: delete | status gone once, then slowly running
  19.5 s; status, status; no note
- status: delete | status running, slowly
  14.5 s; status; no note
- status: delete | status expired, logged in
  0.0 s; status, login, status; no note
- status: delete, not recursive | status running
  0.0 s; status; no note
- status: delete, not recursive | status gone once
  0.5 s; status, status; no note
- status: delete, not recursive | status gone once, then slowly running
  19.5 s; status, status; no note
- status: delete, not recursive | status running, slowly
  14.5 s; status; no note
- status: delete, not recursive | status expired, logged in
  0.0 s; status, login, status; no note
- status: delete, bin known | status running
  0.0 s; status; no note
- status: delete, bin known | status gone once
  0.5 s; status, status; no note
- status: delete, bin known | status gone once, then slowly running
  19.5 s; status, status; no note
- status: delete, bin known | status running, slowly
  14.5 s; status; no note
- status: delete, bin known | status expired, logged in
  0.0 s; status, login, status; no note

```text
Still deleting on the NAS: /s/a (counting items; running for 10 min). Handle: `delete:FileStation_17918443788CE649B9`
Progress counts finished items, and one large file can take many minutes on a busy NAS, so a count that hasn't moved doesn't mean it's stuck. It keeps running without anything more from you; stopping and starting it again doesn't make it faster. Check again later, or, if the user wants it canceled, call file_task with action="stop" (it may then be partly done).
```

- status: delete | status running, no counts
  0.0 s; status; no note
- status: delete, not recursive | status running, no counts
  0.0 s; status; no note
- status: delete, bin known | status running, no counts
  0.0 s; status; no note

```text
Still deleting on the NAS: /s/a (0 of 8,192 items, 0%; running for 10 min). Handle: `delete:FileStation_17918443788CE649B9`
Progress counts finished items, and one large file can take many minutes on a busy NAS, so a count that hasn't moved doesn't mean it's stuck. It keeps running without anything more from you; stopping and starting it again doesn't make it faster. Check again later, or, if the user wants it canceled, call file_task with action="stop" (it may then be partly done).
```

- status: delete | status running, nothing done yet
  0.0 s; status; no note
- status: delete, not recursive | status running, nothing done yet
  0.0 s; status; no note
- status: delete, bin known | status running, nothing done yet
  0.0 s; status; no note

```text
Still deleting on the NAS: /s/a (1 of 8,192 items, 75%; running for 10 min). Handle: `delete:FileStation_17918443788CE649B9`
Progress counts finished items, and one large file can take many minutes on a busy NAS, so a count that hasn't moved doesn't mean it's stuck. It keeps running without anything more from you; stopping and starting it again doesn't make it faster. Check again later, or, if the user wants it canceled, call file_task with action="stop" (it may then be partly done).
```

- status: delete | status moved
  0.0 s; status; no note
- status: delete, not recursive | status moved
  0.0 s; status; no note
- status: delete, bin known | status moved
  0.0 s; status; no note

```text
[+] Deleted 1 item(s):
  /s/a

Recycle bin is enabled on /s — files can be recovered with list_recycle_bin and restore_from_recycle_bin. Empty folders aren't kept in the bin.
```

- status: delete | status finished
  0.0 s; status, List list; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- status: delete | status finished, at the last moment
  29.0 s; status, List list; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- status: delete | status finished, slowly
  14.5 s; status, List list; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- status: delete, not recursive | status finished
  0.0 s; status, List list; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- status: delete, not recursive | status finished, at the last moment
  29.0 s; status, List list; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- status: delete, not recursive | status finished, slowly
  14.5 s; status, List list; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- status: delete, bin known | status finished
  0.0 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- status: delete, bin known | status finished, at the last moment
  29.0 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- status: delete, bin known | status finished, slowly
  14.5 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}

```text
ERROR filestation_error, not retryable: Delete files failed: DSM error code 1002 on path: /s/a.
-> Check destination folder exists, user has write permission, and file ownership allows the operation. Files owned by other users (e.g., service accounts) may require admin access.
```

- status: delete | status failed
  0.0 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "error": {"code": 1002, "errors": [{"code": 414, "path": "/s/a"}]}}
- status: delete, not recursive | status failed
  0.0 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "error": {"code": 1002, "errors": [{"code": 414, "path": "/s/a"}]}}
- status: delete, bin known | status failed
  0.0 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "error": {"code": 1002, "errors": [{"code": 414, "path": "/s/a"}]}}
- status: delete, stop noted | status failed
  0.0 s; status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "error": {"code": 1002, "errors": [{"code": 414, "path": "/s/a"}]}}
- stop: delete | status failed
  0.0 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "error": {"code": 1002, "errors": [{"code": 414, "path": "/s/a"}]}}
- stop: delete, not recursive | status failed
  0.0 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "error": {"code": 1002, "errors": [{"code": 414, "path": "/s/a"}]}}
- stop: delete, bin known | status failed
  0.0 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "error": {"code": 1002, "errors": [{"code": 414, "path": "/s/a"}]}}
- stop: delete, stop noted | status failed
  0.0 s; status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "error": {"code": 1002, "errors": [{"code": 414, "path": "/s/a"}]}}

```text
ERROR filestation_error, not retryable: Delete files failed: /s/a (DSM error 900).
-> Check DSM logs for details.
```

- status: delete | status delete failed
  0.0 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "errors": [{"code": 900, "path": "/s/a"}]}
- status: delete, bin known | status delete failed
  0.0 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "errors": [{"code": 900, "path": "/s/a"}]}
- status: delete, stop noted | status delete failed
  0.0 s; status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "errors": [{"code": 900, "path": "/s/a"}]}
- stop: delete | status delete failed
  0.0 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "errors": [{"code": 900, "path": "/s/a"}]}
- stop: delete, bin known | status delete failed
  0.0 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "errors": [{"code": 900, "path": "/s/a"}]}
- stop: delete, stop noted | status delete failed
  0.0 s; status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "errors": [{"code": 900, "path": "/s/a"}]}

```text
DSM has no task for the delete of /s/a: it may have finished, failed, been stopped or still be running. Call file_task with no handle to see what's running. List the path to see what's left.
```

- status: delete | status gone
  1.0 s; status, status, status; no note
- status: delete | status gone, slowly
  14.5 s; status; no note
- status: delete | status gone in 9 s
  18.9 s; status, status; no note
- status: delete, not recursive | status gone
  1.0 s; status, status, status; no note
- status: delete, not recursive | status gone, slowly
  14.5 s; status; no note
- status: delete, not recursive | status gone in 9 s
  18.9 s; status, status; no note
- status: delete, bin known | status gone
  1.0 s; status, status, status; no note
- status: delete, bin known | status gone, slowly
  14.5 s; status; no note
- status: delete, bin known | status gone in 9 s
  18.9 s; status, status; no note

```text
ERROR unavailable, retryable: Check task failed for `delete:FileStation_17918443788CE649B9`: SYNO.FileStation.Delete status: the reply's data isn't an object.
-> Call file_task with this handle to see whether the task is still running, or list the path to see what's left.
```

- status: delete | status no data
  0.0 s; status; no note
- status: delete, not recursive | status no data
  0.0 s; status; no note
- status: delete, bin known | status no data
  0.0 s; status; no note
- status: delete of two | status no data
  0.0 s; status; no note
- status: delete, stop noted | status no data
  0.0 s; status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None

```text
ERROR timeout, retryable: Check task failed: DSM didn't answer the status request for `delete:FileStation_17918443788CE649B9` (ReadTimeout).
-> Call file_task with this handle to see whether the task is still running, or list the path to see what's left.
```

- status: delete | status no answer
  30.0 s; status; no note
- status: delete, not recursive | status no answer
  30.0 s; status; no note
- status: delete, bin known | status no answer
  30.0 s; status; no note
- status: delete of two | status no answer
  30.0 s; status; no note
- status: delete, stop noted | status no answer
  30.0 s; status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None

```text
ERROR unavailable, retryable: Check task failed: DSM couldn't be reached for the status request for `delete:FileStation_17918443788CE649B9` (ConnectError: refused).
-> Call file_task with this handle to see whether the task is still running, or list the path to see what's left.
```

- status: delete | status no connection
  0.0 s; status; no note
- status: delete, not recursive | status no connection
  0.0 s; status; no note
- status: delete, bin known | status no connection
  0.0 s; status; no note
- status: delete of two | status no connection
  0.0 s; status; no note
- status: delete, stop noted | status no connection
  0.0 s; status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None

```text
ERROR unavailable, retryable: Check task failed: DSM lost the connection during the status request for `delete:FileStation_17918443788CE649B9` (ReadError).
-> Call file_task with this handle to see whether the task is still running, or list the path to see what's left.
```

- status: delete | status dropped
  0.0 s; status, status; no note
- status: delete, not recursive | status dropped
  0.0 s; status, status; no note
- status: delete, bin known | status dropped
  0.0 s; status, status; no note
- status: delete of two | status dropped
  0.0 s; status, status; no note
- status: delete, stop noted | status dropped
  0.0 s; status, status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None

```text
ERROR unavailable, retryable: Check task failed for `delete:FileStation_17918443788CE649B9`: SYNO.FileStation.Delete/status: DSM answered HTTP 500.
-> DSM, or a proxy in front of it, had a server error. Try again shortly; if it keeps happening, run 'mcp-synology check --config <your config file>' (with no config file, set SYNOLOGY_HOST and SYNOLOGY_HTTPS, and SYNOLOGY_PORT if it isn't DSM's default, to what the server has, and leave out --config). Call file_task with this handle to see whether the task is still running, or list the path to see what's left.
```

- status: delete | status 500
  0.0 s; status; no note
- status: delete, not recursive | status 500
  0.0 s; status; no note
- status: delete, bin known | status 500
  0.0 s; status; no note
- status: delete of two | status 500
  0.0 s; status; no note
- status: delete, stop noted | status 500
  0.0 s; status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None

```text
ERROR unavailable, retryable: Check task failed for `delete:FileStation_17918443788CE649B9`: SYNO.FileStation.Delete/status: DSM answered HTTP 502.
-> DSM, or a proxy in front of it, had a server error. Try again shortly; if it keeps happening, run 'mcp-synology check --config <your config file>' (with no config file, set SYNOLOGY_HOST and SYNOLOGY_HTTPS, and SYNOLOGY_PORT if it isn't DSM's default, to what the server has, and leave out --config). Call file_task with this handle to see whether the task is still running, or list the path to see what's left.
```

- status: delete | status 502
  0.0 s; status; no note
- status: delete, not recursive | status 502
  0.0 s; status; no note
- status: delete, bin known | status 502
  0.0 s; status; no note
- status: delete of two | status 502
  0.0 s; status; no note
- status: delete, stop noted | status 502
  0.0 s; status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None

```text
ERROR unavailable, not retryable: Check task failed for `delete:FileStation_17918443788CE649B9`: SYNO.FileStation.Delete/status: DSM answered HTTP 403.
-> Run 'mcp-synology check --config <your config file>' (with no config file, set SYNOLOGY_HOST and SYNOLOGY_HTTPS, and SYNOLOGY_PORT if it isn't DSM's default, to what the server has, and leave out --config) to verify the host, port and https settings. Call file_task with this handle to see whether the task is still running, or list the path to see what's left.
```

- status: delete | status 403
  0.0 s; status; no note
- status: delete, not recursive | status 403
  0.0 s; status; no note
- status: delete, bin known | status 403
  0.0 s; status; no note
- status: delete of two | status 403
  0.0 s; status; no note
- status: delete, stop noted | status 403
  0.0 s; status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None

```text
ERROR unavailable, not retryable: Check task failed for `delete:FileStation_17918443788CE649B9`: SYNO.FileStation.Delete/status: DSM rejected the request with HTTP 414 (Request-URI Too Large).
-> Something in front of the NAS (a reverse proxy) refused this short request: check its URL length limit. Call file_task with this handle to see whether the task is still running, or list the path to see what's left.
```

- status: delete | status 414
  0.0 s; status; no note
- status: delete, not recursive | status 414
  0.0 s; status; no note
- status: delete, bin known | status 414
  0.0 s; status; no note
- status: delete of two | status 414
  0.0 s; status; no note
- status: delete, stop noted | status 414
  0.0 s; status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None

```text
ERROR unavailable, retryable: Check task failed for `delete:FileStation_17918443788CE649B9`: SYNO.FileStation.Delete/status: the answer wasn't a DSM reply (Content-Type text/html).
-> A reverse proxy or captive portal in front of the NAS may be answering instead of DSM (a login page, say). Try again shortly; if it keeps happening, check what's in front of the NAS, and run 'mcp-synology check --config <your config file>' (with no config file, set SYNOLOGY_HOST and SYNOLOGY_HTTPS, and SYNOLOGY_PORT if it isn't DSM's default, to what the server has, and leave out --config). Call file_task with this handle to see whether the task is still running, or list the path to see what's left.
```

- status: delete | status a page
  0.0 s; status; no note
- status: delete, not recursive | status a page
  0.0 s; status; no note
- status: delete, bin known | status a page
  0.0 s; status; no note
- status: delete of two | status a page
  0.0 s; status; no note
- status: delete, stop noted | status a page
  0.0 s; status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None

```text
ERROR unavailable, retryable: Check task failed for `delete:FileStation_17918443788CE649B9`: SYNO.API.Auth/login: DSM answered HTTP 502.
-> Call file_task with this handle to see whether the task is still running, or list the path to see what's left.
```

- status: delete | status expired, login 502
  0.0 s; status, login; no note
- status: delete, not recursive | status expired, login 502
  0.0 s; status, login; no note
- status: delete, bin known | status expired, login 502
  0.0 s; status, login; no note
- status: delete of two | status expired, login 502
  0.0 s; status, login; no note
- status: delete, stop noted | status expired, login 502
  0.0 s; status, login; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None

```text
ERROR timeout, retryable: Check task failed: DSM couldn't be reached for the status request for `delete:FileStation_17918443788CE649B9` (ConnectTimeout: logging in again took over 45 s).
-> Call file_task with this handle to see whether the task is still running, or list the path to see what's left.
```

- status: delete | status expired, login silent
  45.0 s; status, login; no note
- status: delete, not recursive | status expired, login silent
  45.0 s; status, login; no note
- status: delete, bin known | status expired, login silent
  45.0 s; status, login; no note
- status: delete of two | status expired, login silent
  45.0 s; status, login; no note
- status: delete, stop noted | status expired, login silent
  45.0 s; status, login; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None

```text
ERROR filestation_error, not retryable: Delete files failed: /s/a (DSM error 900).
-> A folder that isn't empty can't be deleted with recursive=false; pass recursive=true to delete it with its contents. Check DSM logs for details.
```

- status: delete, not recursive | status delete failed
  0.0 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "errors": [{"code": 900, "path": "/s/a"}]}
- stop: delete, not recursive | status delete failed
  0.0 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "errors": [{"code": 900, "path": "/s/a"}]}

```text
Still deleting on the NAS: 2 items (1 of 8,192 items, 50%; running for 10 min). Handle: `delete:FileStation_17918443788CE649B9`
Progress counts finished items, and one large file can take many minutes on a busy NAS, so a count that hasn't moved doesn't mean it's stuck. It keeps running without anything more from you; stopping and starting it again doesn't make it faster. Check again later, or, if the user wants it canceled, call file_task with action="stop" (it may then be partly done).
Its items:
  /s/a
  /s/b
```

- status: delete of two | status running
  0.0 s; status; no note
- status: delete of two | status gone once
  0.5 s; status, status; no note
- status: delete of two | status gone once, then slowly running
  19.5 s; status, status; no note
- status: delete of two | status running, slowly
  14.5 s; status; no note
- status: delete of two | status expired, logged in
  0.0 s; status, login, status; no note

```text
Still deleting on the NAS: 2 items (counting items; running for 10 min). Handle: `delete:FileStation_17918443788CE649B9`
Progress counts finished items, and one large file can take many minutes on a busy NAS, so a count that hasn't moved doesn't mean it's stuck. It keeps running without anything more from you; stopping and starting it again doesn't make it faster. Check again later, or, if the user wants it canceled, call file_task with action="stop" (it may then be partly done).
Its items:
  /s/a
  /s/b
```

- status: delete of two | status running, no counts
  0.0 s; status; no note

```text
Still deleting on the NAS: 2 items (0 of 8,192 items, 0%; running for 10 min). Handle: `delete:FileStation_17918443788CE649B9`
Progress counts finished items, and one large file can take many minutes on a busy NAS, so a count that hasn't moved doesn't mean it's stuck. It keeps running without anything more from you; stopping and starting it again doesn't make it faster. Check again later, or, if the user wants it canceled, call file_task with action="stop" (it may then be partly done).
Its items:
  /s/a
  /s/b
```

- status: delete of two | status running, nothing done yet
  0.0 s; status; no note

```text
Still deleting on the NAS: 2 items (1 of 8,192 items, 75%; running for 10 min). Handle: `delete:FileStation_17918443788CE649B9`
Progress counts finished items, and one large file can take many minutes on a busy NAS, so a count that hasn't moved doesn't mean it's stuck. It keeps running without anything more from you; stopping and starting it again doesn't make it faster. Check again later, or, if the user wants it canceled, call file_task with action="stop" (it may then be partly done).
Its items:
  /s/a
  /s/b
```

- status: delete of two | status moved
  0.0 s; status; no note

```text
Delete finished: 2 items processed.
List the path to see the details.
Its items:
  /s/a
  /s/b
```

- status: delete of two | status finished
  0.0 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- status: delete of two | status finished, at the last moment
  29.0 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- status: delete of two | status finished, slowly
  14.5 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}

```text
Delete finished: 2 items processed.
DSM reported errors: task (DSM error 1002: Destination error during copy/move).
List the path to see the details.
Its items:
  /s/a
  /s/b
```

- status: delete of two | status failed
  0.0 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "error": {"code": 1002, "errors": [{"code": 414, "path": "/s/a"}]}}

```text
Delete finished: 2 items processed.
DSM reported errors: /s/a (DSM error 900: Failed to delete).
List the path to see the details.
Its items:
  /s/a
  /s/b
```

- status: delete of two | status delete failed
  0.0 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "errors": [{"code": 900, "path": "/s/a"}]}

```text
DSM has no task for the delete of 2 items (listed last): it may have finished, failed, been stopped or still be running. Call file_task with no handle to see what's running. List the path to see what's left.
Its items:
  /s/a
  /s/b
```

- status: delete of two | status gone
  1.0 s; status, status, status; no note
- status: delete of two | status gone, slowly
  14.5 s; status; no note
- status: delete of two | status gone in 9 s
  18.9 s; status, status; no note

```text
Still restoring on the NAS: /s/#recycle/a to /s/to/ (1 of 8,192 items, 50%; running for 10 min). Handle: `restore:FileStation_17918443788CE649B9`
A busy NAS can go minutes without visible progress; that doesn't mean it's stuck. It keeps running without anything more from you; stopping and starting it again doesn't make it faster. Check again later, or, if the user wants it canceled, call file_task with action="stop" (it may then be partly done).
```

- status: restore | status running
  0.0 s; status; no note
- status: restore | status gone once
  0.5 s; status, status; no note
- status: restore | status gone once, then slowly running
  19.5 s; status, status; no note
- status: restore | status running, slowly
  14.5 s; status; no note
- status: restore | status expired, logged in
  0.0 s; status, login, status; no note

```text
Still restoring on the NAS: /s/#recycle/a to /s/to/ (counting items; running for 10 min). Handle: `restore:FileStation_17918443788CE649B9`
A busy NAS can go minutes without visible progress; that doesn't mean it's stuck. It keeps running without anything more from you; stopping and starting it again doesn't make it faster. Check again later, or, if the user wants it canceled, call file_task with action="stop" (it may then be partly done).
```

- status: restore | status running, no counts
  0.0 s; status; no note

```text
Still restoring on the NAS: /s/#recycle/a to /s/to/ (0 of 8,192 items, 0%; running for 10 min). Handle: `restore:FileStation_17918443788CE649B9`
A busy NAS can go minutes without visible progress; that doesn't mean it's stuck. It keeps running without anything more from you; stopping and starting it again doesn't make it faster. Check again later, or, if the user wants it canceled, call file_task with action="stop" (it may then be partly done).
```

- status: restore | status running, nothing done yet
  0.0 s; status; no note

```text
Still restoring on the NAS: /s/#recycle/a to /s/to/ (1 of 8,192 items, 75%; running for 10 min). Handle: `restore:FileStation_17918443788CE649B9`
A busy NAS can go minutes without visible progress; that doesn't mean it's stuck. It keeps running without anything more from you; stopping and starting it again doesn't make it faster. Check again later, or, if the user wants it canceled, call file_task with action="stop" (it may then be partly done).
```

- status: restore | status moved
  0.0 s; status; no note

```text
[+] Restored from /s recycle bin: 1 item(s) to /s/to/:
  a

Total size: 8 KiB

Restored items removed from /s/#recycle/: a.
```

- status: restore | status finished
  0.0 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- status: restore | status finished, at the last moment
  29.0 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- status: restore | status finished, slowly
  14.5 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}

```text
ERROR filestation_error, not retryable: Restore files failed: DSM error 1002: Destination error during copy/move on path: /s/#recycle/a. Part of it may already be in /s/to, and some of the source items may already be gone: DSM doesn't say how much was restored before it stopped, so check there before trying again.
-> Check destination folder exists, user has write permission, and file ownership allows the operation. Files owned by other users (e.g., service accounts) may require admin access.
```

- status: restore | status failed
  0.0 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "error": {"code": 1002, "errors": [{"code": 414, "path": "/s/a"}]}}
- stop: restore | status failed
  0.0 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "error": {"code": 1002, "errors": [{"code": 414, "path": "/s/a"}]}}

```text
ERROR filestation_error, not retryable: Restore files failed: /s/a (DSM error 900: Failed to delete). Part of it may already be in /s/to, and some of the source items may already be gone: DSM doesn't say how much was restored before it stopped, so check there before trying again.
-> Check DSM logs for details.
```

- status: restore | status delete failed
  0.0 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "errors": [{"code": 900, "path": "/s/a"}]}
- stop: restore | status delete failed
  0.0 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "errors": [{"code": 900, "path": "/s/a"}]}

```text
DSM has no task for the restore of /s/#recycle/a: it may have finished, failed, been stopped or still be running. Call file_task with no handle to see what's running.
List these to see what's there (a folder there may be only partly restored):
  /s/#recycle/a
  /s/to
```

- status: restore | status gone
  1.0 s; status, status, status; no note
- status: restore | status gone, slowly
  14.5 s; status; no note
- status: restore | status gone in 9 s
  18.9 s; status, status; no note

```text
ERROR unavailable, retryable: Check task failed for `restore:FileStation_17918443788CE649B9`: SYNO.FileStation.CopyMove status: the reply's data isn't an object.
-> Call file_task with this handle to see whether the task is still running, or list the path to see what's left.
```

- status: restore | status no data
  0.0 s; status; no note

```text
ERROR timeout, retryable: Check task failed: DSM didn't answer the status request for `restore:FileStation_17918443788CE649B9` (ReadTimeout).
-> Call file_task with this handle to see whether the task is still running, or list the path to see what's left.
```

- status: restore | status no answer
  30.0 s; status; no note

```text
ERROR unavailable, retryable: Check task failed: DSM couldn't be reached for the status request for `restore:FileStation_17918443788CE649B9` (ConnectError: refused).
-> Call file_task with this handle to see whether the task is still running, or list the path to see what's left.
```

- status: restore | status no connection
  0.0 s; status; no note

```text
ERROR unavailable, retryable: Check task failed: DSM lost the connection during the status request for `restore:FileStation_17918443788CE649B9` (ReadError).
-> Call file_task with this handle to see whether the task is still running, or list the path to see what's left.
```

- status: restore | status dropped
  0.0 s; status, status; no note

```text
ERROR unavailable, retryable: Check task failed for `restore:FileStation_17918443788CE649B9`: SYNO.FileStation.CopyMove/status: DSM answered HTTP 500.
-> DSM, or a proxy in front of it, had a server error. Try again shortly; if it keeps happening, run 'mcp-synology check --config <your config file>' (with no config file, set SYNOLOGY_HOST and SYNOLOGY_HTTPS, and SYNOLOGY_PORT if it isn't DSM's default, to what the server has, and leave out --config). Call file_task with this handle to see whether the task is still running, or list the path to see what's left.
```

- status: restore | status 500
  0.0 s; status; no note

```text
ERROR unavailable, retryable: Check task failed for `restore:FileStation_17918443788CE649B9`: SYNO.FileStation.CopyMove/status: DSM answered HTTP 502.
-> DSM, or a proxy in front of it, had a server error. Try again shortly; if it keeps happening, run 'mcp-synology check --config <your config file>' (with no config file, set SYNOLOGY_HOST and SYNOLOGY_HTTPS, and SYNOLOGY_PORT if it isn't DSM's default, to what the server has, and leave out --config). Call file_task with this handle to see whether the task is still running, or list the path to see what's left.
```

- status: restore | status 502
  0.0 s; status; no note

```text
ERROR unavailable, not retryable: Check task failed for `restore:FileStation_17918443788CE649B9`: SYNO.FileStation.CopyMove/status: DSM answered HTTP 403.
-> Run 'mcp-synology check --config <your config file>' (with no config file, set SYNOLOGY_HOST and SYNOLOGY_HTTPS, and SYNOLOGY_PORT if it isn't DSM's default, to what the server has, and leave out --config) to verify the host, port and https settings. Call file_task with this handle to see whether the task is still running, or list the path to see what's left.
```

- status: restore | status 403
  0.0 s; status; no note

```text
ERROR unavailable, not retryable: Check task failed for `restore:FileStation_17918443788CE649B9`: SYNO.FileStation.CopyMove/status: DSM rejected the request with HTTP 414 (Request-URI Too Large).
-> Something in front of the NAS (a reverse proxy) refused this short request: check its URL length limit. Call file_task with this handle to see whether the task is still running, or list the path to see what's left.
```

- status: restore | status 414
  0.0 s; status; no note

```text
ERROR unavailable, retryable: Check task failed for `restore:FileStation_17918443788CE649B9`: SYNO.FileStation.CopyMove/status: the answer wasn't a DSM reply (Content-Type text/html).
-> A reverse proxy or captive portal in front of the NAS may be answering instead of DSM (a login page, say). Try again shortly; if it keeps happening, check what's in front of the NAS, and run 'mcp-synology check --config <your config file>' (with no config file, set SYNOLOGY_HOST and SYNOLOGY_HTTPS, and SYNOLOGY_PORT if it isn't DSM's default, to what the server has, and leave out --config). Call file_task with this handle to see whether the task is still running, or list the path to see what's left.
```

- status: restore | status a page
  0.0 s; status; no note

```text
ERROR unavailable, retryable: Check task failed for `restore:FileStation_17918443788CE649B9`: SYNO.API.Auth/login: DSM answered HTTP 502.
-> Call file_task with this handle to see whether the task is still running, or list the path to see what's left.
```

- status: restore | status expired, login 502
  0.0 s; status, login; no note

```text
ERROR timeout, retryable: Check task failed: DSM couldn't be reached for the status request for `restore:FileStation_17918443788CE649B9` (ConnectTimeout: logging in again took over 45 s).
-> Call file_task with this handle to see whether the task is still running, or list the path to see what's left.
```

- status: restore | status expired, login silent
  45.0 s; status, login; no note

```text
Still shows as copying on the NAS: /s/a to /s/to/ (1 of 8,192 items, 50%; running for 10 min). Handle: `copy:FileStation_17918443788CE649B9`
A stop was sent at 2026-10-12 22:41:58 UTC (progress then: 1 of 8,192 items, 50%) and DSM hasn't confirmed it yet. DSM can be slow to confirm a stop that already took effect. The progress hasn't moved since, so it most likely has. Don't send another stop before 2026-10-12 22:46:58 UTC: if it still shows as running after that, the stop can be sent again. Check when the user asks, or before doing anything that depends on the result.
```

- status: stop noted | status running
  0.0 s; status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- status: stop noted | status gone once
  0.5 s; status, status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- status: stop noted | status gone once, then slowly running
  19.5 s; status, status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- status: stop noted | status running, slowly
  14.5 s; status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- status: stop noted | status expired, logged in
  0.0 s; status, login, status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None

```text
Still shows as copying on the NAS: /s/a to /s/to/ (counting items; running for 10 min). Handle: `copy:FileStation_17918443788CE649B9`
A stop was sent at 2026-10-12 22:41:58 UTC (progress then: 1 of 8,192 items, 50%) and DSM hasn't confirmed it yet. DSM can be slow to confirm a stop that already took effect. Don't send another stop before 2026-10-12 22:46:58 UTC: if it still shows as running after that, the stop can be sent again. Check when the user asks, or before doing anything that depends on the result.
```

- status: stop noted | status running, no counts
  0.0 s; status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- status: stop noted, unsettled | status running, no counts
  0.0 s; status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- status: stop noted, baseline later | status running, no counts
  0.0 s; status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base 1 of 8,192 items, 60%

```text
Still copying on the NAS: /s/a to /s/to/ (0 of 8,192 items, 0%; running for 10 min). Handle: `copy:FileStation_17918443788CE649B9`
A stop was sent at 2026-10-12 22:41:58 UTC, but the progress has moved since (then: 1 of 8,192 items, 50%), so it doesn't look like it took effect. If the user still wants it canceled, call file_task with action="stop" again (it may then be partly done).
```

- status: stop noted | status running, nothing done yet
  0.0 s; status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None

```text
Still copying on the NAS: /s/a to /s/to/ (1 of 8,192 items, 75%; running for 10 min). Handle: `copy:FileStation_17918443788CE649B9`
A stop was sent at 2026-10-12 22:41:58 UTC, but the progress has moved since (then: 1 of 8,192 items, 50%), so it doesn't look like it took effect. If the user still wants it canceled, call file_task with action="stop" again (it may then be partly done).
```

- status: stop noted | status moved
  0.0 s; status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None

```text
A stop was sent at 2026-10-12 22:41:58 UTC, and the task has ended since, so it may have stopped partway: check what's left.
[+] Copied 1 item(s) to /s/to/:
  a

Total size: 8 KiB
```

- status: stop noted | status finished
  0.0 s; status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- status: stop noted | status finished, at the last moment
  29.0 s; status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- status: stop noted | status finished, slowly
  14.5 s; status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- status: stop noted, unsettled | status finished
  0.0 s; status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- status: stop noted, unsettled | status finished, at the last moment
  29.0 s; status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- status: stop noted, unsettled | status finished, slowly
  14.5 s; status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- status: stop noted, no progress | status finished
  0.0 s; status; noted -60 s, None, counts None, unsettled, base None, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- status: stop noted, no progress | status finished, at the last moment
  29.0 s; status; noted -60 s, None, counts None, unsettled, base None, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- status: stop noted, no progress | status finished, slowly
  14.5 s; status; noted -60 s, None, counts None, unsettled, base None, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- status: stop noted, nothing done then | status finished
  0.0 s; status; noted -60 s, 0 of 8,192 items, 0%, counts (0, 0), settled, base None, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- status: stop noted, nothing done then | status finished, at the last moment
  29.0 s; status; noted -60 s, 0 of 8,192 items, 0%, counts (0, 0), settled, base None, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- status: stop noted, nothing done then | status finished, slowly
  14.5 s; status; noted -60 s, 0 of 8,192 items, 0%, counts (0, 0), settled, base None, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- status: stop noted, baseline later | status finished
  0.0 s; status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base 1 of 8,192 items, 60%, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- status: stop noted, baseline later | status finished, at the last moment
  29.0 s; status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base 1 of 8,192 items, 60%, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- status: stop noted, baseline later | status finished, slowly
  14.5 s; status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base 1 of 8,192 items, 60%, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- stop: stop noted | status finished
  0.0 s; status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- stop: stop noted | status finished, slowly
  14.5 s; status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- stop: stop noted, unsettled | status finished
  0.0 s; status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- stop: stop noted, unsettled | status finished, slowly
  14.5 s; status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- stop: stop noted, no progress | status finished
  0.0 s; status; noted -60 s, None, counts None, unsettled, base None, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- stop: stop noted, no progress | status finished, slowly
  14.5 s; status; noted -60 s, None, counts None, unsettled, base None, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- stop: stop noted, nothing done then | status finished
  0.0 s; status; noted -60 s, 0 of 8,192 items, 0%, counts (0, 0), settled, base None, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- stop: stop noted, nothing done then | status finished, slowly
  14.5 s; status; noted -60 s, 0 of 8,192 items, 0%, counts (0, 0), settled, base None, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- stop: stop noted, baseline later | status finished
  0.0 s; status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base 1 of 8,192 items, 60%, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- stop: stop noted, baseline later | status finished, slowly
  14.5 s; status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base 1 of 8,192 items, 60%, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}

```text
DSM has no task for the copy of /s/a: it may have finished, failed, been stopped or still be running. A stop was sent, but DSM can't confirm it. Call file_task with no handle to see what's running. List /s/to to see what's there; a folder there may be only partly copied.
```

- status: stop noted | status gone
  1.0 s; status, status, status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- status: stop noted | status gone, slowly
  14.5 s; status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- status: stop noted | status gone in 9 s
  18.9 s; status, status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- status: stop noted, unsettled | status gone
  1.0 s; status, status, status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- status: stop noted, unsettled | status gone, slowly
  14.5 s; status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- status: stop noted, unsettled | status gone in 9 s
  18.9 s; status, status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- status: stop noted, no progress | status gone
  1.0 s; status, status, status; noted -60 s, None, counts None, unsettled, base None
- status: stop noted, no progress | status gone, slowly
  14.5 s; status; noted -60 s, None, counts None, unsettled, base None
- status: stop noted, no progress | status gone in 9 s
  18.9 s; status, status; noted -60 s, None, counts None, unsettled, base None
- status: stop noted, nothing done then | status gone
  1.0 s; status, status, status; noted -60 s, 0 of 8,192 items, 0%, counts (0, 0), settled, base None
- status: stop noted, nothing done then | status gone, slowly
  14.5 s; status; noted -60 s, 0 of 8,192 items, 0%, counts (0, 0), settled, base None
- status: stop noted, nothing done then | status gone in 9 s
  18.9 s; status, status; noted -60 s, 0 of 8,192 items, 0%, counts (0, 0), settled, base None
- status: stop noted, baseline later | status gone
  1.0 s; status, status, status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base 1 of 8,192 items, 60%
- status: stop noted, baseline later | status gone, slowly
  14.5 s; status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base 1 of 8,192 items, 60%
- status: stop noted, baseline later | status gone in 9 s
  18.9 s; status, status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base 1 of 8,192 items, 60%
- status: stop noted, 6 min ago | status gone
  1.0 s; status, status, status; noted -360 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- status: stop noted, 6 min ago | status gone, slowly
  14.5 s; status; noted -360 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- status: stop noted, 6 min ago | status gone in 9 s
  18.9 s; status, status; noted -360 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- stop: copy | status gone | stop ok
  1.0 s; status, status, status, stop; noted +1 s, None, counts None, unsettled, base None
- stop: copy | status gone | stop ok, slowly
  15.0 s; status, status, status, stop; noted +1 s, None, counts None, unsettled, base None
- stop: copy | status gone | stop 401
  2.0 s; status, status, status, stop, status, status, status; no note
- stop: copy | status gone | stop 599
  2.0 s; status, status, status, stop, status, status, status; no note
- stop: copy | status gone | stop 504
  2.0 s; status, status, status, stop, status, status, status; noted +1 s, None, counts None, unsettled, base None
- stop: copy | status gone | stop no answer
  17.0 s; status, status, status, stop, status, status, status; noted +1 s, None, counts None, unsettled, base None
- stop: copy | status gone | stop 502
  2.0 s; status, status, status, stop, status, status, status; noted +1 s, None, counts None, unsettled, base None
- stop: copy | status gone | stop expired, logged in
  1.0 s; status, status, status, stop, login, stop; noted +1 s, None, counts None, unsettled, base None
- stop: stop noted | status gone | stop ok
  1.0 s; status, status, status, stop; noted +1 s, None, counts None, unsettled, base None
- stop: stop noted | status gone | stop ok, slowly
  15.0 s; status, status, status, stop; noted +1 s, None, counts None, unsettled, base None
- stop: stop noted | status gone | stop 401
  2.0 s; status, status, status, stop, status, status, status; no note
- stop: stop noted | status gone | stop 599
  2.0 s; status, status, status, stop, status, status, status; no note
- stop: stop noted | status gone | stop 504
  2.0 s; status, status, status, stop, status, status, status; noted +1 s, None, counts None, unsettled, base None
- stop: stop noted | status gone | stop no answer
  17.0 s; status, status, status, stop, status, status, status; noted +1 s, None, counts None, unsettled, base None
- stop: stop noted | status gone | stop 502
  2.0 s; status, status, status, stop, status, status, status; noted +1 s, None, counts None, unsettled, base None
- stop: stop noted | status gone | stop expired, logged in
  1.0 s; status, status, status, stop, login, stop; noted +1 s, None, counts None, unsettled, base None
- stop: copy | status gone, slowly | stop ok
  14.5 s; status, stop; noted +14 s, None, counts None, unsettled, base None
- stop: copy | status gone, slowly | stop ok, slowly
  28.5 s; status, stop; noted +14 s, None, counts None, unsettled, base None
- stop: copy | status gone, slowly | stop 401
  29.0 s; status, stop, status; no note
- stop: copy | status gone, slowly | stop 599
  29.0 s; status, stop, status; no note
- stop: copy | status gone, slowly | stop 504
  29.0 s; status, stop, status; noted +14 s, None, counts None, unsettled, base None
- stop: copy | status gone, slowly | stop no answer
  44.0 s; status, stop, status; noted +14 s, None, counts None, unsettled, base None
- stop: copy | status gone, slowly | stop 502
  29.0 s; status, stop, status; noted +14 s, None, counts None, unsettled, base None
- stop: copy | status gone, slowly | stop expired, logged in
  14.5 s; status, stop, login, stop; noted +14 s, None, counts None, unsettled, base None
- stop: copy | status gone in 9 s | stop ok
  18.9 s; status, status, stop; noted +19 s, None, counts None, unsettled, base None
- stop: copy | status gone in 9 s | stop ok, slowly
  32.9 s; status, status, stop; noted +19 s, None, counts None, unsettled, base None
- stop: copy | status gone in 9 s | stop 401
  37.8 s; status, status, stop, status, status; no note
- stop: copy | status gone in 9 s | stop 599
  37.8 s; status, status, stop, status, status; no note
- stop: copy | status gone in 9 s | stop 504
  37.8 s; status, status, stop, status, status; noted +19 s, None, counts None, unsettled, base None
- stop: copy | status gone in 9 s | stop 502
  37.8 s; status, status, stop, status, status; noted +19 s, None, counts None, unsettled, base None
- stop: copy | status gone in 9 s | stop expired, logged in
  18.9 s; status, status, stop, login, stop; noted +19 s, None, counts None, unsettled, base None
- stop: copy | status running | stop 599 | then gone
  1.0 s; status, stop, status, status, status; no note
- stop: copy | status running | stop 599 | then gone, slowly
  14.5 s; status, stop, status; no note
- stop: copy | status running | stop 599 | then gone in 9 s
  18.9 s; status, stop, status, status; no note
- stop: copy | status gone | stop no answer | then gone
  17.0 s; status, status, status, stop, status, status, status; noted +1 s, None, counts None, unsettled, base None
- stop: copy | status gone | stop no answer | then gone, slowly
  30.5 s; status, status, status, stop, status; noted +1 s, None, counts None, unsettled, base None
- stop: copy | status gone | stop no answer | then gone in 9 s
  34.9 s; status, status, status, stop, status, status; noted +1 s, None, counts None, unsettled, base None
- stop: copy | status gone | stop 504 | then gone
  2.0 s; status, status, status, stop, status, status, status; noted +1 s, None, counts None, unsettled, base None
- stop: copy | status gone | stop 504 | then gone, slowly
  15.5 s; status, status, status, stop, status; noted +1 s, None, counts None, unsettled, base None
- stop: copy | status gone | stop 504 | then gone in 9 s
  19.9 s; status, status, status, stop, status, status; noted +1 s, None, counts None, unsettled, base None
- stop: copy | status gone | stop 599 | then gone
  2.0 s; status, status, status, stop, status, status, status; no note
- stop: copy | status gone | stop 599 | then gone, slowly
  15.5 s; status, status, status, stop, status; no note
- stop: copy | status gone | stop 599 | then gone in 9 s
  19.9 s; status, status, status, stop, status, status; no note
- stop: copy | status no answer | stop no answer | then gone
  31.0 s; status, stop, status, status, status; noted +15 s, None, counts None, unsettled, base None
- stop: copy | status no answer | stop no answer | then gone, slowly
  44.5 s; status, stop, status; noted +15 s, None, counts None, unsettled, base None
- stop: copy | status no answer | stop 504 | then gone
  16.0 s; status, stop, status, status, status; noted +15 s, None, counts None, unsettled, base None
- stop: copy | status no answer | stop 504 | then gone, slowly
  29.5 s; status, stop, status; noted +15 s, None, counts None, unsettled, base None
- stop: copy | status no answer | stop 504 | then gone in 9 s
  33.9 s; status, stop, status, status; noted +15 s, None, counts None, unsettled, base None
- stop: copy | status no answer | stop 599 | then gone
  16.0 s; status, stop, status, status, status; no note
- stop: copy | status no answer | stop 599 | then gone, slowly
  29.5 s; status, stop, status; no note
- stop: copy | status no answer | stop 599 | then gone in 9 s
  33.9 s; status, stop, status, status; no note
- stop: copy | status 502 | stop 599 | then gone
  1.0 s; status, stop, status, status, status; no note
- stop: copy | status 502 | stop 599 | then gone, slowly
  14.5 s; status, stop, status; no note
- stop: copy | status 502 | stop 599 | then gone in 9 s
  18.9 s; status, stop, status, status; no note

```text
Still shows as copying on the NAS: /s/a to /s/to/ (1 of 8,192 items, 50%; running for 10 min). Handle: `copy:FileStation_17918443788CE649B9`
A stop was sent at 2026-10-12 22:41:58 UTC (progress then: 1 of 8,192 items, 50%) and DSM hasn't confirmed it yet. DSM can be slow to confirm a stop that already took effect. Don't send another stop before 2026-10-12 22:46:58 UTC: if it still shows as running after that, the stop can be sent again. Check when the user asks, or before doing anything that depends on the result.
```

- status: stop noted, unsettled | status running
  0.0 s; status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base 1 of 8,192 items, 50%
- status: stop noted, unsettled | status gone once
  0.5 s; status, status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base 1 of 8,192 items, 50%
- status: stop noted, unsettled | status gone once, then slowly running
  19.5 s; status, status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base 1 of 8,192 items, 50%
- status: stop noted, unsettled | status running, slowly
  14.5 s; status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base 1 of 8,192 items, 50%
- status: stop noted, unsettled | status expired, logged in
  0.0 s; status, login, status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base 1 of 8,192 items, 50%

```text
Still shows as copying on the NAS: /s/a to /s/to/ (0 of 8,192 items, 0%; running for 10 min). Handle: `copy:FileStation_17918443788CE649B9`
A stop was sent at 2026-10-12 22:41:58 UTC (progress then: 1 of 8,192 items, 50%) and DSM hasn't confirmed it yet. DSM can be slow to confirm a stop that already took effect. Don't send another stop before 2026-10-12 22:46:58 UTC: if it still shows as running after that, the stop can be sent again. Check when the user asks, or before doing anything that depends on the result.
```

- status: stop noted, unsettled | status running, nothing done yet
  0.0 s; status; noted -60 s, 1 of 8,192 items, 50%, counts (0, 0), settled, base 0 of 8,192 items, 0%

```text
Still shows as copying on the NAS: /s/a to /s/to/ (1 of 8,192 items, 75%; running for 10 min). Handle: `copy:FileStation_17918443788CE649B9`
A stop was sent at 2026-10-12 22:41:58 UTC (progress then: 1 of 8,192 items, 50%) and DSM hasn't confirmed it yet. DSM can be slow to confirm a stop that already took effect. Don't send another stop before 2026-10-12 22:46:58 UTC: if it still shows as running after that, the stop can be sent again. Check when the user asks, or before doing anything that depends on the result.
```

- status: stop noted, unsettled | status moved
  0.0 s; status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 6144), settled, base 1 of 8,192 items, 75%

```text
Still shows as copying on the NAS: /s/a to /s/to/ (1 of 8,192 items, 50%; running for 10 min). Handle: `copy:FileStation_17918443788CE649B9`
A stop was sent at 2026-10-12 22:41:58 UTC and DSM hasn't confirmed it yet. DSM can be slow to confirm a stop that already took effect. Don't send another stop before 2026-10-12 22:46:58 UTC: if it still shows as running after that, the stop can be sent again. Check when the user asks, or before doing anything that depends on the result.
```

- status: stop noted, no progress | status running
  0.0 s; status; noted -60 s, None, counts (1, 4096), settled, base 1 of 8,192 items, 50%
- status: stop noted, no progress | status gone once
  0.5 s; status, status; noted -60 s, None, counts (1, 4096), settled, base 1 of 8,192 items, 50%
- status: stop noted, no progress | status gone once, then slowly running
  19.5 s; status, status; noted -60 s, None, counts (1, 4096), settled, base 1 of 8,192 items, 50%
- status: stop noted, no progress | status running, slowly
  14.5 s; status; noted -60 s, None, counts (1, 4096), settled, base 1 of 8,192 items, 50%
- status: stop noted, no progress | status expired, logged in
  0.0 s; status, login, status; noted -60 s, None, counts (1, 4096), settled, base 1 of 8,192 items, 50%

```text
Still shows as copying on the NAS: /s/a to /s/to/ (counting items; running for 10 min). Handle: `copy:FileStation_17918443788CE649B9`
A stop was sent at 2026-10-12 22:41:58 UTC and DSM hasn't confirmed it yet. DSM can be slow to confirm a stop that already took effect. Don't send another stop before 2026-10-12 22:46:58 UTC: if it still shows as running after that, the stop can be sent again. Check when the user asks, or before doing anything that depends on the result.
```

- status: stop noted, no progress | status running, no counts
  0.0 s; status; noted -60 s, None, counts None, unsettled, base None

```text
Still shows as copying on the NAS: /s/a to /s/to/ (0 of 8,192 items, 0%; running for 10 min). Handle: `copy:FileStation_17918443788CE649B9`
A stop was sent at 2026-10-12 22:41:58 UTC and DSM hasn't confirmed it yet. DSM can be slow to confirm a stop that already took effect. Don't send another stop before 2026-10-12 22:46:58 UTC: if it still shows as running after that, the stop can be sent again. Check when the user asks, or before doing anything that depends on the result.
```

- status: stop noted, no progress | status running, nothing done yet
  0.0 s; status; noted -60 s, None, counts (0, 0), settled, base 0 of 8,192 items, 0%

```text
Still shows as copying on the NAS: /s/a to /s/to/ (1 of 8,192 items, 75%; running for 10 min). Handle: `copy:FileStation_17918443788CE649B9`
A stop was sent at 2026-10-12 22:41:58 UTC and DSM hasn't confirmed it yet. DSM can be slow to confirm a stop that already took effect. Don't send another stop before 2026-10-12 22:46:58 UTC: if it still shows as running after that, the stop can be sent again. Check when the user asks, or before doing anything that depends on the result.
```

- status: stop noted, no progress | status moved
  0.0 s; status; noted -60 s, None, counts (1, 6144), settled, base 1 of 8,192 items, 75%

```text
Still shows as deleting on the NAS: /s/a (1 of 8,192 items, 50%; running for 10 min). Handle: `delete:FileStation_17918443788CE649B9`
A stop was sent at 2026-10-12 22:41:58 UTC (progress then: 1 of 8,192 items, 50%) and DSM hasn't confirmed it yet. DSM can be slow to confirm a stop that already took effect. The progress hasn't moved since. Don't send another stop before 2026-10-12 22:46:58 UTC: if it still shows as running after that, the stop can be sent again. Check when the user asks, or before doing anything that depends on the result.
```

- status: delete, stop noted | status running
  0.0 s; status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- status: delete, stop noted | status gone once
  0.5 s; status, status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- status: delete, stop noted | status gone once, then slowly running
  19.5 s; status, status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- status: delete, stop noted | status running, slowly
  14.5 s; status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- status: delete, stop noted | status expired, logged in
  0.0 s; status, login, status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None

```text
Still shows as deleting on the NAS: /s/a (counting items; running for 10 min). Handle: `delete:FileStation_17918443788CE649B9`
A stop was sent at 2026-10-12 22:41:58 UTC (progress then: 1 of 8,192 items, 50%) and DSM hasn't confirmed it yet. DSM can be slow to confirm a stop that already took effect. Don't send another stop before 2026-10-12 22:46:58 UTC: if it still shows as running after that, the stop can be sent again. Check when the user asks, or before doing anything that depends on the result.
```

- status: delete, stop noted | status running, no counts
  0.0 s; status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None

```text
Still deleting on the NAS: /s/a (0 of 8,192 items, 0%; running for 10 min). Handle: `delete:FileStation_17918443788CE649B9`
A stop was sent at 2026-10-12 22:41:58 UTC, but the progress has moved since (then: 1 of 8,192 items, 50%), so it doesn't look like it took effect. If the user still wants it canceled, call file_task with action="stop" again (it may then be partly done).
```

- status: delete, stop noted | status running, nothing done yet
  0.0 s; status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None

```text
Still deleting on the NAS: /s/a (1 of 8,192 items, 75%; running for 10 min). Handle: `delete:FileStation_17918443788CE649B9`
A stop was sent at 2026-10-12 22:41:58 UTC, but the progress has moved since (then: 1 of 8,192 items, 50%), so it doesn't look like it took effect. If the user still wants it canceled, call file_task with action="stop" again (it may then be partly done).
```

- status: delete, stop noted | status moved
  0.0 s; status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None

```text
A stop was sent at 2026-10-12 22:41:58 UTC, and the task has ended since, so it may have stopped partway: check what's left.
[+] Deleted 1 item(s):
  /s/a

Recycle bin is enabled on /s — files can be recovered with list_recycle_bin and restore_from_recycle_bin. Empty folders aren't kept in the bin.
```

- status: delete, stop noted | status finished
  0.0 s; status, List list; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- status: delete, stop noted | status finished, at the last moment
  29.0 s; status, List list; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- status: delete, stop noted | status finished, slowly
  14.5 s; status, List list; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- stop: delete, stop noted | status finished
  0.0 s; status, List list; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- stop: delete, stop noted | status finished, slowly
  14.5 s; status, List list; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}

```text
DSM has no task for the delete of /s/a: it may have finished, failed, been stopped or still be running. A stop was sent, but DSM can't confirm it. Call file_task with no handle to see what's running. List the path to see what's left.
```

- status: delete, stop noted | status gone
  1.0 s; status, status, status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- status: delete, stop noted | status gone, slowly
  14.5 s; status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- status: delete, stop noted | status gone in 9 s
  18.9 s; status, status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None

```text
Still copying on the NAS: /s/a to /s/to/ (1 of 8,192 items, 50%; running for 10 min). Handle: `copy:FileStation_17918443788CE649B9`
A stop was sent at 2026-10-12 22:41:58 UTC, but the progress has moved since (then: 0 of 8,192 items, 0%), so it doesn't look like it took effect. If the user still wants it canceled, call file_task with action="stop" again (it may then be partly done).
```

- status: stop noted, nothing done then | status running
  0.0 s; status; noted -60 s, 0 of 8,192 items, 0%, counts (0, 0), settled, base None
- status: stop noted, nothing done then | status gone once
  0.5 s; status, status; noted -60 s, 0 of 8,192 items, 0%, counts (0, 0), settled, base None
- status: stop noted, nothing done then | status gone once, then slowly running
  19.5 s; status, status; noted -60 s, 0 of 8,192 items, 0%, counts (0, 0), settled, base None
- status: stop noted, nothing done then | status running, slowly
  14.5 s; status; noted -60 s, 0 of 8,192 items, 0%, counts (0, 0), settled, base None
- status: stop noted, nothing done then | status expired, logged in
  0.0 s; status, login, status; noted -60 s, 0 of 8,192 items, 0%, counts (0, 0), settled, base None

```text
Still shows as copying on the NAS: /s/a to /s/to/ (counting items; running for 10 min). Handle: `copy:FileStation_17918443788CE649B9`
A stop was sent at 2026-10-12 22:41:58 UTC (progress then: 0 of 8,192 items, 0%) and DSM hasn't confirmed it yet. DSM can be slow to confirm a stop that already took effect. Don't send another stop before 2026-10-12 22:46:58 UTC: if it still shows as running after that, the stop can be sent again. Check when the user asks, or before doing anything that depends on the result.
```

- status: stop noted, nothing done then | status running, no counts
  0.0 s; status; noted -60 s, 0 of 8,192 items, 0%, counts (0, 0), settled, base None

```text
Still shows as copying on the NAS: /s/a to /s/to/ (0 of 8,192 items, 0%; running for 10 min). Handle: `copy:FileStation_17918443788CE649B9`
A stop was sent at 2026-10-12 22:41:58 UTC (progress then: 0 of 8,192 items, 0%) and DSM hasn't confirmed it yet. DSM can be slow to confirm a stop that already took effect. The progress hasn't moved since. Don't send another stop before 2026-10-12 22:46:58 UTC: if it still shows as running after that, the stop can be sent again. Check when the user asks, or before doing anything that depends on the result.
```

- status: stop noted, nothing done then | status running, nothing done yet
  0.0 s; status; noted -60 s, 0 of 8,192 items, 0%, counts (0, 0), settled, base None

```text
Still copying on the NAS: /s/a to /s/to/ (1 of 8,192 items, 75%; running for 10 min). Handle: `copy:FileStation_17918443788CE649B9`
A stop was sent at 2026-10-12 22:41:58 UTC, but the progress has moved since (then: 0 of 8,192 items, 0%), so it doesn't look like it took effect. If the user still wants it canceled, call file_task with action="stop" again (it may then be partly done).
```

- status: stop noted, nothing done then | status moved
  0.0 s; status; noted -60 s, 0 of 8,192 items, 0%, counts (0, 0), settled, base None

```text
Still shows as copying on the NAS: /s/a to /s/to/ (1 of 8,192 items, 50%; running for 10 min). Handle: `copy:FileStation_17918443788CE649B9`
A stop was sent at 2026-10-12 22:41:58 UTC (progress then: 1 of 8,192 items, 50%) and DSM hasn't confirmed it yet. DSM can be slow to confirm a stop that already took effect. The progress hasn't moved since the first check after the stop (1 of 8,192 items, 60%), so it most likely has. Don't send another stop before 2026-10-12 22:46:58 UTC: if it still shows as running after that, the stop can be sent again. Check when the user asks, or before doing anything that depends on the result.
```

- status: stop noted, baseline later | status running
  0.0 s; status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base 1 of 8,192 items, 60%
- status: stop noted, baseline later | status gone once
  0.5 s; status, status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base 1 of 8,192 items, 60%
- status: stop noted, baseline later | status gone once, then slowly running
  19.5 s; status, status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base 1 of 8,192 items, 60%
- status: stop noted, baseline later | status running, slowly
  14.5 s; status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base 1 of 8,192 items, 60%
- status: stop noted, baseline later | status expired, logged in
  0.0 s; status, login, status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base 1 of 8,192 items, 60%

```text
Still copying on the NAS: /s/a to /s/to/ (0 of 8,192 items, 0%; running for 10 min). Handle: `copy:FileStation_17918443788CE649B9`
A stop was sent at 2026-10-12 22:41:58 UTC, but the progress has moved since the first check after the stop (1 of 8,192 items, 60%), so it doesn't look like it took effect. If the user still wants it canceled, call file_task with action="stop" again (it may then be partly done).
```

- status: stop noted, baseline later | status running, nothing done yet
  0.0 s; status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base 1 of 8,192 items, 60%

```text
Still copying on the NAS: /s/a to /s/to/ (1 of 8,192 items, 75%; running for 10 min). Handle: `copy:FileStation_17918443788CE649B9`
A stop was sent at 2026-10-12 22:41:58 UTC, but the progress has moved since the first check after the stop (1 of 8,192 items, 60%), so it doesn't look like it took effect. If the user still wants it canceled, call file_task with action="stop" again (it may then be partly done).
```

- status: stop noted, baseline later | status moved
  0.0 s; status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base 1 of 8,192 items, 60%

```text
Still copying on the NAS: /s/a to /s/to/ (1 of 8,192 items, 50%; running for 10 min). Handle: `copy:FileStation_17918443788CE649B9`
A busy NAS can go minutes without visible progress; that doesn't mean it's stuck. It keeps running without anything more from you; stopping and starting it again doesn't make it faster. Check again later, or, if the user wants it canceled, call file_task with action="stop" (it may then be partly done).
Already copied before this task: /s/b.
```

- status: copy, one done before it | status running
  0.0 s; status; no note
- status: copy, one done before it | status gone once
  0.5 s; status, status; no note
- status: copy, one done before it | status gone once, then slowly running
  19.5 s; status, status; no note
- status: copy, one done before it | status running, slowly
  14.5 s; status; no note
- status: copy, one done before it | status expired, logged in
  0.0 s; status, login, status; no note

```text
Still copying on the NAS: /s/a to /s/to/ (counting items; running for 10 min). Handle: `copy:FileStation_17918443788CE649B9`
A busy NAS can go minutes without visible progress; that doesn't mean it's stuck. It keeps running without anything more from you; stopping and starting it again doesn't make it faster. Check again later, or, if the user wants it canceled, call file_task with action="stop" (it may then be partly done).
Already copied before this task: /s/b.
```

- status: copy, one done before it | status running, no counts
  0.0 s; status; no note

```text
Still copying on the NAS: /s/a to /s/to/ (0 of 8,192 items, 0%; running for 10 min). Handle: `copy:FileStation_17918443788CE649B9`
A busy NAS can go minutes without visible progress; that doesn't mean it's stuck. It keeps running without anything more from you; stopping and starting it again doesn't make it faster. Check again later, or, if the user wants it canceled, call file_task with action="stop" (it may then be partly done).
Already copied before this task: /s/b.
```

- status: copy, one done before it | status running, nothing done yet
  0.0 s; status; no note

```text
Still copying on the NAS: /s/a to /s/to/ (1 of 8,192 items, 75%; running for 10 min). Handle: `copy:FileStation_17918443788CE649B9`
A busy NAS can go minutes without visible progress; that doesn't mean it's stuck. It keeps running without anything more from you; stopping and starting it again doesn't make it faster. Check again later, or, if the user wants it canceled, call file_task with action="stop" (it may then be partly done).
Already copied before this task: /s/b.
```

- status: copy, one done before it | status moved
  0.0 s; status; no note

```text
[+] Copied 1 item(s) to /s/to/:
  a

Total size: 8 KiB

Already copied before this task: /s/b.
```

- status: copy, one done before it | status finished
  0.0 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- status: copy, one done before it | status finished, at the last moment
  29.0 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- status: copy, one done before it | status finished, slowly
  14.5 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}

```text
ERROR filestation_error, not retryable: Copy files failed: DSM error 1002: Destination error during copy/move on path: /s/a. Part of it may already be in /s/to: DSM doesn't say how much was copied before it stopped, so check there before trying again. Already copied before this failure: /s/b.
-> Check destination folder exists, user has write permission, and file ownership allows the operation. Files owned by other users (e.g., service accounts) may require admin access.
```

- status: copy, one done before it | status failed
  0.0 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "error": {"code": 1002, "errors": [{"code": 414, "path": "/s/a"}]}}
- stop: copy, one done before it | status failed
  0.0 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "error": {"code": 1002, "errors": [{"code": 414, "path": "/s/a"}]}}

```text
ERROR filestation_error, not retryable: Copy files failed: /s/a (DSM error 900: Failed to delete). Part of it may already be in /s/to: DSM doesn't say how much was copied before it stopped, so check there before trying again. Already copied before this failure: /s/b.
-> Check DSM logs for details.
```

- status: copy, one done before it | status delete failed
  0.0 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "errors": [{"code": 900, "path": "/s/a"}]}
- stop: copy, one done before it | status delete failed
  0.0 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "errors": [{"code": 900, "path": "/s/a"}]}

```text
DSM has no task for the copy of /s/a: it may have finished, failed, been stopped or still be running. Call file_task with no handle to see what's running. List /s/to to see what's there; a folder there may be only partly copied.
Already copied before this task: /s/b.
```

- status: copy, one done before it | status gone
  1.0 s; status, status, status; no note
- status: copy, one done before it | status gone, slowly
  14.5 s; status; no note
- status: copy, one done before it | status gone in 9 s
  18.9 s; status, status; no note

```text
Still copying on the NAS: /s/a to /s/to/ (1 of 8,192 items, 50%; running for 10 min). Handle: `copy:FileStation_17918443788CE649B9`
A busy NAS can go minutes without visible progress; that doesn't mean it's stuck. It keeps running without anything more from you; stopping and starting it again doesn't make it faster. Check again later, or, if the user wants it canceled, call file_task with action="stop" (it may then be partly done).
Skipped in whole or in part, as an item of that name is already at the destination (not compared): /s/c. Pass overwrite=true to replace them, unless what's there came from this or an earlier call of yours: that would replace it, possibly with no copy in the recycle bin.
```

- status: copy, one skipped before it | status running
  0.0 s; status; no note
- status: copy, one skipped before it | status gone once
  0.5 s; status, status; no note
- status: copy, one skipped before it | status gone once, then slowly running
  19.5 s; status, status; no note
- status: copy, one skipped before it | status running, slowly
  14.5 s; status; no note
- status: copy, one skipped before it | status expired, logged in
  0.0 s; status, login, status; no note

```text
Still copying on the NAS: /s/a to /s/to/ (counting items; running for 10 min). Handle: `copy:FileStation_17918443788CE649B9`
A busy NAS can go minutes without visible progress; that doesn't mean it's stuck. It keeps running without anything more from you; stopping and starting it again doesn't make it faster. Check again later, or, if the user wants it canceled, call file_task with action="stop" (it may then be partly done).
Skipped in whole or in part, as an item of that name is already at the destination (not compared): /s/c. Pass overwrite=true to replace them, unless what's there came from this or an earlier call of yours: that would replace it, possibly with no copy in the recycle bin.
```

- status: copy, one skipped before it | status running, no counts
  0.0 s; status; no note

```text
Still copying on the NAS: /s/a to /s/to/ (0 of 8,192 items, 0%; running for 10 min). Handle: `copy:FileStation_17918443788CE649B9`
A busy NAS can go minutes without visible progress; that doesn't mean it's stuck. It keeps running without anything more from you; stopping and starting it again doesn't make it faster. Check again later, or, if the user wants it canceled, call file_task with action="stop" (it may then be partly done).
Skipped in whole or in part, as an item of that name is already at the destination (not compared): /s/c. Pass overwrite=true to replace them, unless what's there came from this or an earlier call of yours: that would replace it, possibly with no copy in the recycle bin.
```

- status: copy, one skipped before it | status running, nothing done yet
  0.0 s; status; no note

```text
Still copying on the NAS: /s/a to /s/to/ (1 of 8,192 items, 75%; running for 10 min). Handle: `copy:FileStation_17918443788CE649B9`
A busy NAS can go minutes without visible progress; that doesn't mean it's stuck. It keeps running without anything more from you; stopping and starting it again doesn't make it faster. Check again later, or, if the user wants it canceled, call file_task with action="stop" (it may then be partly done).
Skipped in whole or in part, as an item of that name is already at the destination (not compared): /s/c. Pass overwrite=true to replace them, unless what's there came from this or an earlier call of yours: that would replace it, possibly with no copy in the recycle bin.
```

- status: copy, one skipped before it | status moved
  0.0 s; status; no note

```text
[!] Copied 1 item(s) to /s/to/:
  a

Total size: 8 KiB

Before this task: Skipped in whole or in part, as an item of that name is already at the destination (not compared): /s/c. Pass overwrite=true to replace them, unless what's there came from this or an earlier call of yours: that would replace it, possibly with no copy in the recycle bin.
```

- status: copy, one skipped before it | status finished
  0.0 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- status: copy, one skipped before it | status finished, at the last moment
  29.0 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- status: copy, one skipped before it | status finished, slowly
  14.5 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}

```text
ERROR filestation_error, not retryable: Copy files failed: DSM error 1002: Destination error during copy/move on path: /s/a. Part of it may already be in /s/to: DSM doesn't say how much was copied before it stopped, so check there before trying again. Skipped in whole or in part, as an item of that name is already at the destination (not compared): /s/c. Pass overwrite=true to replace them, unless what's there came from this or an earlier call of yours: that would replace it, possibly with no copy in the recycle bin.
-> Check destination folder exists, user has write permission, and file ownership allows the operation. Files owned by other users (e.g., service accounts) may require admin access.
```

- status: copy, one skipped before it | status failed
  0.0 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "error": {"code": 1002, "errors": [{"code": 414, "path": "/s/a"}]}}
- stop: copy, one skipped before it | status failed
  0.0 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "error": {"code": 1002, "errors": [{"code": 414, "path": "/s/a"}]}}

```text
ERROR filestation_error, not retryable: Copy files failed: /s/a (DSM error 900: Failed to delete). Part of it may already be in /s/to: DSM doesn't say how much was copied before it stopped, so check there before trying again. Skipped in whole or in part, as an item of that name is already at the destination (not compared): /s/c. Pass overwrite=true to replace them, unless what's there came from this or an earlier call of yours: that would replace it, possibly with no copy in the recycle bin.
-> Check DSM logs for details.
```

- status: copy, one skipped before it | status delete failed
  0.0 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "errors": [{"code": 900, "path": "/s/a"}]}
- stop: copy, one skipped before it | status delete failed
  0.0 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "errors": [{"code": 900, "path": "/s/a"}]}

```text
DSM has no task for the copy of /s/a: it may have finished, failed, been stopped or still be running. Call file_task with no handle to see what's running. List /s/to to see what's there; a folder there may be only partly copied.
Skipped in whole or in part, as an item of that name is already at the destination (not compared): /s/c. Pass overwrite=true to replace them, unless what's there came from this or an earlier call of yours: that would replace it, possibly with no copy in the recycle bin.
```

- status: copy, one skipped before it | status gone
  1.0 s; status, status, status; no note
- status: copy, one skipped before it | status gone, slowly
  14.5 s; status; no note
- status: copy, one skipped before it | status gone in 9 s
  18.9 s; status, status; no note

```text
Still copying on the NAS: /s/a to /s/to/ (1 of 8,192 items, 50%). Handle: `copy:FileStation_x`
A busy NAS can go minutes without visible progress; that doesn't mean it's stuck. It keeps running without anything more from you; stopping and starting it again doesn't make it faster. Check again later, or, if the user wants it canceled, call file_task with action="stop" (it may then be partly done).
```

- status: an ID without a time | status running
  0.0 s; status; no note
- status: an ID without a time | status gone once
  0.5 s; status, status; no note
- status: an ID without a time | status gone once, then slowly running
  19.5 s; status, status; no note
- status: an ID without a time | status running, slowly
  14.5 s; status; no note
- status: an ID without a time | status expired, logged in
  0.0 s; status, login, status; no note

```text
Still copying on the NAS: /s/a to /s/to/ (counting items). Handle: `copy:FileStation_x`
A busy NAS can go minutes without visible progress; that doesn't mean it's stuck. It keeps running without anything more from you; stopping and starting it again doesn't make it faster. Check again later, or, if the user wants it canceled, call file_task with action="stop" (it may then be partly done).
```

- status: an ID without a time | status running, no counts
  0.0 s; status; no note

```text
Still copying on the NAS: /s/a to /s/to/ (0 of 8,192 items, 0%). Handle: `copy:FileStation_x`
A busy NAS can go minutes without visible progress; that doesn't mean it's stuck. It keeps running without anything more from you; stopping and starting it again doesn't make it faster. Check again later, or, if the user wants it canceled, call file_task with action="stop" (it may then be partly done).
```

- status: an ID without a time | status running, nothing done yet
  0.0 s; status; no note

```text
Still copying on the NAS: /s/a to /s/to/ (1 of 8,192 items, 75%). Handle: `copy:FileStation_x`
A busy NAS can go minutes without visible progress; that doesn't mean it's stuck. It keeps running without anything more from you; stopping and starting it again doesn't make it faster. Check again later, or, if the user wants it canceled, call file_task with action="stop" (it may then be partly done).
```

- status: an ID without a time | status moved
  0.0 s; status; no note

```text
ERROR unavailable, retryable: Check task failed for `copy:FileStation_x`: SYNO.FileStation.CopyMove status: the reply's data isn't an object.
-> Call file_task with this handle to see whether the task is still running, or list the path to see what's left.
```

- status: an ID without a time | status no data
  0.0 s; status; no note

```text
ERROR timeout, retryable: Check task failed: DSM didn't answer the status request for `copy:FileStation_x` (ReadTimeout).
-> Call file_task with this handle to see whether the task is still running, or list the path to see what's left.
```

- status: an ID without a time | status no answer
  30.0 s; status; no note

```text
ERROR unavailable, retryable: Check task failed: DSM couldn't be reached for the status request for `copy:FileStation_x` (ConnectError: refused).
-> Call file_task with this handle to see whether the task is still running, or list the path to see what's left.
```

- status: an ID without a time | status no connection
  0.0 s; status; no note

```text
ERROR unavailable, retryable: Check task failed: DSM lost the connection during the status request for `copy:FileStation_x` (ReadError).
-> Call file_task with this handle to see whether the task is still running, or list the path to see what's left.
```

- status: an ID without a time | status dropped
  0.0 s; status, status; no note

```text
ERROR unavailable, retryable: Check task failed for `copy:FileStation_x`: SYNO.FileStation.CopyMove/status: DSM answered HTTP 500.
-> DSM, or a proxy in front of it, had a server error. Try again shortly; if it keeps happening, run 'mcp-synology check --config <your config file>' (with no config file, set SYNOLOGY_HOST and SYNOLOGY_HTTPS, and SYNOLOGY_PORT if it isn't DSM's default, to what the server has, and leave out --config). Call file_task with this handle to see whether the task is still running, or list the path to see what's left.
```

- status: an ID without a time | status 500
  0.0 s; status; no note

```text
ERROR unavailable, retryable: Check task failed for `copy:FileStation_x`: SYNO.FileStation.CopyMove/status: DSM answered HTTP 502.
-> DSM, or a proxy in front of it, had a server error. Try again shortly; if it keeps happening, run 'mcp-synology check --config <your config file>' (with no config file, set SYNOLOGY_HOST and SYNOLOGY_HTTPS, and SYNOLOGY_PORT if it isn't DSM's default, to what the server has, and leave out --config). Call file_task with this handle to see whether the task is still running, or list the path to see what's left.
```

- status: an ID without a time | status 502
  0.0 s; status; no note

```text
ERROR unavailable, not retryable: Check task failed for `copy:FileStation_x`: SYNO.FileStation.CopyMove/status: DSM answered HTTP 403.
-> Run 'mcp-synology check --config <your config file>' (with no config file, set SYNOLOGY_HOST and SYNOLOGY_HTTPS, and SYNOLOGY_PORT if it isn't DSM's default, to what the server has, and leave out --config) to verify the host, port and https settings. Call file_task with this handle to see whether the task is still running, or list the path to see what's left.
```

- status: an ID without a time | status 403
  0.0 s; status; no note

```text
ERROR unavailable, not retryable: Check task failed for `copy:FileStation_x`: SYNO.FileStation.CopyMove/status: DSM rejected the request with HTTP 414 (Request-URI Too Large).
-> Something in front of the NAS (a reverse proxy) refused this short request: check its URL length limit. Call file_task with this handle to see whether the task is still running, or list the path to see what's left.
```

- status: an ID without a time | status 414
  0.0 s; status; no note

```text
ERROR unavailable, retryable: Check task failed for `copy:FileStation_x`: SYNO.FileStation.CopyMove/status: the answer wasn't a DSM reply (Content-Type text/html).
-> A reverse proxy or captive portal in front of the NAS may be answering instead of DSM (a login page, say). Try again shortly; if it keeps happening, check what's in front of the NAS, and run 'mcp-synology check --config <your config file>' (with no config file, set SYNOLOGY_HOST and SYNOLOGY_HTTPS, and SYNOLOGY_PORT if it isn't DSM's default, to what the server has, and leave out --config). Call file_task with this handle to see whether the task is still running, or list the path to see what's left.
```

- status: an ID without a time | status a page
  0.0 s; status; no note

```text
ERROR unavailable, retryable: Check task failed for `copy:FileStation_x`: SYNO.API.Auth/login: DSM answered HTTP 502.
-> Call file_task with this handle to see whether the task is still running, or list the path to see what's left.
```

- status: an ID without a time | status expired, login 502
  0.0 s; status, login; no note

```text
ERROR timeout, retryable: Check task failed: DSM couldn't be reached for the status request for `copy:FileStation_x` (ConnectTimeout: logging in again took over 45 s).
-> Call file_task with this handle to see whether the task is still running, or list the path to see what's left.
```

- status: an ID without a time | status expired, login silent
  45.0 s; status, login; no note

```text
Still copying on the NAS: /s/a to /s/to/ (1 of 8,192 items, 50%; running for 10 min). Handle: `copy:FileStation_17918443788CE649B9`
A stop was sent at 2026-10-12 22:36:58 UTC, but the progress hasn't moved, yet DSM still shows it running 6 min later, so it doesn't look like it took effect. If the user still wants it canceled, call file_task with action="stop" again (it may then be partly done).
```

- status: stop noted, 6 min ago | status running
  0.0 s; status; noted -360 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- status: stop noted, 6 min ago | status gone once
  0.5 s; status, status; noted -360 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- status: stop noted, 6 min ago | status gone once, then slowly running
  19.5 s; status, status; noted -360 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- status: stop noted, 6 min ago | status running, slowly
  14.5 s; status; noted -360 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- status: stop noted, 6 min ago | status expired, logged in
  0.0 s; status, login, status; noted -360 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None

```text
Still copying on the NAS: /s/a to /s/to/ (counting items; running for 10 min). Handle: `copy:FileStation_17918443788CE649B9`
A stop was sent at 2026-10-12 22:36:58 UTC, but it's still running 6 min later, so it doesn't look like it took effect. If the user still wants it canceled, call file_task with action="stop" again (it may then be partly done).
```

- status: stop noted, 6 min ago | status running, no counts
  0.0 s; status; noted -360 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None

```text
Still copying on the NAS: /s/a to /s/to/ (0 of 8,192 items, 0%; running for 10 min). Handle: `copy:FileStation_17918443788CE649B9`
A stop was sent at 2026-10-12 22:36:58 UTC, but the progress has moved since (then: 1 of 8,192 items, 50%), so it doesn't look like it took effect. If the user still wants it canceled, call file_task with action="stop" again (it may then be partly done).
```

- status: stop noted, 6 min ago | status running, nothing done yet
  0.0 s; status; noted -360 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None

```text
Still copying on the NAS: /s/a to /s/to/ (1 of 8,192 items, 75%; running for 10 min). Handle: `copy:FileStation_17918443788CE649B9`
A stop was sent at 2026-10-12 22:36:58 UTC, but the progress has moved since (then: 1 of 8,192 items, 50%), so it doesn't look like it took effect. If the user still wants it canceled, call file_task with action="stop" again (it may then be partly done).
```

- status: stop noted, 6 min ago | status moved
  0.0 s; status; noted -360 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None

```text
A stop was sent at 2026-10-12 22:36:58 UTC, and the task has ended since, so it may have stopped partway: check what's left.
[+] Copied 1 item(s) to /s/to/:
  a

Total size: 8 KiB
```

- status: stop noted, 6 min ago | status finished
  0.0 s; status; noted -360 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- status: stop noted, 6 min ago | status finished, at the last moment
  29.0 s; status; noted -360 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- status: stop noted, 6 min ago | status finished, slowly
  14.5 s; status; noted -360 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- stop: stop noted, 6 min ago | status finished
  0.0 s; status; noted -360 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- stop: stop noted, 6 min ago | status finished, slowly
  14.5 s; status; noted -360 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}

```text
That task had already finished, so nothing was stopped.
Copy finished: 8 KiB processed.
List the path to see the details.
```

- stop: no record | status finished
  0.0 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- stop: no record | status finished, slowly
  14.5 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- stop: no record | status running | stop 599 | then finished
  0.0 s; status, stop, status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- stop: no record | status running | stop 599 | then finished, slowly
  14.5 s; status, stop, status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- stop: no record | status gone | stop 599 | then finished
  1.0 s; status, status, status, stop, status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- stop: no record | status gone | stop 599 | then finished, slowly
  15.5 s; status, status, status, stop, status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- stop: no record | status no answer | stop 599 | then finished
  15.0 s; status, stop, status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- stop: no record | status no answer | stop 599 | then finished, slowly
  29.5 s; status, stop, status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- stop: no record | status 502 | stop 599 | then finished
  0.0 s; status, stop, status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- stop: no record | status 502 | stop 599 | then finished, slowly
  14.5 s; status, stop, status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}

```text
That task had already finished, so nothing was stopped.
Copy finished: 8 KiB processed.
DSM reported errors: task (DSM error 1002: Destination error during copy/move).
List the path to see the details.
```

- stop: no record | status failed
  0.0 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "error": {"code": 1002, "errors": [{"code": 414, "path": "/s/a"}]}}
- stop: no record | status running | stop 599 | then failed
  0.0 s; status, stop, status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "error": {"code": 1002, "errors": [{"code": 414, "path": "/s/a"}]}}
- stop: no record | status gone | stop 599 | then failed
  1.0 s; status, status, status, stop, status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "error": {"code": 1002, "errors": [{"code": 414, "path": "/s/a"}]}}
- stop: no record | status no answer | stop 599 | then failed
  15.0 s; status, stop, status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "error": {"code": 1002, "errors": [{"code": 414, "path": "/s/a"}]}}
- stop: no record | status 502 | stop 599 | then failed
  0.0 s; status, stop, status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "error": {"code": 1002, "errors": [{"code": 414, "path": "/s/a"}]}}

```text
That task had already finished, so nothing was stopped.
Copy finished: 8 KiB processed.
DSM reported errors: /s/a (DSM error 900: Failed to delete).
List the path to see the details.
```

- stop: no record | status delete failed
  0.0 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "errors": [{"code": 900, "path": "/s/a"}]}
- stop: no record | status running | stop 599 | then delete failed
  0.0 s; status, stop, status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "errors": [{"code": 900, "path": "/s/a"}]}
- stop: no record | status gone | stop 599 | then delete failed
  1.0 s; status, status, status, stop, status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "errors": [{"code": 900, "path": "/s/a"}]}
- stop: no record | status no answer | stop 599 | then delete failed
  15.0 s; status, stop, status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "errors": [{"code": 900, "path": "/s/a"}]}
- stop: no record | status 502 | stop 599 | then delete failed
  0.0 s; status, stop, status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "errors": [{"code": 900, "path": "/s/a"}]}

```text
ERROR unavailable, not retryable: Stop task failed for `copy:FileStation_17918443788CE649B9`: SYNO.FileStation.CopyMove/status: DSM answered HTTP 403. Nothing was stopped.
-> Run 'mcp-synology check --config <your config file>' (with no config file, set SYNOLOGY_HOST and SYNOLOGY_HTTPS, and SYNOLOGY_PORT if it isn't DSM's default, to what the server has, and leave out --config) to verify the host, port and https settings. Call file_task with this handle to see whether the task is still running, or list the path to see what's left.
```

- stop: no record | status 403
  0.0 s; status; no record
- stop: copy | status 403
  0.0 s; status; no note
- stop: ended | status 403
  0.0 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- stop: stop noted | status 403
  0.0 s; status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- stop: stop noted, unsettled | status 403
  0.0 s; status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: stop noted, no progress | status 403
  0.0 s; status; noted -60 s, None, counts None, unsettled, base None
- stop: stop noted, nothing done then | status 403
  0.0 s; status; noted -60 s, 0 of 8,192 items, 0%, counts (0, 0), settled, base None
- stop: stop noted, baseline later | status 403
  0.0 s; status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base 1 of 8,192 items, 60%
- stop: copy, one done before it | status 403
  0.0 s; status; no note
- stop: copy, one skipped before it | status 403
  0.0 s; status; no note
- stop: stop noted, 6 min ago | status 403
  0.0 s; status; noted -360 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None

```text
ERROR unavailable, not retryable: Stop task failed for `copy:FileStation_17918443788CE649B9`: SYNO.FileStation.CopyMove/status: DSM rejected the request with HTTP 414 (Request-URI Too Large). Nothing was stopped.
-> Something in front of the NAS (a reverse proxy) refused this short request: check its URL length limit. Call file_task with this handle to see whether the task is still running, or list the path to see what's left.
```

- stop: no record | status 414
  0.0 s; status; no record
- stop: copy | status 414
  0.0 s; status; no note
- stop: ended | status 414
  0.0 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- stop: stop noted | status 414
  0.0 s; status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- stop: stop noted, unsettled | status 414
  0.0 s; status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: stop noted, no progress | status 414
  0.0 s; status; noted -60 s, None, counts None, unsettled, base None
- stop: stop noted, nothing done then | status 414
  0.0 s; status; noted -60 s, 0 of 8,192 items, 0%, counts (0, 0), settled, base None
- stop: stop noted, baseline later | status 414
  0.0 s; status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base 1 of 8,192 items, 60%
- stop: copy, one done before it | status 414
  0.0 s; status; no note
- stop: copy, one skipped before it | status 414
  0.0 s; status; no note
- stop: stop noted, 6 min ago | status 414
  0.0 s; status; noted -360 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None

```text
ERROR unavailable, retryable: Stop task failed for `copy:FileStation_17918443788CE649B9`: SYNO.FileStation.CopyMove/status: the answer wasn't a DSM reply (Content-Type text/html). Nothing was stopped.
-> A reverse proxy or captive portal in front of the NAS may be answering instead of DSM (a login page, say). Try again shortly; if it keeps happening, check what's in front of the NAS, and run 'mcp-synology check --config <your config file>' (with no config file, set SYNOLOGY_HOST and SYNOLOGY_HTTPS, and SYNOLOGY_PORT if it isn't DSM's default, to what the server has, and leave out --config). Call file_task with this handle to see whether the task is still running, or list the path to see what's left.
```

- stop: no record | status a page
  0.0 s; status; no record
- stop: copy | status a page
  0.0 s; status; no note
- stop: ended | status a page
  0.0 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- stop: stop noted | status a page
  0.0 s; status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- stop: stop noted, unsettled | status a page
  0.0 s; status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: stop noted, no progress | status a page
  0.0 s; status; noted -60 s, None, counts None, unsettled, base None
- stop: stop noted, nothing done then | status a page
  0.0 s; status; noted -60 s, 0 of 8,192 items, 0%, counts (0, 0), settled, base None
- stop: stop noted, baseline later | status a page
  0.0 s; status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base 1 of 8,192 items, 60%
- stop: copy, one done before it | status a page
  0.0 s; status; no note
- stop: copy, one skipped before it | status a page
  0.0 s; status; no note
- stop: stop noted, 6 min ago | status a page
  0.0 s; status; noted -360 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None

```text
ERROR permission_denied, not retryable: Stop task failed (DSM error 105): Permission denied
-> The MCP service account may not have access. Check DSM user permissions.
```

- stop: no record | status 105
  0.0 s; status; no record
- stop: copy | status 105
  0.0 s; status; no note
- stop: move, others before it | status 105
  0.0 s; status; no note
- stop: delete | status 105
  0.0 s; status; no note
- stop: delete, not recursive | status 105
  0.0 s; status; no note
- stop: delete, bin known | status 105
  0.0 s; status; no note
- stop: delete of two | status 105
  0.0 s; status; no note
- stop: restore | status 105
  0.0 s; status; no note
- stop: ended | status 105
  0.0 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- stop: stop noted | status 105
  0.0 s; status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- stop: stop noted, unsettled | status 105
  0.0 s; status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: stop noted, no progress | status 105
  0.0 s; status; noted -60 s, None, counts None, unsettled, base None
- stop: delete, stop noted | status 105
  0.0 s; status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- stop: stop noted, nothing done then | status 105
  0.0 s; status; noted -60 s, 0 of 8,192 items, 0%, counts (0, 0), settled, base None
- stop: stop noted, baseline later | status 105
  0.0 s; status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base 1 of 8,192 items, 60%
- stop: copy, one done before it | status 105
  0.0 s; status; no note
- stop: copy, one skipped before it | status 105
  0.0 s; status; no note
- stop: an ID without a time | status 105
  0.0 s; status; no note
- stop: stop noted, 6 min ago | status 105
  0.0 s; status; noted -360 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- stop: no record | status running | stop 105
  0.0 s; status, stop; no record
- stop: copy | status running | stop 105
  0.0 s; status, stop; no note
- stop: stop noted | status running | stop 105
  0.0 s; status, stop; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- stop: no record | status running, no counts | stop 105
  0.0 s; status, stop; no record
- stop: copy | status running, no counts | stop 105
  0.0 s; status, stop; no note
- stop: no record | status running, nothing done yet | stop 105
  0.0 s; status, stop; no record
- stop: copy | status running, nothing done yet | stop 105
  0.0 s; status, stop; no note
- stop: no record | status moved | stop 105
  0.0 s; status, stop; no record
- stop: copy | status moved | stop 105
  0.0 s; status, stop; no note
- stop: no record | status gone | stop 105
  1.0 s; status, status, status, stop; no record
- stop: copy | status gone | stop 105
  1.0 s; status, status, status, stop; no note
- stop: stop noted | status gone | stop 105
  1.0 s; status, status, status, stop; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- stop: no record | status gone once | stop 105
  0.5 s; status, status, stop; no record
- stop: copy | status gone once | stop 105
  0.5 s; status, status, stop; no note
- stop: no record | status gone, slowly | stop 105
  14.5 s; status, stop; no record
- stop: copy | status gone, slowly | stop 105
  14.5 s; status, stop; no note
- stop: no record | status gone in 9 s | stop 105
  18.9 s; status, status, stop; no record
- stop: copy | status gone in 9 s | stop 105
  18.9 s; status, status, stop; no note
- stop: no record | status gone once, then slowly running | stop 105
  19.5 s; status, status, stop; no record
- stop: copy | status gone once, then slowly running | stop 105
  19.5 s; status, status, stop; no note
- stop: no record | status running, slowly | stop 105
  14.5 s; status, stop; no record
- stop: copy | status running, slowly | stop 105
  14.5 s; status, stop; no note
- stop: no record | status finished, at the last moment | stop 105
  15.0 s; status, stop; no record
- stop: copy | status finished, at the last moment | stop 105
  15.0 s; status, stop; no note
- stop: no record | status no data | stop 105
  0.0 s; status, stop; no record
- stop: copy | status no data | stop 105
  0.0 s; status, stop; no note
- stop: no record | status no answer | stop 105
  15.0 s; status, stop; no record
- stop: copy | status no answer | stop 105
  15.0 s; status, stop; no note
- stop: no record | status no connection | stop 105
  0.0 s; status, stop; no record
- stop: copy | status no connection | stop 105
  0.0 s; status, stop; no note
- stop: no record | status dropped | stop 105
  0.0 s; status, status, stop; no record
- stop: copy | status dropped | stop 105
  0.0 s; status, status, stop; no note
- stop: no record | status 500 | stop 105
  0.0 s; status, stop; no record
- stop: copy | status 500 | stop 105
  0.0 s; status, stop; no note
- stop: no record | status 502 | stop 105
  0.0 s; status, stop; no record
- stop: copy | status 502 | stop 105
  0.0 s; status, stop; no note
- stop: no record | status running | stop 599 | then 105
  0.0 s; status, stop, status; no record
- stop: copy | status running | stop 599 | then 105
  0.0 s; status, stop, status; no note
- stop: no record | status gone | stop 599 | then 105
  1.0 s; status, status, status, stop, status; no record
- stop: copy | status gone | stop 599 | then 105
  1.0 s; status, status, status, stop, status; no note
- stop: no record | status no answer | stop 599 | then 105
  15.0 s; status, stop, status; no record
- stop: copy | status no answer | stop 599 | then 105
  15.0 s; status, stop, status; no note
- stop: no record | status 502 | stop 599 | then 105
  0.0 s; status, stop, status; no record
- stop: copy | status 502 | stop 599 | then 105
  0.0 s; status, stop, status; no note

```text
ERROR unavailable, retryable: Stop task failed: the session had expired when the status request for `copy:FileStation_17918443788CE649B9` was sent, and logging in again failed (HTTP 502). Nothing was stopped.
-> Try the stop again shortly: DSM may be busy. Call file_task with this handle to see whether the task is still running.
```

- stop: no record | status expired, login 502
  0.0 s; status, login; no record
- stop: copy | status expired, login 502
  0.0 s; status, login; no note
- stop: ended | status expired, login 502
  0.0 s; status, login; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- stop: stop noted | status expired, login 502
  0.0 s; status, login; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- stop: stop noted, unsettled | status expired, login 502
  0.0 s; status, login; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: stop noted, no progress | status expired, login 502
  0.0 s; status, login; noted -60 s, None, counts None, unsettled, base None
- stop: stop noted, nothing done then | status expired, login 502
  0.0 s; status, login; noted -60 s, 0 of 8,192 items, 0%, counts (0, 0), settled, base None
- stop: stop noted, baseline later | status expired, login 502
  0.0 s; status, login; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base 1 of 8,192 items, 60%
- stop: copy, one done before it | status expired, login 502
  0.0 s; status, login; no note
- stop: copy, one skipped before it | status expired, login 502
  0.0 s; status, login; no note
- stop: stop noted, 6 min ago | status expired, login 502
  0.0 s; status, login; noted -360 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None

```text
ERROR auth_failed, not retryable: Stop task failed (DSM error 400): Invalid username or password.
-> Check the NAS in DSM (Log Center, Resource Monitor) before trying again.
```

- stop: no record | status expired, login refused
  0.0 s; status, login; no record
- stop: copy | status expired, login refused
  0.0 s; status, login; no note
- stop: move, others before it | status expired, login refused
  0.0 s; status, login; no note
- stop: delete | status expired, login refused
  0.0 s; status, login; no note
- stop: delete, not recursive | status expired, login refused
  0.0 s; status, login; no note
- stop: delete, bin known | status expired, login refused
  0.0 s; status, login; no note
- stop: delete of two | status expired, login refused
  0.0 s; status, login; no note
- stop: restore | status expired, login refused
  0.0 s; status, login; no note
- stop: ended | status expired, login refused
  0.0 s; status, login; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- stop: stop noted | status expired, login refused
  0.0 s; status, login; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- stop: stop noted, unsettled | status expired, login refused
  0.0 s; status, login; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: stop noted, no progress | status expired, login refused
  0.0 s; status, login; noted -60 s, None, counts None, unsettled, base None
- stop: delete, stop noted | status expired, login refused
  0.0 s; status, login; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- stop: stop noted, nothing done then | status expired, login refused
  0.0 s; status, login; noted -60 s, 0 of 8,192 items, 0%, counts (0, 0), settled, base None
- stop: stop noted, baseline later | status expired, login refused
  0.0 s; status, login; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base 1 of 8,192 items, 60%
- stop: copy, one done before it | status expired, login refused
  0.0 s; status, login; no note
- stop: copy, one skipped before it | status expired, login refused
  0.0 s; status, login; no note
- stop: an ID without a time | status expired, login refused
  0.0 s; status, login; no note
- stop: stop noted, 6 min ago | status expired, login refused
  0.0 s; status, login; noted -360 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- stop: no record | status running | stop expired, login refused
  0.0 s; status, stop, login; no record
- stop: copy | status running | stop expired, login refused
  0.0 s; status, stop, login; no note
- stop: stop noted | status running | stop expired, login refused
  0.0 s; status, stop, login; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- stop: no record | status running, no counts | stop expired, login refused
  0.0 s; status, stop, login; no record
- stop: copy | status running, no counts | stop expired, login refused
  0.0 s; status, stop, login; no note
- stop: no record | status running, nothing done yet | stop expired, login refused
  0.0 s; status, stop, login; no record
- stop: copy | status running, nothing done yet | stop expired, login refused
  0.0 s; status, stop, login; no note
- stop: no record | status moved | stop expired, login refused
  0.0 s; status, stop, login; no record
- stop: copy | status moved | stop expired, login refused
  0.0 s; status, stop, login; no note
- stop: no record | status gone | stop expired, login refused
  1.0 s; status, status, status, stop, login; no record
- stop: copy | status gone | stop expired, login refused
  1.0 s; status, status, status, stop, login; no note
- stop: stop noted | status gone | stop expired, login refused
  1.0 s; status, status, status, stop, login; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- stop: no record | status gone once | stop expired, login refused
  0.5 s; status, status, stop, login; no record
- stop: copy | status gone once | stop expired, login refused
  0.5 s; status, status, stop, login; no note
- stop: no record | status gone, slowly | stop expired, login refused
  14.5 s; status, stop, login; no record
- stop: copy | status gone, slowly | stop expired, login refused
  14.5 s; status, stop, login; no note
- stop: no record | status gone in 9 s | stop expired, login refused
  18.9 s; status, status, stop, login; no record
- stop: copy | status gone in 9 s | stop expired, login refused
  18.9 s; status, status, stop, login; no note
- stop: no record | status gone once, then slowly running | stop expired, login refused
  19.5 s; status, status, stop, login; no record
- stop: copy | status gone once, then slowly running | stop expired, login refused
  19.5 s; status, status, stop, login; no note
- stop: no record | status running, slowly | stop expired, login refused
  14.5 s; status, stop, login; no record
- stop: copy | status running, slowly | stop expired, login refused
  14.5 s; status, stop, login; no note
- stop: no record | status finished, at the last moment | stop expired, login refused
  15.0 s; status, stop, login; no record
- stop: copy | status finished, at the last moment | stop expired, login refused
  15.0 s; status, stop, login; no note
- stop: no record | status no data | stop expired, login refused
  0.0 s; status, stop, login; no record
- stop: copy | status no data | stop expired, login refused
  0.0 s; status, stop, login; no note
- stop: no record | status no answer | stop expired, login refused
  15.0 s; status, stop, login; no record
- stop: copy | status no answer | stop expired, login refused
  15.0 s; status, stop, login; no note
- stop: no record | status no connection | stop expired, login refused
  0.0 s; status, stop, login; no record
- stop: copy | status no connection | stop expired, login refused
  0.0 s; status, stop, login; no note
- stop: no record | status dropped | stop expired, login refused
  0.0 s; status, status, stop, login; no record
- stop: copy | status dropped | stop expired, login refused
  0.0 s; status, status, stop, login; no note
- stop: no record | status 500 | stop expired, login refused
  0.0 s; status, stop, login; no record
- stop: copy | status 500 | stop expired, login refused
  0.0 s; status, stop, login; no note
- stop: no record | status 502 | stop expired, login refused
  0.0 s; status, stop, login; no record
- stop: copy | status 502 | stop expired, login refused
  0.0 s; status, stop, login; no note
- stop: no record | status running | stop 599 | then expired, login refused
  0.0 s; status, stop, status, login; no record
- stop: copy | status running | stop 599 | then expired, login refused
  0.0 s; status, stop, status, login; no note
- stop: no record | status gone | stop 599 | then expired, login refused
  1.0 s; status, status, status, stop, status, login; no record
- stop: copy | status gone | stop 599 | then expired, login refused
  1.0 s; status, status, status, stop, status, login; no note
- stop: no record | status no answer | stop 599 | then expired, login refused
  15.0 s; status, stop, status, login; no record
- stop: copy | status no answer | stop 599 | then expired, login refused
  15.0 s; status, stop, status, login; no note
- stop: no record | status 502 | stop 599 | then expired, login refused
  0.0 s; status, stop, status, login; no record
- stop: copy | status 502 | stop 599 | then expired, login refused
  0.0 s; status, stop, status, login; no note

```text
ERROR timeout, retryable: Stop task failed: the session had expired when the status request for `copy:FileStation_17918443788CE649B9` was sent, and logging in again failed (it took over 15.5 s). Nothing was stopped.
-> Try the stop again shortly: DSM may be busy. Call file_task with this handle to see whether the task is still running.
```

- stop: no record | status expired, login silent
  15.5 s; status, login; no record
- stop: copy | status expired, login silent
  15.5 s; status, login; no note
- stop: ended | status expired, login silent
  15.5 s; status, login; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- stop: stop noted | status expired, login silent
  15.5 s; status, login; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- stop: stop noted, unsettled | status expired, login silent
  15.5 s; status, login; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: stop noted, no progress | status expired, login silent
  15.5 s; status, login; noted -60 s, None, counts None, unsettled, base None
- stop: stop noted, nothing done then | status expired, login silent
  15.5 s; status, login; noted -60 s, 0 of 8,192 items, 0%, counts (0, 0), settled, base None
- stop: stop noted, baseline later | status expired, login silent
  15.5 s; status, login; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base 1 of 8,192 items, 60%
- stop: copy, one done before it | status expired, login silent
  15.5 s; status, login; no note
- stop: copy, one skipped before it | status expired, login silent
  15.5 s; status, login; no note
- stop: stop noted, 6 min ago | status expired, login silent
  15.5 s; status, login; noted -360 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None

```text
That task had already finished, so nothing was stopped.
[+] Copied 1 item(s) to /s/to/:
  a

Total size: 8 KiB
```

- stop: copy | status finished
  0.0 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- stop: copy | status finished, slowly
  14.5 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- stop: ended | status finished
  0.0 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- stop: ended | status finished, slowly
  14.5 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- stop: an ID without a time | status finished
  0.0 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- stop: an ID without a time | status finished, slowly
  14.5 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- stop: copy | status finished | details slow
  0.0 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- stop: copy | status finished, slowly | details slow
  14.5 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- stop: ended | status finished | details slow
  0.0 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- stop: ended | status finished, slowly | details slow
  14.5 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- stop: copy | status running | stop 599 | then finished
  0.0 s; status, stop, status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- stop: copy | status running | stop 599 | then finished, slowly
  14.5 s; status, stop, status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- stop: copy | status gone | stop 599 | then finished
  1.0 s; status, status, status, stop, status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- stop: copy | status gone | stop 599 | then finished, slowly
  15.5 s; status, status, status, stop, status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- stop: copy | status no answer | stop 599 | then finished
  15.0 s; status, stop, status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- stop: copy | status no answer | stop 599 | then finished, slowly
  29.5 s; status, stop, status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- stop: copy | status 502 | stop 599 | then finished
  0.0 s; status, stop, status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- stop: copy | status 502 | stop 599 | then finished, slowly
  14.5 s; status, stop, status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- stop: ended | status gone | stop ok
  0.0 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- stop: ended | status no answer | stop ok
  15.0 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- stop: ended | status 502 | stop ok
  0.0 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}

```text
That task had already finished, so nothing was stopped.
[!] Moved 1 item(s) to /s/to/:
  a

Total size: 8 KiB

Moved sources removed from /s/: a.

Already moved before this task: /s/b.

Before this task: Skipped in whole or in part, as an item of that name is already at the destination (not compared): /s/c. A skipped file is still at the source; a skipped folder keeps the items skipped. Pass overwrite=true to replace them, unless what's there came from this or an earlier call of yours: that would replace it, possibly with no copy in the recycle bin.
```

- stop: move, others before it | status finished
  0.0 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- stop: move, others before it | status finished, slowly
  14.5 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}

```text
ERROR unavailable, not retryable: Stop task failed for `move:FileStation_17918443788CE649B9`: SYNO.FileStation.CopyMove/status: DSM answered HTTP 403. Nothing was stopped.
-> Run 'mcp-synology check --config <your config file>' (with no config file, set SYNOLOGY_HOST and SYNOLOGY_HTTPS, and SYNOLOGY_PORT if it isn't DSM's default, to what the server has, and leave out --config) to verify the host, port and https settings. Call file_task with this handle to see whether the task is still running, or list the path to see what's left.
```

- stop: move, others before it | status 403
  0.0 s; status; no note

```text
ERROR unavailable, not retryable: Stop task failed for `move:FileStation_17918443788CE649B9`: SYNO.FileStation.CopyMove/status: DSM rejected the request with HTTP 414 (Request-URI Too Large). Nothing was stopped.
-> Something in front of the NAS (a reverse proxy) refused this short request: check its URL length limit. Call file_task with this handle to see whether the task is still running, or list the path to see what's left.
```

- stop: move, others before it | status 414
  0.0 s; status; no note

```text
ERROR unavailable, retryable: Stop task failed for `move:FileStation_17918443788CE649B9`: SYNO.FileStation.CopyMove/status: the answer wasn't a DSM reply (Content-Type text/html). Nothing was stopped.
-> A reverse proxy or captive portal in front of the NAS may be answering instead of DSM (a login page, say). Try again shortly; if it keeps happening, check what's in front of the NAS, and run 'mcp-synology check --config <your config file>' (with no config file, set SYNOLOGY_HOST and SYNOLOGY_HTTPS, and SYNOLOGY_PORT if it isn't DSM's default, to what the server has, and leave out --config). Call file_task with this handle to see whether the task is still running, or list the path to see what's left.
```

- stop: move, others before it | status a page
  0.0 s; status; no note

```text
ERROR unavailable, retryable: Stop task failed: the session had expired when the status request for `move:FileStation_17918443788CE649B9` was sent, and logging in again failed (HTTP 502). Nothing was stopped.
-> Try the stop again shortly: DSM may be busy. Call file_task with this handle to see whether the task is still running.
```

- stop: move, others before it | status expired, login 502
  0.0 s; status, login; no note

```text
ERROR timeout, retryable: Stop task failed: the session had expired when the status request for `move:FileStation_17918443788CE649B9` was sent, and logging in again failed (it took over 15.5 s). Nothing was stopped.
-> Try the stop again shortly: DSM may be busy. Call file_task with this handle to see whether the task is still running.
```

- stop: move, others before it | status expired, login silent
  15.5 s; status, login; no note

```text
That task had already finished, so nothing was stopped.
[+] Deleted 1 item(s):
  /s/a

Recycle bin is enabled on /s — files can be recovered with list_recycle_bin and restore_from_recycle_bin. Empty folders aren't kept in the bin.
```

- stop: delete | status finished
  0.0 s; status, List list; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- stop: delete | status finished, slowly
  14.5 s; status, List list; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- stop: delete, not recursive | status finished
  0.0 s; status, List list; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- stop: delete, not recursive | status finished, slowly
  14.5 s; status, List list; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- stop: delete, bin known | status finished
  0.0 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- stop: delete, bin known | status finished, slowly
  14.5 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}

```text
ERROR unavailable, not retryable: Stop task failed for `delete:FileStation_17918443788CE649B9`: SYNO.FileStation.Delete/status: DSM answered HTTP 403. Nothing was stopped.
-> Run 'mcp-synology check --config <your config file>' (with no config file, set SYNOLOGY_HOST and SYNOLOGY_HTTPS, and SYNOLOGY_PORT if it isn't DSM's default, to what the server has, and leave out --config) to verify the host, port and https settings. Call file_task with this handle to see whether the task is still running, or list the path to see what's left.
```

- stop: delete | status 403
  0.0 s; status; no note
- stop: delete, not recursive | status 403
  0.0 s; status; no note
- stop: delete, bin known | status 403
  0.0 s; status; no note
- stop: delete of two | status 403
  0.0 s; status; no note
- stop: delete, stop noted | status 403
  0.0 s; status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None

```text
ERROR unavailable, not retryable: Stop task failed for `delete:FileStation_17918443788CE649B9`: SYNO.FileStation.Delete/status: DSM rejected the request with HTTP 414 (Request-URI Too Large). Nothing was stopped.
-> Something in front of the NAS (a reverse proxy) refused this short request: check its URL length limit. Call file_task with this handle to see whether the task is still running, or list the path to see what's left.
```

- stop: delete | status 414
  0.0 s; status; no note
- stop: delete, not recursive | status 414
  0.0 s; status; no note
- stop: delete, bin known | status 414
  0.0 s; status; no note
- stop: delete of two | status 414
  0.0 s; status; no note
- stop: delete, stop noted | status 414
  0.0 s; status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None

```text
ERROR unavailable, retryable: Stop task failed for `delete:FileStation_17918443788CE649B9`: SYNO.FileStation.Delete/status: the answer wasn't a DSM reply (Content-Type text/html). Nothing was stopped.
-> A reverse proxy or captive portal in front of the NAS may be answering instead of DSM (a login page, say). Try again shortly; if it keeps happening, check what's in front of the NAS, and run 'mcp-synology check --config <your config file>' (with no config file, set SYNOLOGY_HOST and SYNOLOGY_HTTPS, and SYNOLOGY_PORT if it isn't DSM's default, to what the server has, and leave out --config). Call file_task with this handle to see whether the task is still running, or list the path to see what's left.
```

- stop: delete | status a page
  0.0 s; status; no note
- stop: delete, not recursive | status a page
  0.0 s; status; no note
- stop: delete, bin known | status a page
  0.0 s; status; no note
- stop: delete of two | status a page
  0.0 s; status; no note
- stop: delete, stop noted | status a page
  0.0 s; status; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None

```text
ERROR unavailable, retryable: Stop task failed: the session had expired when the status request for `delete:FileStation_17918443788CE649B9` was sent, and logging in again failed (HTTP 502). Nothing was stopped.
-> Try the stop again shortly: DSM may be busy. Call file_task with this handle to see whether the task is still running.
```

- stop: delete | status expired, login 502
  0.0 s; status, login; no note
- stop: delete, not recursive | status expired, login 502
  0.0 s; status, login; no note
- stop: delete, bin known | status expired, login 502
  0.0 s; status, login; no note
- stop: delete of two | status expired, login 502
  0.0 s; status, login; no note
- stop: delete, stop noted | status expired, login 502
  0.0 s; status, login; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None

```text
ERROR timeout, retryable: Stop task failed: the session had expired when the status request for `delete:FileStation_17918443788CE649B9` was sent, and logging in again failed (it took over 15.5 s). Nothing was stopped.
-> Try the stop again shortly: DSM may be busy. Call file_task with this handle to see whether the task is still running.
```

- stop: delete | status expired, login silent
  15.5 s; status, login; no note
- stop: delete, not recursive | status expired, login silent
  15.5 s; status, login; no note
- stop: delete, bin known | status expired, login silent
  15.5 s; status, login; no note
- stop: delete of two | status expired, login silent
  15.5 s; status, login; no note
- stop: delete, stop noted | status expired, login silent
  15.5 s; status, login; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None

```text
That task had already finished, so nothing was stopped.
Delete finished: 2 items processed.
List the path to see the details.
Its items:
  /s/a
  /s/b
```

- stop: delete of two | status finished
  0.0 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- stop: delete of two | status finished, slowly
  14.5 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}

```text
That task had already finished, so nothing was stopped.
Delete finished: 2 items processed.
DSM reported errors: task (DSM error 1002: Destination error during copy/move).
List the path to see the details.
Its items:
  /s/a
  /s/b
```

- stop: delete of two | status failed
  0.0 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "error": {"code": 1002, "errors": [{"code": 414, "path": "/s/a"}]}}

```text
That task had already finished, so nothing was stopped.
Delete finished: 2 items processed.
DSM reported errors: /s/a (DSM error 900: Failed to delete).
List the path to see the details.
Its items:
  /s/a
  /s/b
```

- stop: delete of two | status delete failed
  0.0 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "errors": [{"code": 900, "path": "/s/a"}]}

```text
That task had already finished, so nothing was stopped.
[+] Restored from /s recycle bin: 1 item(s) to /s/to/:
  a

Total size: 8 KiB

Restored items removed from /s/#recycle/: a.
```

- stop: restore | status finished
  0.0 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- stop: restore | status finished, slowly
  14.5 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}

```text
ERROR unavailable, not retryable: Stop task failed for `restore:FileStation_17918443788CE649B9`: SYNO.FileStation.CopyMove/status: DSM answered HTTP 403. Nothing was stopped.
-> Run 'mcp-synology check --config <your config file>' (with no config file, set SYNOLOGY_HOST and SYNOLOGY_HTTPS, and SYNOLOGY_PORT if it isn't DSM's default, to what the server has, and leave out --config) to verify the host, port and https settings. Call file_task with this handle to see whether the task is still running, or list the path to see what's left.
```

- stop: restore | status 403
  0.0 s; status; no note

```text
ERROR unavailable, not retryable: Stop task failed for `restore:FileStation_17918443788CE649B9`: SYNO.FileStation.CopyMove/status: DSM rejected the request with HTTP 414 (Request-URI Too Large). Nothing was stopped.
-> Something in front of the NAS (a reverse proxy) refused this short request: check its URL length limit. Call file_task with this handle to see whether the task is still running, or list the path to see what's left.
```

- stop: restore | status 414
  0.0 s; status; no note

```text
ERROR unavailable, retryable: Stop task failed for `restore:FileStation_17918443788CE649B9`: SYNO.FileStation.CopyMove/status: the answer wasn't a DSM reply (Content-Type text/html). Nothing was stopped.
-> A reverse proxy or captive portal in front of the NAS may be answering instead of DSM (a login page, say). Try again shortly; if it keeps happening, check what's in front of the NAS, and run 'mcp-synology check --config <your config file>' (with no config file, set SYNOLOGY_HOST and SYNOLOGY_HTTPS, and SYNOLOGY_PORT if it isn't DSM's default, to what the server has, and leave out --config). Call file_task with this handle to see whether the task is still running, or list the path to see what's left.
```

- stop: restore | status a page
  0.0 s; status; no note

```text
ERROR unavailable, retryable: Stop task failed: the session had expired when the status request for `restore:FileStation_17918443788CE649B9` was sent, and logging in again failed (HTTP 502). Nothing was stopped.
-> Try the stop again shortly: DSM may be busy. Call file_task with this handle to see whether the task is still running.
```

- stop: restore | status expired, login 502
  0.0 s; status, login; no note

```text
ERROR timeout, retryable: Stop task failed: the session had expired when the status request for `restore:FileStation_17918443788CE649B9` was sent, and logging in again failed (it took over 15.5 s). Nothing was stopped.
-> Try the stop again shortly: DSM may be busy. Call file_task with this handle to see whether the task is still running.
```

- stop: restore | status expired, login silent
  15.5 s; status, login; no note

```text
That task had already finished, so nothing was stopped.
[+] Copied 1 item(s) to /s/to/:
  a

Total size: 8 KiB

Already copied before this task: /s/b.
```

- stop: copy, one done before it | status finished
  0.0 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- stop: copy, one done before it | status finished, slowly
  14.5 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}

```text
That task had already finished, so nothing was stopped.
[!] Copied 1 item(s) to /s/to/:
  a

Total size: 8 KiB

Before this task: Skipped in whole or in part, as an item of that name is already at the destination (not compared): /s/c. Pass overwrite=true to replace them, unless what's there came from this or an earlier call of yours: that would replace it, possibly with no copy in the recycle bin.
```

- stop: copy, one skipped before it | status finished
  0.0 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- stop: copy, one skipped before it | status finished, slowly
  14.5 s; status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}

```text
ERROR unavailable, not retryable: Stop task failed for `copy:FileStation_x`: SYNO.FileStation.CopyMove/status: DSM answered HTTP 403. Nothing was stopped.
-> Run 'mcp-synology check --config <your config file>' (with no config file, set SYNOLOGY_HOST and SYNOLOGY_HTTPS, and SYNOLOGY_PORT if it isn't DSM's default, to what the server has, and leave out --config) to verify the host, port and https settings. Call file_task with this handle to see whether the task is still running, or list the path to see what's left.
```

- stop: an ID without a time | status 403
  0.0 s; status; no note

```text
ERROR unavailable, not retryable: Stop task failed for `copy:FileStation_x`: SYNO.FileStation.CopyMove/status: DSM rejected the request with HTTP 414 (Request-URI Too Large). Nothing was stopped.
-> Something in front of the NAS (a reverse proxy) refused this short request: check its URL length limit. Call file_task with this handle to see whether the task is still running, or list the path to see what's left.
```

- stop: an ID without a time | status 414
  0.0 s; status; no note

```text
ERROR unavailable, retryable: Stop task failed for `copy:FileStation_x`: SYNO.FileStation.CopyMove/status: the answer wasn't a DSM reply (Content-Type text/html). Nothing was stopped.
-> A reverse proxy or captive portal in front of the NAS may be answering instead of DSM (a login page, say). Try again shortly; if it keeps happening, check what's in front of the NAS, and run 'mcp-synology check --config <your config file>' (with no config file, set SYNOLOGY_HOST and SYNOLOGY_HTTPS, and SYNOLOGY_PORT if it isn't DSM's default, to what the server has, and leave out --config). Call file_task with this handle to see whether the task is still running, or list the path to see what's left.
```

- stop: an ID without a time | status a page
  0.0 s; status; no note

```text
ERROR unavailable, retryable: Stop task failed: the session had expired when the status request for `copy:FileStation_x` was sent, and logging in again failed (HTTP 502). Nothing was stopped.
-> Try the stop again shortly: DSM may be busy. Call file_task with this handle to see whether the task is still running.
```

- stop: an ID without a time | status expired, login 502
  0.0 s; status, login; no note

```text
ERROR timeout, retryable: Stop task failed: the session had expired when the status request for `copy:FileStation_x` was sent, and logging in again failed (it took over 15.5 s). Nothing was stopped.
-> Try the stop again shortly: DSM may be busy. Call file_task with this handle to see whether the task is still running.
```

- stop: an ID without a time | status expired, login silent
  15.5 s; status, login; no note

```text
Delete finished: 2 items processed.
List the path to see the details.
(DSM was too slow to check the details, such as what's at the destination or in the recycle bin: file_task with this handle shows them.)
```

- status: delete | status finished, at the last moment | details slow
  45.0 s; status, List list; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}

```text
[+] Deleted 1 item(s):
  /s/a

Couldn't check whether /s has its recycle bin enabled (DSM didn't answer); list_recycle_bin shows whether these files can be recovered.
```

- status: delete | status finished | details slow
  30.0 s; status, List list; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- status: delete | status finished, slowly | details slow
  44.5 s; status, List list; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}

```text
That task had already finished, so nothing was stopped.
[+] Deleted 1 item(s):
  /s/a

Couldn't check whether /s has its recycle bin enabled (DSM didn't answer); list_recycle_bin shows whether these files can be recovered.
```

- stop: delete | status finished | details slow
  30.0 s; status, List list; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- stop: delete | status finished, slowly | details slow
  44.5 s; status, List list; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}

```text
Stopped copy of `copy:FileStation_17918443788CE649B9`; it may be partly done. List the path to see what's left.
```

- stop: no record | status running | stop ok
  0.0 s; status, stop; no record
- stop: no record | status running | stop ok, slowly
  14.0 s; status, stop; no record
- stop: no record | status running | stop expired, logged in
  0.0 s; status, stop, login, stop; no record
- stop: no record | status running, no counts | stop ok
  0.0 s; status, stop; no record
- stop: no record | status running, no counts | stop ok, slowly
  14.0 s; status, stop; no record
- stop: no record | status running, no counts | stop expired, logged in
  0.0 s; status, stop, login, stop; no record
- stop: no record | status running, nothing done yet | stop ok
  0.0 s; status, stop; no record
- stop: no record | status running, nothing done yet | stop ok, slowly
  14.0 s; status, stop; no record
- stop: no record | status running, nothing done yet | stop expired, logged in
  0.0 s; status, stop, login, stop; no record
- stop: no record | status moved | stop ok
  0.0 s; status, stop; no record
- stop: no record | status moved | stop ok, slowly
  14.0 s; status, stop; no record
- stop: no record | status moved | stop expired, logged in
  0.0 s; status, stop, login, stop; no record
- stop: no record | status gone once | stop ok
  0.5 s; status, status, stop; no record
- stop: no record | status gone once | stop ok, slowly
  14.5 s; status, status, stop; no record
- stop: no record | status gone once | stop expired, logged in
  0.5 s; status, status, stop, login, stop; no record
- stop: no record | status gone once, then slowly running | stop ok
  19.5 s; status, status, stop; no record
- stop: no record | status gone once, then slowly running | stop ok, slowly
  33.5 s; status, status, stop; no record
- stop: no record | status gone once, then slowly running | stop expired, logged in
  19.5 s; status, status, stop, login, stop; no record
- stop: no record | status running, slowly | stop ok
  14.5 s; status, stop; no record
- stop: no record | status running, slowly | stop ok, slowly
  28.5 s; status, stop; no record
- stop: no record | status running, slowly | stop expired, logged in
  14.5 s; status, stop, login, stop; no record
- stop: no record | status expired, logged in | stop ok
  0.0 s; status, login, status, stop; no record
- stop: no record | status expired, logged in | stop ok, slowly
  0.0 s; status, login, status, stop; no record
- stop: no record | status expired, logged in | stop 401
  0.0 s; status, login, status, stop; no record
- stop: no record | status expired, logged in | stop 599
  0.0 s; status, login, status, stop; no record
- stop: no record | status expired, logged in | stop 504
  0.0 s; status, login, status, stop; no record
- stop: no record | status expired, logged in | stop no answer
  0.0 s; status, login, status, stop; no record
- stop: no record | status expired, logged in | stop no connection
  0.0 s; status, login, status, stop; no record
- stop: no record | status expired, logged in | stop dropped
  0.0 s; status, login, status, stop; no record
- stop: no record | status expired, logged in | stop 500
  0.0 s; status, login, status, stop; no record
- stop: no record | status expired, logged in | stop 502
  0.0 s; status, login, status, stop; no record
- stop: no record | status expired, logged in | stop 403
  0.0 s; status, login, status, stop; no record
- stop: no record | status expired, logged in | stop 414
  0.0 s; status, login, status, stop; no record
- stop: no record | status expired, logged in | stop a page
  0.0 s; status, login, status, stop; no record
- stop: no record | status expired, logged in | stop 105
  0.0 s; status, login, status, stop; no record
- stop: no record | status expired, logged in | stop expired, login 502
  0.0 s; status, login, status, stop; no record
- stop: no record | status expired, logged in | stop expired, login refused
  0.0 s; status, login, status, stop; no record
- stop: no record | status expired, logged in | stop expired, login silent
  0.0 s; status, login, status, stop; no record
- stop: no record | status expired, logged in | stop expired, logged in
  0.0 s; status, login, status, stop; no record

```text
DSM didn't accept the stop (error 401), and the task is still running (1 of 8,192 items, 50%). Try the stop again; if DSM keeps refusing it, stop it in DSM's File Station.
```

- stop: no record | status running | stop 401
  0.0 s; status, stop, status; no record
- stop: copy | status running | stop 401
  0.0 s; status, stop, status; no note
- stop: stop noted | status running | stop 401
  0.0 s; status, stop, status; no note
- stop: no record | status gone once | stop 401
  1.0 s; status, status, stop, status, status; no record
- stop: copy | status gone once | stop 401
  1.0 s; status, status, stop, status, status; no note
- stop: no record | status gone once, then slowly running | stop 401
  39.0 s; status, status, stop, status, status; no record
- stop: copy | status gone once, then slowly running | stop 401
  39.0 s; status, status, stop, status, status; no note
- stop: no record | status running, slowly | stop 401
  29.0 s; status, stop, status; no record
- stop: copy | status running, slowly | stop 401
  29.0 s; status, stop, status; no note

```text
DSM didn't accept the stop (error 599), and the task is still running (1 of 8,192 items, 50%). Try the stop again; if DSM keeps refusing it, stop it in DSM's File Station.
```

- stop: no record | status running | stop 599
  0.0 s; status, stop, status; no record
- stop: copy | status running | stop 599
  0.0 s; status, stop, status; no note
- stop: stop noted | status running | stop 599
  0.0 s; status, stop, status; no note
- stop: no record | status gone once | stop 599
  1.0 s; status, status, stop, status, status; no record
- stop: copy | status gone once | stop 599
  1.0 s; status, status, stop, status, status; no note
- stop: no record | status gone once, then slowly running | stop 599
  39.0 s; status, status, stop, status, status; no record
- stop: copy | status gone once, then slowly running | stop 599
  39.0 s; status, status, stop, status, status; no note
- stop: no record | status running, slowly | stop 599
  29.0 s; status, stop, status; no record
- stop: copy | status running, slowly | stop 599
  29.0 s; status, stop, status; no note
- stop: no record | status running | stop 599 | then running
  0.0 s; status, stop, status; no record
- stop: no record | status running | stop 599 | then gone once, then slowly running
  19.5 s; status, stop, status, status; no record
- stop: no record | status running | stop 599 | then running, slowly
  14.5 s; status, stop, status; no record
- stop: no record | status running | stop 599 | then expired, logged in
  0.0 s; status, stop, status, login, status; no record
- stop: copy | status running | stop 599 | then running
  0.0 s; status, stop, status; no note
- stop: copy | status running | stop 599 | then gone once, then slowly running
  19.5 s; status, stop, status, status; no note
- stop: copy | status running | stop 599 | then running, slowly
  14.5 s; status, stop, status; no note
- stop: copy | status running | stop 599 | then expired, logged in
  0.0 s; status, stop, status, login, status; no note
- stop: no record | status gone | stop 599 | then running
  1.0 s; status, status, status, stop, status; no record
- stop: no record | status gone | stop 599 | then gone once, then slowly running
  20.5 s; status, status, status, stop, status, status; no record
- stop: no record | status gone | stop 599 | then running, slowly
  15.5 s; status, status, status, stop, status; no record
- stop: no record | status gone | stop 599 | then expired, logged in
  1.0 s; status, status, status, stop, status, login, status; no record
- stop: copy | status gone | stop 599 | then running
  1.0 s; status, status, status, stop, status; no note
- stop: copy | status gone | stop 599 | then gone once, then slowly running
  20.5 s; status, status, status, stop, status, status; no note
- stop: copy | status gone | stop 599 | then running, slowly
  15.5 s; status, status, status, stop, status; no note
- stop: copy | status gone | stop 599 | then expired, logged in
  1.0 s; status, status, status, stop, status, login, status; no note
- stop: no record | status no answer | stop 599 | then running
  15.0 s; status, stop, status; no record
- stop: no record | status no answer | stop 599 | then gone once, then slowly running
  34.5 s; status, stop, status, status; no record
- stop: no record | status no answer | stop 599 | then running, slowly
  29.5 s; status, stop, status; no record
- stop: no record | status no answer | stop 599 | then expired, logged in
  15.0 s; status, stop, status, login, status; no record
- stop: copy | status no answer | stop 599 | then running
  15.0 s; status, stop, status; no note
- stop: copy | status no answer | stop 599 | then gone once, then slowly running
  34.5 s; status, stop, status, status; no note
- stop: copy | status no answer | stop 599 | then running, slowly
  29.5 s; status, stop, status; no note
- stop: copy | status no answer | stop 599 | then expired, logged in
  15.0 s; status, stop, status, login, status; no note
- stop: no record | status 502 | stop 599 | then running
  0.0 s; status, stop, status; no record
- stop: no record | status 502 | stop 599 | then gone once, then slowly running
  19.5 s; status, stop, status, status; no record
- stop: no record | status 502 | stop 599 | then running, slowly
  14.5 s; status, stop, status; no record
- stop: no record | status 502 | stop 599 | then expired, logged in
  0.0 s; status, stop, status, login, status; no record
- stop: copy | status 502 | stop 599 | then running
  0.0 s; status, stop, status; no note
- stop: copy | status 502 | stop 599 | then gone once, then slowly running
  19.5 s; status, stop, status, status; no note
- stop: copy | status 502 | stop 599 | then running, slowly
  14.5 s; status, stop, status; no note
- stop: copy | status 502 | stop 599 | then expired, logged in
  0.0 s; status, stop, status, login, status; no note

```text
A stop was sent for the copy of `copy:FileStation_17918443788CE649B9`, but DSM hasn't confirmed it yet: the task still shows as running (1 of 8,192 items, 50%). DSM can be slow to confirm a stop that already took effect. Don't send another stop before 2026-10-12 22:47:58 UTC: if it still shows as running after that, the stop can be sent again. Check when the user asks, or before doing anything that depends on the result.
```

- stop: no record | status running | stop 504
  0.0 s; status, stop, status; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- stop: no record | status running | stop no answer
  15.0 s; status, stop, status; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- stop: no record | status running | stop 502
  0.0 s; status, stop, status; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- stop: no record | status gone once | stop 504
  1.0 s; status, status, stop, status, status; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- stop: no record | status gone once | stop no answer
  16.0 s; status, status, stop, status, status; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- stop: no record | status gone once | stop 502
  1.0 s; status, status, stop, status, status; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- stop: no record | status running | stop no answer | then running
  15.0 s; status, stop, status; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- stop: no record | status running | stop no answer | then gone once, then slowly running
  34.5 s; status, stop, status, status; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- stop: no record | status running | stop no answer | then running, slowly
  29.5 s; status, stop, status; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- stop: no record | status running | stop no answer | then expired, logged in
  15.0 s; status, stop, status, login, status; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- stop: no record | status running | stop 504 | then running
  0.0 s; status, stop, status; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- stop: no record | status running | stop 504 | then gone once, then slowly running
  19.5 s; status, stop, status, status; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- stop: no record | status running | stop 504 | then running, slowly
  14.5 s; status, stop, status; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- stop: no record | status running | stop 504 | then expired, logged in
  0.0 s; status, stop, status, login, status; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None

```text
ERROR unavailable, retryable: Stop task failed: DSM couldn't be reached for the stop request for `copy:FileStation_17918443788CE649B9` (ConnectError: refused). Nothing was stopped.
-> Call file_task with this handle to see whether the task is still running, or list the path to see what's left.
```

- stop: no record | status running | stop no connection
  0.0 s; status, stop; no record
- stop: copy | status running | stop no connection
  0.0 s; status, stop; no note
- stop: stop noted | status running | stop no connection
  0.0 s; status, stop; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- stop: no record | status running, no counts | stop no connection
  0.0 s; status, stop; no record
- stop: copy | status running, no counts | stop no connection
  0.0 s; status, stop; no note
- stop: no record | status running, nothing done yet | stop no connection
  0.0 s; status, stop; no record
- stop: copy | status running, nothing done yet | stop no connection
  0.0 s; status, stop; no note
- stop: no record | status moved | stop no connection
  0.0 s; status, stop; no record
- stop: copy | status moved | stop no connection
  0.0 s; status, stop; no note
- stop: no record | status gone | stop no connection
  1.0 s; status, status, status, stop; no record
- stop: copy | status gone | stop no connection
  1.0 s; status, status, status, stop; no note
- stop: stop noted | status gone | stop no connection
  1.0 s; status, status, status, stop; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- stop: no record | status gone once | stop no connection
  0.5 s; status, status, stop; no record
- stop: copy | status gone once | stop no connection
  0.5 s; status, status, stop; no note
- stop: no record | status gone, slowly | stop no connection
  14.5 s; status, stop; no record
- stop: copy | status gone, slowly | stop no connection
  14.5 s; status, stop; no note
- stop: no record | status gone in 9 s | stop no connection
  18.9 s; status, status, stop; no record
- stop: copy | status gone in 9 s | stop no connection
  18.9 s; status, status, stop; no note
- stop: no record | status gone once, then slowly running | stop no connection
  19.5 s; status, status, stop; no record
- stop: copy | status gone once, then slowly running | stop no connection
  19.5 s; status, status, stop; no note
- stop: no record | status running, slowly | stop no connection
  14.5 s; status, stop; no record
- stop: copy | status running, slowly | stop no connection
  14.5 s; status, stop; no note
- stop: no record | status finished, at the last moment | stop no connection
  15.0 s; status, stop; no record
- stop: copy | status finished, at the last moment | stop no connection
  15.0 s; status, stop; no note
- stop: no record | status no data | stop no connection
  0.0 s; status, stop; no record
- stop: copy | status no data | stop no connection
  0.0 s; status, stop; no note
- stop: no record | status no answer | stop no connection
  15.0 s; status, stop; no record
- stop: copy | status no answer | stop no connection
  15.0 s; status, stop; no note
- stop: no record | status no connection | stop no connection
  0.0 s; status, stop; no record
- stop: copy | status no connection | stop no connection
  0.0 s; status, stop; no note
- stop: no record | status dropped | stop no connection
  0.0 s; status, status, stop; no record
- stop: copy | status dropped | stop no connection
  0.0 s; status, status, stop; no note
- stop: no record | status 500 | stop no connection
  0.0 s; status, stop; no record
- stop: copy | status 500 | stop no connection
  0.0 s; status, stop; no note
- stop: no record | status 502 | stop no connection
  0.0 s; status, stop; no record
- stop: copy | status 502 | stop no connection
  0.0 s; status, stop; no note

```text
ERROR unavailable, not retryable: Stop task failed: DSM lost the connection during the stop request for `copy:FileStation_17918443788CE649B9` (ReadError). The stop may or may not have taken effect.
-> Call file_task with this handle to see whether the task is still running, or list the path to see what's left.
```

- stop: no record | status running | stop dropped
  0.0 s; status, stop; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: copy | status running | stop dropped
  0.0 s; status, stop; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: stop noted | status running | stop dropped
  0.0 s; status, stop; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: no record | status running, no counts | stop dropped
  0.0 s; status, stop; noted +0 s, counting items, counts None, unsettled, base None
- stop: copy | status running, no counts | stop dropped
  0.0 s; status, stop; noted +0 s, counting items, counts None, unsettled, base None
- stop: no record | status running, nothing done yet | stop dropped
  0.0 s; status, stop; noted +0 s, 0 of 8,192 items, 0%, counts (0, 0), unsettled, base None
- stop: copy | status running, nothing done yet | stop dropped
  0.0 s; status, stop; noted +0 s, 0 of 8,192 items, 0%, counts (0, 0), unsettled, base None
- stop: no record | status moved | stop dropped
  0.0 s; status, stop; noted +0 s, 1 of 8,192 items, 75%, counts (1, 6144), unsettled, base None
- stop: copy | status moved | stop dropped
  0.0 s; status, stop; noted +0 s, 1 of 8,192 items, 75%, counts (1, 6144), unsettled, base None
- stop: no record | status gone | stop dropped
  1.0 s; status, status, status, stop; no record
- stop: copy | status gone | stop dropped
  1.0 s; status, status, status, stop; noted +1 s, None, counts None, unsettled, base None
- stop: stop noted | status gone | stop dropped
  1.0 s; status, status, status, stop; noted +1 s, None, counts None, unsettled, base None
- stop: no record | status gone once | stop dropped
  0.5 s; status, status, stop; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: copy | status gone once | stop dropped
  0.5 s; status, status, stop; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: no record | status gone, slowly | stop dropped
  14.5 s; status, stop; no record
- stop: copy | status gone, slowly | stop dropped
  14.5 s; status, stop; noted +14 s, None, counts None, unsettled, base None
- stop: no record | status gone in 9 s | stop dropped
  18.9 s; status, status, stop; no record
- stop: copy | status gone in 9 s | stop dropped
  18.9 s; status, status, stop; noted +19 s, None, counts None, unsettled, base None
- stop: no record | status gone once, then slowly running | stop dropped
  19.5 s; status, status, stop; noted +20 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: copy | status gone once, then slowly running | stop dropped
  19.5 s; status, status, stop; noted +20 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: no record | status running, slowly | stop dropped
  14.5 s; status, stop; noted +14 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: copy | status running, slowly | stop dropped
  14.5 s; status, stop; noted +14 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: no record | status finished, at the last moment | stop dropped
  15.0 s; status, stop; no record
- stop: copy | status finished, at the last moment | stop dropped
  15.0 s; status, stop; noted +15 s, None, counts None, unsettled, base None
- stop: no record | status no data | stop dropped
  0.0 s; status, stop; no record
- stop: copy | status no data | stop dropped
  0.0 s; status, stop; noted +0 s, None, counts None, unsettled, base None
- stop: no record | status no answer | stop dropped
  15.0 s; status, stop; no record
- stop: copy | status no answer | stop dropped
  15.0 s; status, stop; noted +15 s, None, counts None, unsettled, base None
- stop: no record | status no connection | stop dropped
  0.0 s; status, stop; no record
- stop: copy | status no connection | stop dropped
  0.0 s; status, stop; noted +0 s, None, counts None, unsettled, base None
- stop: no record | status dropped | stop dropped
  0.0 s; status, status, stop; no record
- stop: copy | status dropped | stop dropped
  0.0 s; status, status, stop; noted +0 s, None, counts None, unsettled, base None
- stop: no record | status 500 | stop dropped
  0.0 s; status, stop; no record
- stop: copy | status 500 | stop dropped
  0.0 s; status, stop; no note
- stop: no record | status 502 | stop dropped
  0.0 s; status, stop; no record
- stop: copy | status 502 | stop dropped
  0.0 s; status, stop; no note

```text
ERROR unavailable, not retryable: Stop task failed for `copy:FileStation_17918443788CE649B9`: SYNO.FileStation.CopyMove/stop: DSM answered HTTP 500. The stop may or may not have taken effect.
-> DSM, or a proxy in front of it, had a server error. Check the task before sending another stop; if it keeps happening, run 'mcp-synology check --config <your config file>' (with no config file, set SYNOLOGY_HOST and SYNOLOGY_HTTPS, and SYNOLOGY_PORT if it isn't DSM's default, to what the server has, and leave out --config). Call file_task with this handle to see whether the task is still running, or list the path to see what's left.
```

- stop: no record | status running | stop 500
  0.0 s; status, stop; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: copy | status running | stop 500
  0.0 s; status, stop; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: stop noted | status running | stop 500
  0.0 s; status, stop; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: no record | status running, no counts | stop 500
  0.0 s; status, stop; noted +0 s, counting items, counts None, unsettled, base None
- stop: copy | status running, no counts | stop 500
  0.0 s; status, stop; noted +0 s, counting items, counts None, unsettled, base None
- stop: no record | status running, nothing done yet | stop 500
  0.0 s; status, stop; noted +0 s, 0 of 8,192 items, 0%, counts (0, 0), unsettled, base None
- stop: copy | status running, nothing done yet | stop 500
  0.0 s; status, stop; noted +0 s, 0 of 8,192 items, 0%, counts (0, 0), unsettled, base None
- stop: no record | status moved | stop 500
  0.0 s; status, stop; noted +0 s, 1 of 8,192 items, 75%, counts (1, 6144), unsettled, base None
- stop: copy | status moved | stop 500
  0.0 s; status, stop; noted +0 s, 1 of 8,192 items, 75%, counts (1, 6144), unsettled, base None
- stop: no record | status gone | stop 500
  1.0 s; status, status, status, stop; no record
- stop: copy | status gone | stop 500
  1.0 s; status, status, status, stop; noted +1 s, None, counts None, unsettled, base None
- stop: stop noted | status gone | stop 500
  1.0 s; status, status, status, stop; noted +1 s, None, counts None, unsettled, base None
- stop: no record | status gone once | stop 500
  0.5 s; status, status, stop; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: copy | status gone once | stop 500
  0.5 s; status, status, stop; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: no record | status gone, slowly | stop 500
  14.5 s; status, stop; no record
- stop: copy | status gone, slowly | stop 500
  14.5 s; status, stop; noted +14 s, None, counts None, unsettled, base None
- stop: no record | status gone in 9 s | stop 500
  18.9 s; status, status, stop; no record
- stop: copy | status gone in 9 s | stop 500
  18.9 s; status, status, stop; noted +19 s, None, counts None, unsettled, base None
- stop: no record | status gone once, then slowly running | stop 500
  19.5 s; status, status, stop; noted +20 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: copy | status gone once, then slowly running | stop 500
  19.5 s; status, status, stop; noted +20 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: no record | status running, slowly | stop 500
  14.5 s; status, stop; noted +14 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: copy | status running, slowly | stop 500
  14.5 s; status, stop; noted +14 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: no record | status finished, at the last moment | stop 500
  15.0 s; status, stop; no record
- stop: copy | status finished, at the last moment | stop 500
  15.0 s; status, stop; noted +15 s, None, counts None, unsettled, base None
- stop: no record | status no data | stop 500
  0.0 s; status, stop; no record
- stop: copy | status no data | stop 500
  0.0 s; status, stop; noted +0 s, None, counts None, unsettled, base None
- stop: no record | status no answer | stop 500
  15.0 s; status, stop; no record
- stop: copy | status no answer | stop 500
  15.0 s; status, stop; noted +15 s, None, counts None, unsettled, base None
- stop: no record | status no connection | stop 500
  0.0 s; status, stop; no record
- stop: copy | status no connection | stop 500
  0.0 s; status, stop; noted +0 s, None, counts None, unsettled, base None
- stop: no record | status dropped | stop 500
  0.0 s; status, status, stop; no record
- stop: copy | status dropped | stop 500
  0.0 s; status, status, stop; noted +0 s, None, counts None, unsettled, base None
- stop: no record | status 500 | stop 500
  0.0 s; status, stop; no record
- stop: copy | status 500 | stop 500
  0.0 s; status, stop; no note
- stop: no record | status 502 | stop 500
  0.0 s; status, stop; no record
- stop: copy | status 502 | stop 500
  0.0 s; status, stop; no note

```text
ERROR unavailable, not retryable: Stop task failed for `copy:FileStation_17918443788CE649B9`: SYNO.FileStation.CopyMove/stop: DSM answered HTTP 403. The stop may or may not have taken effect.
-> Run 'mcp-synology check --config <your config file>' (with no config file, set SYNOLOGY_HOST and SYNOLOGY_HTTPS, and SYNOLOGY_PORT if it isn't DSM's default, to what the server has, and leave out --config) to verify the host, port and https settings. Call file_task with this handle to see whether the task is still running, or list the path to see what's left.
```

- stop: no record | status running | stop 403
  0.0 s; status, stop; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: copy | status running | stop 403
  0.0 s; status, stop; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: stop noted | status running | stop 403
  0.0 s; status, stop; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: no record | status running, no counts | stop 403
  0.0 s; status, stop; noted +0 s, counting items, counts None, unsettled, base None
- stop: copy | status running, no counts | stop 403
  0.0 s; status, stop; noted +0 s, counting items, counts None, unsettled, base None
- stop: no record | status running, nothing done yet | stop 403
  0.0 s; status, stop; noted +0 s, 0 of 8,192 items, 0%, counts (0, 0), unsettled, base None
- stop: copy | status running, nothing done yet | stop 403
  0.0 s; status, stop; noted +0 s, 0 of 8,192 items, 0%, counts (0, 0), unsettled, base None
- stop: no record | status moved | stop 403
  0.0 s; status, stop; noted +0 s, 1 of 8,192 items, 75%, counts (1, 6144), unsettled, base None
- stop: copy | status moved | stop 403
  0.0 s; status, stop; noted +0 s, 1 of 8,192 items, 75%, counts (1, 6144), unsettled, base None
- stop: no record | status gone | stop 403
  1.0 s; status, status, status, stop; no record
- stop: copy | status gone | stop 403
  1.0 s; status, status, status, stop; noted +1 s, None, counts None, unsettled, base None
- stop: stop noted | status gone | stop 403
  1.0 s; status, status, status, stop; noted +1 s, None, counts None, unsettled, base None
- stop: no record | status gone once | stop 403
  0.5 s; status, status, stop; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: copy | status gone once | stop 403
  0.5 s; status, status, stop; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: no record | status gone, slowly | stop 403
  14.5 s; status, stop; no record
- stop: copy | status gone, slowly | stop 403
  14.5 s; status, stop; noted +14 s, None, counts None, unsettled, base None
- stop: no record | status gone in 9 s | stop 403
  18.9 s; status, status, stop; no record
- stop: copy | status gone in 9 s | stop 403
  18.9 s; status, status, stop; noted +19 s, None, counts None, unsettled, base None
- stop: no record | status gone once, then slowly running | stop 403
  19.5 s; status, status, stop; noted +20 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: copy | status gone once, then slowly running | stop 403
  19.5 s; status, status, stop; noted +20 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: no record | status running, slowly | stop 403
  14.5 s; status, stop; noted +14 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: copy | status running, slowly | stop 403
  14.5 s; status, stop; noted +14 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: no record | status finished, at the last moment | stop 403
  15.0 s; status, stop; no record
- stop: copy | status finished, at the last moment | stop 403
  15.0 s; status, stop; noted +15 s, None, counts None, unsettled, base None
- stop: no record | status no data | stop 403
  0.0 s; status, stop; no record
- stop: copy | status no data | stop 403
  0.0 s; status, stop; noted +0 s, None, counts None, unsettled, base None
- stop: no record | status no answer | stop 403
  15.0 s; status, stop; no record
- stop: copy | status no answer | stop 403
  15.0 s; status, stop; noted +15 s, None, counts None, unsettled, base None
- stop: no record | status no connection | stop 403
  0.0 s; status, stop; no record
- stop: copy | status no connection | stop 403
  0.0 s; status, stop; noted +0 s, None, counts None, unsettled, base None
- stop: no record | status dropped | stop 403
  0.0 s; status, status, stop; no record
- stop: copy | status dropped | stop 403
  0.0 s; status, status, stop; noted +0 s, None, counts None, unsettled, base None
- stop: no record | status 500 | stop 403
  0.0 s; status, stop; no record
- stop: copy | status 500 | stop 403
  0.0 s; status, stop; no note
- stop: no record | status 502 | stop 403
  0.0 s; status, stop; no record
- stop: copy | status 502 | stop 403
  0.0 s; status, stop; no note

```text
ERROR unavailable, not retryable: Stop task failed for `copy:FileStation_17918443788CE649B9`: SYNO.FileStation.CopyMove/stop: DSM rejected the request with HTTP 414 (Request-URI Too Large). Nothing was stopped.
-> Something in front of the NAS (a reverse proxy) refused this short request: check its URL length limit. Call file_task with this handle to see whether the task is still running, or list the path to see what's left.
```

- stop: no record | status running | stop 414
  0.0 s; status, stop; no record
- stop: copy | status running | stop 414
  0.0 s; status, stop; no note
- stop: stop noted | status running | stop 414
  0.0 s; status, stop; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- stop: no record | status running, no counts | stop 414
  0.0 s; status, stop; no record
- stop: copy | status running, no counts | stop 414
  0.0 s; status, stop; no note
- stop: no record | status running, nothing done yet | stop 414
  0.0 s; status, stop; no record
- stop: copy | status running, nothing done yet | stop 414
  0.0 s; status, stop; no note
- stop: no record | status moved | stop 414
  0.0 s; status, stop; no record
- stop: copy | status moved | stop 414
  0.0 s; status, stop; no note
- stop: no record | status gone | stop 414
  1.0 s; status, status, status, stop; no record
- stop: copy | status gone | stop 414
  1.0 s; status, status, status, stop; no note
- stop: stop noted | status gone | stop 414
  1.0 s; status, status, status, stop; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- stop: no record | status gone once | stop 414
  0.5 s; status, status, stop; no record
- stop: copy | status gone once | stop 414
  0.5 s; status, status, stop; no note
- stop: no record | status gone, slowly | stop 414
  14.5 s; status, stop; no record
- stop: copy | status gone, slowly | stop 414
  14.5 s; status, stop; no note
- stop: no record | status gone in 9 s | stop 414
  18.9 s; status, status, stop; no record
- stop: copy | status gone in 9 s | stop 414
  18.9 s; status, status, stop; no note
- stop: no record | status gone once, then slowly running | stop 414
  19.5 s; status, status, stop; no record
- stop: copy | status gone once, then slowly running | stop 414
  19.5 s; status, status, stop; no note
- stop: no record | status running, slowly | stop 414
  14.5 s; status, stop; no record
- stop: copy | status running, slowly | stop 414
  14.5 s; status, stop; no note
- stop: no record | status finished, at the last moment | stop 414
  15.0 s; status, stop; no record
- stop: copy | status finished, at the last moment | stop 414
  15.0 s; status, stop; no note
- stop: no record | status no data | stop 414
  0.0 s; status, stop; no record
- stop: copy | status no data | stop 414
  0.0 s; status, stop; no note
- stop: no record | status no answer | stop 414
  15.0 s; status, stop; no record
- stop: copy | status no answer | stop 414
  15.0 s; status, stop; no note
- stop: no record | status no connection | stop 414
  0.0 s; status, stop; no record
- stop: copy | status no connection | stop 414
  0.0 s; status, stop; no note
- stop: no record | status dropped | stop 414
  0.0 s; status, status, stop; no record
- stop: copy | status dropped | stop 414
  0.0 s; status, status, stop; no note
- stop: no record | status 500 | stop 414
  0.0 s; status, stop; no record
- stop: copy | status 500 | stop 414
  0.0 s; status, stop; no note
- stop: no record | status 502 | stop 414
  0.0 s; status, stop; no record
- stop: copy | status 502 | stop 414
  0.0 s; status, stop; no note

```text
ERROR unavailable, not retryable: Stop task failed for `copy:FileStation_17918443788CE649B9`: SYNO.FileStation.CopyMove/stop: the answer wasn't a DSM reply (Content-Type text/html). The stop may or may not have taken effect.
-> A reverse proxy or captive portal in front of the NAS may be answering instead of DSM (a login page, say). Check the task before sending another stop; if it keeps happening, check what's in front of the NAS, and run 'mcp-synology check --config <your config file>' (with no config file, set SYNOLOGY_HOST and SYNOLOGY_HTTPS, and SYNOLOGY_PORT if it isn't DSM's default, to what the server has, and leave out --config). Call file_task with this handle to see whether the task is still running, or list the path to see what's left.
```

- stop: no record | status running | stop a page
  0.0 s; status, stop; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: copy | status running | stop a page
  0.0 s; status, stop; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: stop noted | status running | stop a page
  0.0 s; status, stop; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: no record | status running, no counts | stop a page
  0.0 s; status, stop; noted +0 s, counting items, counts None, unsettled, base None
- stop: copy | status running, no counts | stop a page
  0.0 s; status, stop; noted +0 s, counting items, counts None, unsettled, base None
- stop: no record | status running, nothing done yet | stop a page
  0.0 s; status, stop; noted +0 s, 0 of 8,192 items, 0%, counts (0, 0), unsettled, base None
- stop: copy | status running, nothing done yet | stop a page
  0.0 s; status, stop; noted +0 s, 0 of 8,192 items, 0%, counts (0, 0), unsettled, base None
- stop: no record | status moved | stop a page
  0.0 s; status, stop; noted +0 s, 1 of 8,192 items, 75%, counts (1, 6144), unsettled, base None
- stop: copy | status moved | stop a page
  0.0 s; status, stop; noted +0 s, 1 of 8,192 items, 75%, counts (1, 6144), unsettled, base None
- stop: no record | status gone | stop a page
  1.0 s; status, status, status, stop; no record
- stop: copy | status gone | stop a page
  1.0 s; status, status, status, stop; noted +1 s, None, counts None, unsettled, base None
- stop: stop noted | status gone | stop a page
  1.0 s; status, status, status, stop; noted +1 s, None, counts None, unsettled, base None
- stop: no record | status gone once | stop a page
  0.5 s; status, status, stop; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: copy | status gone once | stop a page
  0.5 s; status, status, stop; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: no record | status gone, slowly | stop a page
  14.5 s; status, stop; no record
- stop: copy | status gone, slowly | stop a page
  14.5 s; status, stop; noted +14 s, None, counts None, unsettled, base None
- stop: no record | status gone in 9 s | stop a page
  18.9 s; status, status, stop; no record
- stop: copy | status gone in 9 s | stop a page
  18.9 s; status, status, stop; noted +19 s, None, counts None, unsettled, base None
- stop: no record | status gone once, then slowly running | stop a page
  19.5 s; status, status, stop; noted +20 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: copy | status gone once, then slowly running | stop a page
  19.5 s; status, status, stop; noted +20 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: no record | status running, slowly | stop a page
  14.5 s; status, stop; noted +14 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: copy | status running, slowly | stop a page
  14.5 s; status, stop; noted +14 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: no record | status finished, at the last moment | stop a page
  15.0 s; status, stop; no record
- stop: copy | status finished, at the last moment | stop a page
  15.0 s; status, stop; noted +15 s, None, counts None, unsettled, base None
- stop: no record | status no data | stop a page
  0.0 s; status, stop; no record
- stop: copy | status no data | stop a page
  0.0 s; status, stop; noted +0 s, None, counts None, unsettled, base None
- stop: no record | status no answer | stop a page
  15.0 s; status, stop; no record
- stop: copy | status no answer | stop a page
  15.0 s; status, stop; noted +15 s, None, counts None, unsettled, base None
- stop: no record | status no connection | stop a page
  0.0 s; status, stop; no record
- stop: copy | status no connection | stop a page
  0.0 s; status, stop; noted +0 s, None, counts None, unsettled, base None
- stop: no record | status dropped | stop a page
  0.0 s; status, status, stop; no record
- stop: copy | status dropped | stop a page
  0.0 s; status, status, stop; noted +0 s, None, counts None, unsettled, base None
- stop: no record | status 500 | stop a page
  0.0 s; status, stop; no record
- stop: copy | status 500 | stop a page
  0.0 s; status, stop; no note
- stop: no record | status 502 | stop a page
  0.0 s; status, stop; no record
- stop: copy | status 502 | stop a page
  0.0 s; status, stop; no note

```text
ERROR unavailable, retryable: Stop task failed: the session had expired when the stop request for `copy:FileStation_17918443788CE649B9` was sent, and logging in again failed (HTTP 502). Nothing was stopped.
-> Try the stop again shortly: DSM may be busy. Call file_task with this handle to see whether the task is still running.
```

- stop: no record | status running | stop expired, login 502
  0.0 s; status, stop, login; no record
- stop: copy | status running | stop expired, login 502
  0.0 s; status, stop, login; no note
- stop: stop noted | status running | stop expired, login 502
  0.0 s; status, stop, login; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- stop: no record | status running, no counts | stop expired, login 502
  0.0 s; status, stop, login; no record
- stop: copy | status running, no counts | stop expired, login 502
  0.0 s; status, stop, login; no note
- stop: no record | status running, nothing done yet | stop expired, login 502
  0.0 s; status, stop, login; no record
- stop: copy | status running, nothing done yet | stop expired, login 502
  0.0 s; status, stop, login; no note
- stop: no record | status moved | stop expired, login 502
  0.0 s; status, stop, login; no record
- stop: copy | status moved | stop expired, login 502
  0.0 s; status, stop, login; no note
- stop: no record | status gone | stop expired, login 502
  1.0 s; status, status, status, stop, login; no record
- stop: copy | status gone | stop expired, login 502
  1.0 s; status, status, status, stop, login; no note
- stop: stop noted | status gone | stop expired, login 502
  1.0 s; status, status, status, stop, login; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- stop: no record | status gone once | stop expired, login 502
  0.5 s; status, status, stop, login; no record
- stop: copy | status gone once | stop expired, login 502
  0.5 s; status, status, stop, login; no note
- stop: no record | status gone, slowly | stop expired, login 502
  14.5 s; status, stop, login; no record
- stop: copy | status gone, slowly | stop expired, login 502
  14.5 s; status, stop, login; no note
- stop: no record | status gone in 9 s | stop expired, login 502
  18.9 s; status, status, stop, login; no record
- stop: copy | status gone in 9 s | stop expired, login 502
  18.9 s; status, status, stop, login; no note
- stop: no record | status gone once, then slowly running | stop expired, login 502
  19.5 s; status, status, stop, login; no record
- stop: copy | status gone once, then slowly running | stop expired, login 502
  19.5 s; status, status, stop, login; no note
- stop: no record | status running, slowly | stop expired, login 502
  14.5 s; status, stop, login; no record
- stop: copy | status running, slowly | stop expired, login 502
  14.5 s; status, stop, login; no note
- stop: no record | status finished, at the last moment | stop expired, login 502
  15.0 s; status, stop, login; no record
- stop: copy | status finished, at the last moment | stop expired, login 502
  15.0 s; status, stop, login; no note
- stop: no record | status no data | stop expired, login 502
  0.0 s; status, stop, login; no record
- stop: copy | status no data | stop expired, login 502
  0.0 s; status, stop, login; no note
- stop: no record | status no answer | stop expired, login 502
  15.0 s; status, stop, login; no record
- stop: copy | status no answer | stop expired, login 502
  15.0 s; status, stop, login; no note
- stop: no record | status no connection | stop expired, login 502
  0.0 s; status, stop, login; no record
- stop: copy | status no connection | stop expired, login 502
  0.0 s; status, stop, login; no note
- stop: no record | status dropped | stop expired, login 502
  0.0 s; status, status, stop, login; no record
- stop: copy | status dropped | stop expired, login 502
  0.0 s; status, status, stop, login; no note
- stop: no record | status 500 | stop expired, login 502
  0.0 s; status, stop, login; no record
- stop: copy | status 500 | stop expired, login 502
  0.0 s; status, stop, login; no note
- stop: no record | status 502 | stop expired, login 502
  0.0 s; status, stop, login; no record
- stop: copy | status 502 | stop expired, login 502
  0.0 s; status, stop, login; no note

```text
ERROR timeout, retryable: Stop task failed: the session had expired when the stop request for `copy:FileStation_17918443788CE649B9` was sent, and logging in again failed (it took over 15.5 s). Nothing was stopped.
-> Try the stop again shortly: DSM may be busy. Call file_task with this handle to see whether the task is still running.
```

- stop: no record | status running | stop expired, login silent
  15.5 s; status, stop, login; no record
- stop: copy | status running | stop expired, login silent
  15.5 s; status, stop, login; no note
- stop: stop noted | status running | stop expired, login silent
  15.5 s; status, stop, login; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- stop: no record | status running, no counts | stop expired, login silent
  15.5 s; status, stop, login; no record
- stop: copy | status running, no counts | stop expired, login silent
  15.5 s; status, stop, login; no note
- stop: no record | status running, nothing done yet | stop expired, login silent
  15.5 s; status, stop, login; no record
- stop: copy | status running, nothing done yet | stop expired, login silent
  15.5 s; status, stop, login; no note
- stop: no record | status moved | stop expired, login silent
  15.5 s; status, stop, login; no record
- stop: copy | status moved | stop expired, login silent
  15.5 s; status, stop, login; no note
- stop: no record | status gone | stop expired, login silent
  16.5 s; status, status, status, stop, login; no record
- stop: copy | status gone | stop expired, login silent
  16.5 s; status, status, status, stop, login; no note
- stop: stop noted | status gone | stop expired, login silent
  16.5 s; status, status, status, stop, login; noted -60 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- stop: no record | status gone once | stop expired, login silent
  16.0 s; status, status, stop, login; no record
- stop: copy | status gone once | stop expired, login silent
  16.0 s; status, status, stop, login; no note
- stop: no record | status gone, slowly | stop expired, login silent
  30.0 s; status, stop, login; no record
- stop: copy | status gone, slowly | stop expired, login silent
  30.0 s; status, stop, login; no note
- stop: no record | status gone in 9 s | stop expired, login silent
  34.4 s; status, status, stop, login; no record
- stop: copy | status gone in 9 s | stop expired, login silent
  34.4 s; status, status, stop, login; no note
- stop: no record | status gone once, then slowly running | stop expired, login silent
  35.0 s; status, status, stop, login; no record
- stop: copy | status gone once, then slowly running | stop expired, login silent
  35.0 s; status, status, stop, login; no note
- stop: no record | status running, slowly | stop expired, login silent
  30.0 s; status, stop, login; no record
- stop: copy | status running, slowly | stop expired, login silent
  30.0 s; status, stop, login; no note
- stop: no record | status finished, at the last moment | stop expired, login silent
  30.5 s; status, stop, login; no record
- stop: copy | status finished, at the last moment | stop expired, login silent
  30.5 s; status, stop, login; no note
- stop: no record | status no data | stop expired, login silent
  15.5 s; status, stop, login; no record
- stop: copy | status no data | stop expired, login silent
  15.5 s; status, stop, login; no note
- stop: no record | status no answer | stop expired, login silent
  30.5 s; status, stop, login; no record
- stop: copy | status no answer | stop expired, login silent
  30.5 s; status, stop, login; no note
- stop: no record | status no connection | stop expired, login silent
  15.5 s; status, stop, login; no record
- stop: copy | status no connection | stop expired, login silent
  15.5 s; status, stop, login; no note
- stop: no record | status dropped | stop expired, login silent
  15.5 s; status, status, stop, login; no record
- stop: copy | status dropped | stop expired, login silent
  15.5 s; status, status, stop, login; no note
- stop: no record | status 500 | stop expired, login silent
  15.5 s; status, stop, login; no record
- stop: copy | status 500 | stop expired, login silent
  15.5 s; status, stop, login; no note
- stop: no record | status 502 | stop expired, login silent
  15.5 s; status, stop, login; no record
- stop: copy | status 502 | stop expired, login silent
  15.5 s; status, stop, login; no note

```text
Stopped copy of /s/a; it may be partly done. List the path to see what's left.
```

- stop: copy | status running | stop ok
  0.0 s; status, stop; no note
- stop: copy | status running | stop ok, slowly
  14.0 s; status, stop; no note
- stop: copy | status running | stop expired, logged in
  0.0 s; status, stop, login, stop; no note
- stop: stop noted | status running | stop ok
  0.0 s; status, stop; no note
- stop: stop noted | status running | stop ok, slowly
  14.0 s; status, stop; no note
- stop: stop noted | status running | stop expired, logged in
  0.0 s; status, stop, login, stop; no note
- stop: copy | status running, no counts | stop ok
  0.0 s; status, stop; no note
- stop: copy | status running, no counts | stop ok, slowly
  14.0 s; status, stop; no note
- stop: copy | status running, no counts | stop expired, logged in
  0.0 s; status, stop, login, stop; no note
- stop: copy | status running, nothing done yet | stop ok
  0.0 s; status, stop; no note
- stop: copy | status running, nothing done yet | stop ok, slowly
  14.0 s; status, stop; no note
- stop: copy | status running, nothing done yet | stop expired, logged in
  0.0 s; status, stop, login, stop; no note
- stop: copy | status moved | stop ok
  0.0 s; status, stop; no note
- stop: copy | status moved | stop ok, slowly
  14.0 s; status, stop; no note
- stop: copy | status moved | stop expired, logged in
  0.0 s; status, stop, login, stop; no note
- stop: copy | status gone once | stop ok
  0.5 s; status, status, stop; no note
- stop: copy | status gone once | stop ok, slowly
  14.5 s; status, status, stop; no note
- stop: copy | status gone once | stop expired, logged in
  0.5 s; status, status, stop, login, stop; no note
- stop: copy | status gone once, then slowly running | stop ok
  19.5 s; status, status, stop; no note
- stop: copy | status gone once, then slowly running | stop ok, slowly
  33.5 s; status, status, stop; no note
- stop: copy | status gone once, then slowly running | stop expired, logged in
  19.5 s; status, status, stop, login, stop; no note
- stop: copy | status running, slowly | stop ok
  14.5 s; status, stop; no note
- stop: copy | status running, slowly | stop ok, slowly
  28.5 s; status, stop; no note
- stop: copy | status running, slowly | stop expired, logged in
  14.5 s; status, stop, login, stop; no note
- stop: copy | status expired, logged in | stop ok
  0.0 s; status, login, status, stop; no note
- stop: copy | status expired, logged in | stop ok, slowly
  0.0 s; status, login, status, stop; no note
- stop: copy | status expired, logged in | stop 401
  0.0 s; status, login, status, stop; no note
- stop: copy | status expired, logged in | stop 599
  0.0 s; status, login, status, stop; no note
- stop: copy | status expired, logged in | stop 504
  0.0 s; status, login, status, stop; no note
- stop: copy | status expired, logged in | stop no answer
  0.0 s; status, login, status, stop; no note
- stop: copy | status expired, logged in | stop no connection
  0.0 s; status, login, status, stop; no note
- stop: copy | status expired, logged in | stop dropped
  0.0 s; status, login, status, stop; no note
- stop: copy | status expired, logged in | stop 500
  0.0 s; status, login, status, stop; no note
- stop: copy | status expired, logged in | stop 502
  0.0 s; status, login, status, stop; no note
- stop: copy | status expired, logged in | stop 403
  0.0 s; status, login, status, stop; no note
- stop: copy | status expired, logged in | stop 414
  0.0 s; status, login, status, stop; no note
- stop: copy | status expired, logged in | stop a page
  0.0 s; status, login, status, stop; no note
- stop: copy | status expired, logged in | stop 105
  0.0 s; status, login, status, stop; no note
- stop: copy | status expired, logged in | stop expired, login 502
  0.0 s; status, login, status, stop; no note
- stop: copy | status expired, logged in | stop expired, login refused
  0.0 s; status, login, status, stop; no note
- stop: copy | status expired, logged in | stop expired, login silent
  0.0 s; status, login, status, stop; no note
- stop: copy | status expired, logged in | stop expired, logged in
  0.0 s; status, login, status, stop; no note
- stop: ended | status running | stop ok
  0.0 s; status, stop; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- stop: stop noted, unsettled | status running | stop ok
  0.0 s; status, stop; no note
- stop: stop noted, no progress | status running | stop ok
  0.0 s; status, stop; no note
- stop: stop noted, nothing done then | status running | stop ok
  0.0 s; status, stop; no note
- stop: stop noted, baseline later | status running | stop ok
  0.0 s; status, stop; no note
- stop: an ID without a time | status running | stop ok
  0.0 s; status, stop; no note
- stop: stop noted, 6 min ago | status running | stop ok
  0.0 s; status, stop; no note

```text
A stop was sent for the copy of /s/a, but DSM hasn't confirmed it yet: the task still shows as running (1 of 8,192 items, 50%). DSM can be slow to confirm a stop that already took effect. Don't send another stop before 2026-10-12 22:47:58 UTC: if it still shows as running after that, the stop can be sent again. Check when the user asks, or before doing anything that depends on the result.
```

- stop: copy | status running | stop 504
  0.0 s; status, stop, status; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- stop: copy | status running | stop no answer
  15.0 s; status, stop, status; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- stop: copy | status running | stop 502
  0.0 s; status, stop, status; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- stop: stop noted | status running | stop 504
  0.0 s; status, stop, status; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- stop: stop noted | status running | stop no answer
  15.0 s; status, stop, status; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- stop: stop noted | status running | stop 502
  0.0 s; status, stop, status; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- stop: copy | status gone once | stop 504
  1.0 s; status, status, stop, status, status; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- stop: copy | status gone once | stop no answer
  16.0 s; status, status, stop, status, status; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- stop: copy | status gone once | stop 502
  1.0 s; status, status, stop, status, status; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- stop: copy | status running | stop no answer | then running
  15.0 s; status, stop, status; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- stop: copy | status running | stop no answer | then gone once, then slowly running
  34.5 s; status, stop, status, status; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- stop: copy | status running | stop no answer | then running, slowly
  29.5 s; status, stop, status; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- stop: copy | status running | stop no answer | then expired, logged in
  15.0 s; status, stop, status, login, status; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- stop: copy | status running | stop 504 | then running
  0.0 s; status, stop, status; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- stop: copy | status running | stop 504 | then gone once, then slowly running
  19.5 s; status, stop, status, status; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- stop: copy | status running | stop 504 | then running, slowly
  14.5 s; status, stop, status; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- stop: copy | status running | stop 504 | then expired, logged in
  0.0 s; status, stop, status, login, status; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- stop: ended | status running | stop no answer | then running
  15.0 s; status, stop, status; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- stop: stop noted | status running | stop no answer | then running
  15.0 s; status, stop, status; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- stop: stop noted, unsettled | status running | stop no answer | then running
  15.0 s; status, stop, status; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- stop: stop noted, no progress | status running | stop no answer | then running
  15.0 s; status, stop, status; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- stop: stop noted, nothing done then | status running | stop no answer | then running
  15.0 s; status, stop, status; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- stop: stop noted, baseline later | status running | stop no answer | then running
  15.0 s; status, stop, status; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- stop: an ID without a time | status running | stop no answer | then running
  15.0 s; status, stop, status; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- stop: stop noted, 6 min ago | status running | stop no answer | then running
  15.0 s; status, stop, status; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None

```text
DSM didn't accept the stop (error 401), and the task is still running (counting items). Try the stop again; if DSM keeps refusing it, stop it in DSM's File Station.
```

- stop: no record | status running, no counts | stop 401
  0.0 s; status, stop, status; no record
- stop: copy | status running, no counts | stop 401
  0.0 s; status, stop, status; no note

```text
DSM didn't accept the stop (error 599), and the task is still running (counting items). Try the stop again; if DSM keeps refusing it, stop it in DSM's File Station.
```

- stop: no record | status running, no counts | stop 599
  0.0 s; status, stop, status; no record
- stop: copy | status running, no counts | stop 599
  0.0 s; status, stop, status; no note

```text
A stop was sent for the copy of `copy:FileStation_17918443788CE649B9`, but DSM hasn't confirmed it yet: the task still shows as running (counting items). DSM can be slow to confirm a stop that already took effect. Don't send another stop before 2026-10-12 22:47:58 UTC: if it still shows as running after that, the stop can be sent again. Check when the user asks, or before doing anything that depends on the result.
```

- stop: no record | status running, no counts | stop 504
  0.0 s; status, stop, status; noted +0 s, counting items, counts None, settled, base None
- stop: no record | status running, no counts | stop no answer
  15.0 s; status, stop, status; noted +0 s, counting items, counts None, settled, base None
- stop: no record | status running, no counts | stop 502
  0.0 s; status, stop, status; noted +0 s, counting items, counts None, settled, base None

```text
A stop was sent for the copy of /s/a, but DSM hasn't confirmed it yet: the task still shows as running (counting items). DSM can be slow to confirm a stop that already took effect. Don't send another stop before 2026-10-12 22:47:58 UTC: if it still shows as running after that, the stop can be sent again. Check when the user asks, or before doing anything that depends on the result.
```

- stop: copy | status running, no counts | stop 504
  0.0 s; status, stop, status; noted +0 s, counting items, counts None, settled, base None
- stop: copy | status running, no counts | stop no answer
  15.0 s; status, stop, status; noted +0 s, counting items, counts None, settled, base None
- stop: copy | status running, no counts | stop 502
  0.0 s; status, stop, status; noted +0 s, counting items, counts None, settled, base None

```text
DSM didn't accept the stop (error 401), and the task is still running (0 of 8,192 items, 0%). Try the stop again; if DSM keeps refusing it, stop it in DSM's File Station.
```

- stop: no record | status running, nothing done yet | stop 401
  0.0 s; status, stop, status; no record
- stop: copy | status running, nothing done yet | stop 401
  0.0 s; status, stop, status; no note

```text
DSM didn't accept the stop (error 599), and the task is still running (0 of 8,192 items, 0%). Try the stop again; if DSM keeps refusing it, stop it in DSM's File Station.
```

- stop: no record | status running, nothing done yet | stop 599
  0.0 s; status, stop, status; no record
- stop: copy | status running, nothing done yet | stop 599
  0.0 s; status, stop, status; no note
- stop: no record | status running | stop 599 | then running, nothing done yet
  0.0 s; status, stop, status; no record
- stop: copy | status running | stop 599 | then running, nothing done yet
  0.0 s; status, stop, status; no note
- stop: no record | status gone | stop 599 | then running, nothing done yet
  1.0 s; status, status, status, stop, status; no record
- stop: copy | status gone | stop 599 | then running, nothing done yet
  1.0 s; status, status, status, stop, status; no note
- stop: no record | status no answer | stop 599 | then running, nothing done yet
  15.0 s; status, stop, status; no record
- stop: copy | status no answer | stop 599 | then running, nothing done yet
  15.0 s; status, stop, status; no note
- stop: no record | status 502 | stop 599 | then running, nothing done yet
  0.0 s; status, stop, status; no record
- stop: copy | status 502 | stop 599 | then running, nothing done yet
  0.0 s; status, stop, status; no note

```text
A stop was sent for the copy of `copy:FileStation_17918443788CE649B9`, but DSM hasn't confirmed it yet: the task still shows as running (0 of 8,192 items, 0%). DSM can be slow to confirm a stop that already took effect. Don't send another stop before 2026-10-12 22:47:58 UTC: if it still shows as running after that, the stop can be sent again. Check when the user asks, or before doing anything that depends on the result.
```

- stop: no record | status running, nothing done yet | stop 504
  0.0 s; status, stop, status; noted +0 s, 0 of 8,192 items, 0%, counts (0, 0), settled, base None
- stop: no record | status running, nothing done yet | stop no answer
  15.0 s; status, stop, status; noted +0 s, 0 of 8,192 items, 0%, counts (0, 0), settled, base None
- stop: no record | status running, nothing done yet | stop 502
  0.0 s; status, stop, status; noted +0 s, 0 of 8,192 items, 0%, counts (0, 0), settled, base None
- stop: no record | status running | stop no answer | then running, nothing done yet
  15.0 s; status, stop, status; noted +0 s, 0 of 8,192 items, 0%, counts (0, 0), settled, base None
- stop: no record | status running | stop 504 | then running, nothing done yet
  0.0 s; status, stop, status; noted +0 s, 0 of 8,192 items, 0%, counts (0, 0), settled, base None

```text
A stop was sent for the copy of /s/a, but DSM hasn't confirmed it yet: the task still shows as running (0 of 8,192 items, 0%). DSM can be slow to confirm a stop that already took effect. Don't send another stop before 2026-10-12 22:47:58 UTC: if it still shows as running after that, the stop can be sent again. Check when the user asks, or before doing anything that depends on the result.
```

- stop: copy | status running, nothing done yet | stop 504
  0.0 s; status, stop, status; noted +0 s, 0 of 8,192 items, 0%, counts (0, 0), settled, base None
- stop: copy | status running, nothing done yet | stop no answer
  15.0 s; status, stop, status; noted +0 s, 0 of 8,192 items, 0%, counts (0, 0), settled, base None
- stop: copy | status running, nothing done yet | stop 502
  0.0 s; status, stop, status; noted +0 s, 0 of 8,192 items, 0%, counts (0, 0), settled, base None
- stop: copy | status running | stop no answer | then running, nothing done yet
  15.0 s; status, stop, status; noted +0 s, 0 of 8,192 items, 0%, counts (0, 0), settled, base None
- stop: copy | status running | stop 504 | then running, nothing done yet
  0.0 s; status, stop, status; noted +0 s, 0 of 8,192 items, 0%, counts (0, 0), settled, base None

```text
DSM didn't accept the stop (error 401), and the task is still running (1 of 8,192 items, 75%). Try the stop again; if DSM keeps refusing it, stop it in DSM's File Station.
```

- stop: no record | status moved | stop 401
  0.0 s; status, stop, status; no record
- stop: copy | status moved | stop 401
  0.0 s; status, stop, status; no note

```text
DSM didn't accept the stop (error 599), and the task is still running (1 of 8,192 items, 75%). Try the stop again; if DSM keeps refusing it, stop it in DSM's File Station.
```

- stop: no record | status moved | stop 599
  0.0 s; status, stop, status; no record
- stop: copy | status moved | stop 599
  0.0 s; status, stop, status; no note
- stop: no record | status running | stop 599 | then moved
  0.0 s; status, stop, status; no record
- stop: copy | status running | stop 599 | then moved
  0.0 s; status, stop, status; no note
- stop: no record | status gone | stop 599 | then moved
  1.0 s; status, status, status, stop, status; no record
- stop: copy | status gone | stop 599 | then moved
  1.0 s; status, status, status, stop, status; no note
- stop: no record | status no answer | stop 599 | then moved
  15.0 s; status, stop, status; no record
- stop: copy | status no answer | stop 599 | then moved
  15.0 s; status, stop, status; no note
- stop: no record | status 502 | stop 599 | then moved
  0.0 s; status, stop, status; no record
- stop: copy | status 502 | stop 599 | then moved
  0.0 s; status, stop, status; no note

```text
A stop was sent for the copy of `copy:FileStation_17918443788CE649B9`, but DSM hasn't confirmed it yet: the task still shows as running (1 of 8,192 items, 75%). DSM can be slow to confirm a stop that already took effect. Don't send another stop before 2026-10-12 22:47:58 UTC: if it still shows as running after that, the stop can be sent again. Check when the user asks, or before doing anything that depends on the result.
```

- stop: no record | status moved | stop 504
  0.0 s; status, stop, status; noted +0 s, 1 of 8,192 items, 75%, counts (1, 6144), settled, base None
- stop: no record | status moved | stop no answer
  15.0 s; status, stop, status; noted +0 s, 1 of 8,192 items, 75%, counts (1, 6144), settled, base None
- stop: no record | status moved | stop 502
  0.0 s; status, stop, status; noted +0 s, 1 of 8,192 items, 75%, counts (1, 6144), settled, base None
- stop: no record | status running | stop no answer | then moved
  15.0 s; status, stop, status; noted +0 s, 1 of 8,192 items, 75%, counts (1, 6144), settled, base None
- stop: no record | status running | stop 504 | then moved
  0.0 s; status, stop, status; noted +0 s, 1 of 8,192 items, 75%, counts (1, 6144), settled, base None

```text
A stop was sent for the copy of /s/a, but DSM hasn't confirmed it yet: the task still shows as running (1 of 8,192 items, 75%). DSM can be slow to confirm a stop that already took effect. Don't send another stop before 2026-10-12 22:47:58 UTC: if it still shows as running after that, the stop can be sent again. Check when the user asks, or before doing anything that depends on the result.
```

- stop: copy | status moved | stop 504
  0.0 s; status, stop, status; noted +0 s, 1 of 8,192 items, 75%, counts (1, 6144), settled, base None
- stop: copy | status moved | stop no answer
  15.0 s; status, stop, status; noted +0 s, 1 of 8,192 items, 75%, counts (1, 6144), settled, base None
- stop: copy | status moved | stop 502
  0.0 s; status, stop, status; noted +0 s, 1 of 8,192 items, 75%, counts (1, 6144), settled, base None
- stop: copy | status running | stop no answer | then moved
  15.0 s; status, stop, status; noted +0 s, 1 of 8,192 items, 75%, counts (1, 6144), settled, base None
- stop: copy | status running | stop 504 | then moved
  0.0 s; status, stop, status; noted +0 s, 1 of 8,192 items, 75%, counts (1, 6144), settled, base None

```text
DSM has no task with this handle: it may have finished, failed, been stopped or still be running, or have been started by a different DSM user. A stop was sent, but DSM can't confirm it. Call file_task with no handle to see what's running. List the path to see what's left.
```

- stop: no record | status gone | stop ok
  1.0 s; status, status, status, stop; no record
- stop: no record | status gone | stop ok, slowly
  15.0 s; status, status, status, stop; no record
- stop: no record | status gone | stop 401
  2.0 s; status, status, status, stop, status, status, status; no record
- stop: no record | status gone | stop 599
  2.0 s; status, status, status, stop, status, status, status; no record
- stop: no record | status gone | stop 504
  2.0 s; status, status, status, stop, status, status, status; no record
- stop: no record | status gone | stop no answer
  17.0 s; status, status, status, stop, status, status, status; no record
- stop: no record | status gone | stop 502
  2.0 s; status, status, status, stop, status, status, status; no record
- stop: no record | status gone | stop expired, logged in
  1.0 s; status, status, status, stop, login, stop; no record
- stop: no record | status gone, slowly | stop ok
  14.5 s; status, stop; no record
- stop: no record | status gone, slowly | stop ok, slowly
  28.5 s; status, stop; no record
- stop: no record | status gone, slowly | stop 401
  29.0 s; status, stop, status; no record
- stop: no record | status gone, slowly | stop 599
  29.0 s; status, stop, status; no record
- stop: no record | status gone, slowly | stop 504
  29.0 s; status, stop, status; no record
- stop: no record | status gone, slowly | stop no answer
  44.0 s; status, stop, status; no record
- stop: no record | status gone, slowly | stop 502
  29.0 s; status, stop, status; no record
- stop: no record | status gone, slowly | stop expired, logged in
  14.5 s; status, stop, login, stop; no record
- stop: no record | status gone in 9 s | stop ok
  18.9 s; status, status, stop; no record
- stop: no record | status gone in 9 s | stop ok, slowly
  32.9 s; status, status, stop; no record
- stop: no record | status gone in 9 s | stop 401
  37.8 s; status, status, stop, status, status; no record
- stop: no record | status gone in 9 s | stop 599
  37.8 s; status, status, stop, status, status; no record
- stop: no record | status gone in 9 s | stop 504
  37.8 s; status, status, stop, status, status; no record
- stop: no record | status gone in 9 s | stop 502
  37.8 s; status, status, stop, status, status; no record
- stop: no record | status gone in 9 s | stop expired, logged in
  18.9 s; status, status, stop, login, stop; no record
- stop: no record | status running | stop 599 | then gone
  1.0 s; status, stop, status, status, status; no record
- stop: no record | status running | stop 599 | then gone, slowly
  14.5 s; status, stop, status; no record
- stop: no record | status running | stop 599 | then gone in 9 s
  18.9 s; status, stop, status, status; no record
- stop: no record | status gone | stop no answer | then gone
  17.0 s; status, status, status, stop, status, status, status; no record
- stop: no record | status gone | stop no answer | then gone, slowly
  30.5 s; status, status, status, stop, status; no record
- stop: no record | status gone | stop no answer | then gone in 9 s
  34.9 s; status, status, status, stop, status, status; no record
- stop: no record | status gone | stop 504 | then gone
  2.0 s; status, status, status, stop, status, status, status; no record
- stop: no record | status gone | stop 504 | then gone, slowly
  15.5 s; status, status, status, stop, status; no record
- stop: no record | status gone | stop 504 | then gone in 9 s
  19.9 s; status, status, status, stop, status, status; no record
- stop: no record | status gone | stop 599 | then gone
  2.0 s; status, status, status, stop, status, status, status; no record
- stop: no record | status gone | stop 599 | then gone, slowly
  15.5 s; status, status, status, stop, status; no record
- stop: no record | status gone | stop 599 | then gone in 9 s
  19.9 s; status, status, status, stop, status, status; no record
- stop: no record | status no answer | stop no answer | then gone
  31.0 s; status, stop, status, status, status; no record
- stop: no record | status no answer | stop no answer | then gone, slowly
  44.5 s; status, stop, status; no record
- stop: no record | status no answer | stop 504 | then gone
  16.0 s; status, stop, status, status, status; no record
- stop: no record | status no answer | stop 504 | then gone, slowly
  29.5 s; status, stop, status; no record
- stop: no record | status no answer | stop 504 | then gone in 9 s
  33.9 s; status, stop, status, status; no record
- stop: no record | status no answer | stop 599 | then gone
  16.0 s; status, stop, status, status, status; no record
- stop: no record | status no answer | stop 599 | then gone, slowly
  29.5 s; status, stop, status; no record
- stop: no record | status no answer | stop 599 | then gone in 9 s
  33.9 s; status, stop, status, status; no record
- stop: no record | status 502 | stop 599 | then gone
  1.0 s; status, stop, status, status, status; no record
- stop: no record | status 502 | stop 599 | then gone, slowly
  14.5 s; status, stop, status; no record
- stop: no record | status 502 | stop 599 | then gone in 9 s
  18.9 s; status, stop, status, status; no record

```text
A stop was sent for the copy of `copy:FileStation_17918443788CE649B9`, but DSM was slow to answer it and DSM didn't answer a status check either, so whether it stopped isn't known. Call file_task with this handle to see whether it's still running before sending another stop.
```

- stop: no record | status gone in 9 s | stop no answer
  45.0 s; status, status, stop, status, status; no record
- stop: no record | status finished, at the last moment | stop 504
  30.0 s; status, stop, status; no record
- stop: no record | status finished, at the last moment | stop no answer
  45.0 s; status, stop, status; no record
- stop: no record | status finished, at the last moment | stop 502
  30.0 s; status, stop, status; no record
- stop: no record | status no answer | stop 504
  30.0 s; status, stop, status; no record
- stop: no record | status no answer | stop no answer
  45.0 s; status, stop, status; no record
- stop: no record | status no answer | stop 502
  30.0 s; status, stop, status; no record
- stop: no record | status no connection | stop 504
  0.0 s; status, stop, status; no record
- stop: no record | status no connection | stop no answer
  15.0 s; status, stop, status; no record
- stop: no record | status no connection | stop 502
  0.0 s; status, stop, status; no record
- stop: no record | status dropped | stop 504
  0.0 s; status, status, stop, status, status; no record
- stop: no record | status dropped | stop no answer
  15.0 s; status, status, stop, status, status; no record
- stop: no record | status dropped | stop 502
  0.0 s; status, status, stop, status, status; no record
- stop: no record | status gone | stop no answer | then finished, at the last moment
  31.0 s; status, status, status, stop, status; no record
- stop: no record | status gone | stop no answer | then no answer
  31.0 s; status, status, status, stop, status; no record
- stop: no record | status gone | stop no answer | then no connection
  16.0 s; status, status, status, stop, status; no record
- stop: no record | status gone | stop no answer | then dropped
  16.0 s; status, status, status, stop, status, status; no record
- stop: no record | status gone | stop no answer | then expired, login silent
  31.5 s; status, status, status, stop, status, login; no record
- stop: no record | status gone | stop 504 | then finished, at the last moment
  16.0 s; status, status, status, stop, status; no record
- stop: no record | status gone | stop 504 | then no answer
  16.0 s; status, status, status, stop, status; no record
- stop: no record | status gone | stop 504 | then no connection
  1.0 s; status, status, status, stop, status; no record
- stop: no record | status gone | stop 504 | then dropped
  1.0 s; status, status, status, stop, status, status; no record
- stop: no record | status gone | stop 504 | then expired, login silent
  16.5 s; status, status, status, stop, status, login; no record
- stop: no record | status no answer | stop no answer | then gone in 9 s
  45.0 s; status, stop, status, status; no record
- stop: no record | status no answer | stop no answer | then gone once, then slowly running
  45.0 s; status, stop, status, status; no record
- stop: no record | status no answer | stop no answer | then finished, at the last moment
  45.0 s; status, stop, status; no record
- stop: no record | status no answer | stop no answer | then no answer
  45.0 s; status, stop, status; no record
- stop: no record | status no answer | stop no answer | then no connection
  30.0 s; status, stop, status; no record
- stop: no record | status no answer | stop no answer | then dropped
  30.0 s; status, stop, status, status; no record
- stop: no record | status no answer | stop no answer | then expired, login silent
  45.0 s; status, stop, status, login; no record
- stop: no record | status no answer | stop 504 | then finished, at the last moment
  30.0 s; status, stop, status; no record
- stop: no record | status no answer | stop 504 | then no answer
  30.0 s; status, stop, status; no record
- stop: no record | status no answer | stop 504 | then no connection
  15.0 s; status, stop, status; no record
- stop: no record | status no answer | stop 504 | then dropped
  15.0 s; status, stop, status, status; no record
- stop: no record | status no answer | stop 504 | then expired, login silent
  30.5 s; status, stop, status, login; no record

```text
A stop was sent for the copy of /s/a, but DSM was slow to answer it and DSM didn't answer a status check either, so whether it stopped isn't known. Don't send another stop before 2026-10-12 22:48:16 UTC: if it still shows as running after that, the stop can be sent again. Check when the user asks, or before doing anything that depends on the result.
```

- stop: copy | status gone in 9 s | stop no answer
  45.0 s; status, status, stop, status, status; noted +19 s, None, counts None, unsettled, base None

```text
A stop was sent for the copy of `copy:FileStation_17918443788CE649B9`, but DSM hasn't confirmed it yet: the task still shows as running (1 of 8,192 items, 50%). DSM can be slow to confirm a stop that already took effect. Don't send another stop before 2026-10-12 22:48:17 UTC: if it still shows as running after that, the stop can be sent again. Check when the user asks, or before doing anything that depends on the result.
```

- stop: no record | status gone once, then slowly running | stop 504
  39.0 s; status, status, stop, status, status; noted +20 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- stop: no record | status gone once, then slowly running | stop 502
  39.0 s; status, status, stop, status, status; noted +20 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None

```text
A stop was sent for the copy of `copy:FileStation_17918443788CE649B9`, but DSM was slow to answer it and DSM didn't answer a status check either, so whether it stopped isn't known. Don't send another stop before 2026-10-12 22:48:17 UTC: if it still shows as running after that, the stop can be sent again. Check when the user asks, or before doing anything that depends on the result.
```

- stop: no record | status gone once, then slowly running | stop no answer
  45.0 s; status, status, stop, status, status; noted +20 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None

```text
A stop was sent for the copy of /s/a, but DSM hasn't confirmed it yet: the task still shows as running (1 of 8,192 items, 50%). DSM can be slow to confirm a stop that already took effect. Don't send another stop before 2026-10-12 22:48:17 UTC: if it still shows as running after that, the stop can be sent again. Check when the user asks, or before doing anything that depends on the result.
```

- stop: copy | status gone once, then slowly running | stop 504
  39.0 s; status, status, stop, status, status; noted +20 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- stop: copy | status gone once, then slowly running | stop 502
  39.0 s; status, status, stop, status, status; noted +20 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None

```text
A stop was sent for the copy of /s/a, but DSM was slow to answer it and DSM didn't answer a status check either, so whether it stopped isn't known. Don't send another stop before 2026-10-12 22:48:17 UTC: if it still shows as running after that, the stop can be sent again. Check when the user asks, or before doing anything that depends on the result.
```

- stop: copy | status gone once, then slowly running | stop no answer
  45.0 s; status, status, stop, status, status; noted +20 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None

```text
A stop was sent for the copy of `copy:FileStation_17918443788CE649B9`, but DSM hasn't confirmed it yet: the task still shows as running (1 of 8,192 items, 50%). DSM can be slow to confirm a stop that already took effect. Don't send another stop before 2026-10-12 22:48:12 UTC: if it still shows as running after that, the stop can be sent again. Check when the user asks, or before doing anything that depends on the result.
```

- stop: no record | status running, slowly | stop 504
  29.0 s; status, stop, status; noted +14 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- stop: no record | status running, slowly | stop no answer
  44.0 s; status, stop, status; noted +14 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- stop: no record | status running, slowly | stop 502
  29.0 s; status, stop, status; noted +14 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- stop: no record | status running, slowly | stop no answer | then running
  29.5 s; status, stop, status; noted +14 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- stop: no record | status running, slowly | stop no answer | then running, slowly
  44.0 s; status, stop, status; noted +14 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- stop: no record | status running, slowly | stop no answer | then expired, logged in
  29.5 s; status, stop, status, login, status; noted +14 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None

```text
A stop was sent for the copy of /s/a, but DSM hasn't confirmed it yet: the task still shows as running (1 of 8,192 items, 50%). DSM can be slow to confirm a stop that already took effect. Don't send another stop before 2026-10-12 22:48:12 UTC: if it still shows as running after that, the stop can be sent again. Check when the user asks, or before doing anything that depends on the result.
```

- stop: copy | status running, slowly | stop 504
  29.0 s; status, stop, status; noted +14 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- stop: copy | status running, slowly | stop no answer
  44.0 s; status, stop, status; noted +14 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- stop: copy | status running, slowly | stop 502
  29.0 s; status, stop, status; noted +14 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- stop: copy | status running, slowly | stop no answer | then running
  29.5 s; status, stop, status; noted +14 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- stop: copy | status running, slowly | stop no answer | then running, slowly
  44.0 s; status, stop, status; noted +14 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- stop: copy | status running, slowly | stop no answer | then expired, logged in
  29.5 s; status, stop, status, login, status; noted +14 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None

```text
A stop was sent for the copy of `copy:FileStation_17918443788CE649B9`, but the status check before it got no answer (ReadTimeout), so whether it stopped (or had already ended) isn't known. Call file_task with this handle to see whether it's still running before sending another stop.
```

- stop: no record | status finished, at the last moment | stop ok
  15.0 s; status, stop; no record
- stop: no record | status finished, at the last moment | stop ok, slowly
  29.0 s; status, stop; no record
- stop: no record | status finished, at the last moment | stop expired, logged in
  15.0 s; status, stop, login, stop; no record
- stop: no record | status no answer | stop ok
  15.0 s; status, stop; no record
- stop: no record | status no answer | stop ok, slowly
  29.0 s; status, stop; no record
- stop: no record | status no answer | stop expired, logged in
  15.0 s; status, stop, login, stop; no record

```text
ERROR timeout, retryable: Stop task failed: DSM didn't answer the status request for `copy:FileStation_17918443788CE649B9` (ReadTimeout). The stop wasn't accepted.
-> Call file_task with this handle to see whether the task is still running, or list the path to see what's left.
```

- stop: no record | status finished, at the last moment | stop 401
  30.0 s; status, stop, status; no record
- stop: no record | status finished, at the last moment | stop 599
  30.0 s; status, stop, status; no record
- stop: copy | status finished, at the last moment | stop 401
  30.0 s; status, stop, status; no note
- stop: copy | status finished, at the last moment | stop 599
  30.0 s; status, stop, status; no note
- stop: no record | status no answer | stop 401
  30.0 s; status, stop, status; no record
- stop: no record | status no answer | stop 599
  30.0 s; status, stop, status; no record
- stop: copy | status no answer | stop 401
  30.0 s; status, stop, status; no note
- stop: copy | status no answer | stop 599
  30.0 s; status, stop, status; no note
- stop: no record | status running | stop 599 | then finished, at the last moment
  15.0 s; status, stop, status; no record
- stop: no record | status running | stop 599 | then no answer
  15.0 s; status, stop, status; no record
- stop: copy | status running | stop 599 | then finished, at the last moment
  15.0 s; status, stop, status; no note
- stop: copy | status running | stop 599 | then no answer
  15.0 s; status, stop, status; no note
- stop: no record | status gone | stop 599 | then finished, at the last moment
  16.0 s; status, status, status, stop, status; no record
- stop: no record | status gone | stop 599 | then no answer
  16.0 s; status, status, status, stop, status; no record
- stop: copy | status gone | stop 599 | then finished, at the last moment
  16.0 s; status, status, status, stop, status; no note
- stop: copy | status gone | stop 599 | then no answer
  16.0 s; status, status, status, stop, status; no note
- stop: no record | status no answer | stop 599 | then finished, at the last moment
  30.0 s; status, stop, status; no record
- stop: no record | status no answer | stop 599 | then no answer
  30.0 s; status, stop, status; no record
- stop: copy | status no answer | stop 599 | then finished, at the last moment
  30.0 s; status, stop, status; no note
- stop: copy | status no answer | stop 599 | then no answer
  30.0 s; status, stop, status; no note
- stop: no record | status 502 | stop 599 | then finished, at the last moment
  15.0 s; status, stop, status; no record
- stop: no record | status 502 | stop 599 | then no answer
  15.0 s; status, stop, status; no record
- stop: copy | status 502 | stop 599 | then finished, at the last moment
  15.0 s; status, stop, status; no note
- stop: copy | status 502 | stop 599 | then no answer
  15.0 s; status, stop, status; no note

```text
A stop was sent for the copy of /s/a, but the status check before it got no answer (ReadTimeout), so whether it stopped (or had already ended) isn't known. Don't send another stop before 2026-10-12 22:48:13 UTC: if it still shows as running after that, the stop can be sent again. Check when the user asks, or before doing anything that depends on the result.
```

- stop: copy | status finished, at the last moment | stop ok
  15.0 s; status, stop; noted +15 s, None, counts None, unsettled, base None
- stop: copy | status finished, at the last moment | stop ok, slowly
  29.0 s; status, stop; noted +15 s, None, counts None, unsettled, base None
- stop: copy | status finished, at the last moment | stop expired, logged in
  15.0 s; status, stop, login, stop; noted +15 s, None, counts None, unsettled, base None
- stop: copy | status no answer | stop ok
  15.0 s; status, stop; noted +15 s, None, counts None, unsettled, base None
- stop: copy | status no answer | stop ok, slowly
  29.0 s; status, stop; noted +15 s, None, counts None, unsettled, base None
- stop: copy | status no answer | stop expired, logged in
  15.0 s; status, stop, login, stop; noted +15 s, None, counts None, unsettled, base None

```text
A stop was sent for the copy of /s/a, but DSM was slow to answer it and DSM didn't answer a status check either, so whether it stopped isn't known. Don't send another stop before 2026-10-12 22:48:13 UTC: if it still shows as running after that, the stop can be sent again. Check when the user asks, or before doing anything that depends on the result.
```

- stop: copy | status finished, at the last moment | stop 504
  30.0 s; status, stop, status; noted +15 s, None, counts None, unsettled, base None
- stop: copy | status finished, at the last moment | stop no answer
  45.0 s; status, stop, status; noted +15 s, None, counts None, unsettled, base None
- stop: copy | status finished, at the last moment | stop 502
  30.0 s; status, stop, status; noted +15 s, None, counts None, unsettled, base None
- stop: copy | status no answer | stop 504
  30.0 s; status, stop, status; noted +15 s, None, counts None, unsettled, base None
- stop: copy | status no answer | stop no answer
  45.0 s; status, stop, status; noted +15 s, None, counts None, unsettled, base None
- stop: copy | status no answer | stop 502
  30.0 s; status, stop, status; noted +15 s, None, counts None, unsettled, base None
- stop: copy | status no answer | stop no answer | then gone in 9 s
  45.0 s; status, stop, status, status; noted +15 s, None, counts None, unsettled, base None
- stop: copy | status no answer | stop no answer | then gone once, then slowly running
  45.0 s; status, stop, status, status; noted +15 s, None, counts None, unsettled, base None
- stop: copy | status no answer | stop no answer | then finished, at the last moment
  45.0 s; status, stop, status; noted +15 s, None, counts None, unsettled, base None
- stop: copy | status no answer | stop no answer | then no answer
  45.0 s; status, stop, status; noted +15 s, None, counts None, unsettled, base None
- stop: copy | status no answer | stop no answer | then no connection
  30.0 s; status, stop, status; noted +15 s, None, counts None, unsettled, base None
- stop: copy | status no answer | stop no answer | then dropped
  30.0 s; status, stop, status, status; noted +15 s, None, counts None, unsettled, base None
- stop: copy | status no answer | stop no answer | then expired, login silent
  45.0 s; status, stop, status, login; noted +15 s, None, counts None, unsettled, base None
- stop: copy | status no answer | stop 504 | then finished, at the last moment
  30.0 s; status, stop, status; noted +15 s, None, counts None, unsettled, base None
- stop: copy | status no answer | stop 504 | then no answer
  30.0 s; status, stop, status; noted +15 s, None, counts None, unsettled, base None
- stop: copy | status no answer | stop 504 | then no connection
  15.0 s; status, stop, status; noted +15 s, None, counts None, unsettled, base None
- stop: copy | status no answer | stop 504 | then dropped
  15.0 s; status, stop, status, status; noted +15 s, None, counts None, unsettled, base None
- stop: copy | status no answer | stop 504 | then expired, login silent
  30.5 s; status, stop, status, login; noted +15 s, None, counts None, unsettled, base None

```text
A stop was sent for the copy of `copy:FileStation_17918443788CE649B9`, but the status check before it got data from DSM that couldn't be read, so whether it stopped (or had already ended) isn't known. Call file_task with this handle to see whether it's still running before sending another stop.
```

- stop: no record | status no data | stop ok
  0.0 s; status, stop; no record
- stop: no record | status no data | stop ok, slowly
  14.0 s; status, stop; no record
- stop: no record | status no data | stop expired, logged in
  0.0 s; status, stop, login, stop; no record

```text
ERROR unavailable, retryable: Stop task failed for `copy:FileStation_17918443788CE649B9`: SYNO.FileStation.CopyMove status: the reply's data isn't an object. The stop wasn't accepted.
-> Call file_task with this handle to see whether the task is still running, or list the path to see what's left.
```

- stop: no record | status no data | stop 401
  0.0 s; status, stop, status; no record
- stop: no record | status no data | stop 599
  0.0 s; status, stop, status; no record
- stop: copy | status no data | stop 401
  0.0 s; status, stop, status; no note
- stop: copy | status no data | stop 599
  0.0 s; status, stop, status; no note
- stop: no record | status running | stop 599 | then no data
  0.0 s; status, stop, status; no record
- stop: copy | status running | stop 599 | then no data
  0.0 s; status, stop, status; no note
- stop: no record | status gone | stop 599 | then no data
  1.0 s; status, status, status, stop, status; no record
- stop: copy | status gone | stop 599 | then no data
  1.0 s; status, status, status, stop, status; no note
- stop: no record | status no answer | stop 599 | then no data
  15.0 s; status, stop, status; no record
- stop: copy | status no answer | stop 599 | then no data
  15.0 s; status, stop, status; no note
- stop: no record | status 502 | stop 599 | then no data
  0.0 s; status, stop, status; no record
- stop: copy | status 502 | stop 599 | then no data
  0.0 s; status, stop, status; no note

```text
A stop was sent for the copy of `copy:FileStation_17918443788CE649B9`, but DSM was slow to answer it and DSM's answer to a status check couldn't be read, so whether it stopped isn't known. Call file_task with this handle to see whether it's still running before sending another stop.
```

- stop: no record | status no data | stop 504
  0.0 s; status, stop, status; no record
- stop: no record | status no data | stop no answer
  15.0 s; status, stop, status; no record
- stop: no record | status no data | stop 502
  0.0 s; status, stop, status; no record
- stop: no record | status gone | stop no answer | then no data
  16.0 s; status, status, status, stop, status; no record
- stop: no record | status gone | stop no answer | then 500
  16.0 s; status, status, status, stop, status; no record
- stop: no record | status gone | stop no answer | then 502
  16.0 s; status, status, status, stop, status; no record
- stop: no record | status gone | stop no answer | then 403
  16.0 s; status, status, status, stop, status; no record
- stop: no record | status gone | stop no answer | then 414
  16.0 s; status, status, status, stop, status; no record
- stop: no record | status gone | stop no answer | then a page
  16.0 s; status, status, status, stop, status; no record
- stop: no record | status gone | stop no answer | then expired, login 502
  16.0 s; status, status, status, stop, status, login; no record
- stop: no record | status gone | stop 504 | then no data
  1.0 s; status, status, status, stop, status; no record
- stop: no record | status gone | stop 504 | then 500
  1.0 s; status, status, status, stop, status; no record
- stop: no record | status gone | stop 504 | then 502
  1.0 s; status, status, status, stop, status; no record
- stop: no record | status gone | stop 504 | then 403
  1.0 s; status, status, status, stop, status; no record
- stop: no record | status gone | stop 504 | then 414
  1.0 s; status, status, status, stop, status; no record
- stop: no record | status gone | stop 504 | then a page
  1.0 s; status, status, status, stop, status; no record
- stop: no record | status gone | stop 504 | then expired, login 502
  1.0 s; status, status, status, stop, status, login; no record
- stop: no record | status no answer | stop no answer | then no data
  30.0 s; status, stop, status; no record
- stop: no record | status no answer | stop no answer | then 500
  30.0 s; status, stop, status; no record
- stop: no record | status no answer | stop no answer | then 502
  30.0 s; status, stop, status; no record
- stop: no record | status no answer | stop no answer | then 403
  30.0 s; status, stop, status; no record
- stop: no record | status no answer | stop no answer | then 414
  30.0 s; status, stop, status; no record
- stop: no record | status no answer | stop no answer | then a page
  30.0 s; status, stop, status; no record
- stop: no record | status no answer | stop no answer | then expired, login 502
  30.0 s; status, stop, status, login; no record
- stop: no record | status no answer | stop 504 | then no data
  15.0 s; status, stop, status; no record
- stop: no record | status no answer | stop 504 | then 500
  15.0 s; status, stop, status; no record
- stop: no record | status no answer | stop 504 | then 502
  15.0 s; status, stop, status; no record
- stop: no record | status no answer | stop 504 | then 403
  15.0 s; status, stop, status; no record
- stop: no record | status no answer | stop 504 | then 414
  15.0 s; status, stop, status; no record
- stop: no record | status no answer | stop 504 | then a page
  15.0 s; status, stop, status; no record
- stop: no record | status no answer | stop 504 | then expired, login 502
  15.0 s; status, stop, status, login; no record

```text
A stop was sent for the copy of /s/a, but the status check before it got data from DSM that couldn't be read, so whether it stopped (or had already ended) isn't known. Don't send another stop before 2026-10-12 22:47:58 UTC: if it still shows as running after that, the stop can be sent again. Check when the user asks, or before doing anything that depends on the result.
```

- stop: copy | status no data | stop ok
  0.0 s; status, stop; noted +0 s, None, counts None, unsettled, base None
- stop: copy | status no data | stop ok, slowly
  14.0 s; status, stop; noted +0 s, None, counts None, unsettled, base None
- stop: copy | status no data | stop expired, logged in
  0.0 s; status, stop, login, stop; noted +0 s, None, counts None, unsettled, base None

```text
A stop was sent for the copy of /s/a, but DSM was slow to answer it and DSM's answer to a status check couldn't be read, so whether it stopped isn't known. Don't send another stop before 2026-10-12 22:47:58 UTC: if it still shows as running after that, the stop can be sent again. Check when the user asks, or before doing anything that depends on the result.
```

- stop: copy | status no data | stop 504
  0.0 s; status, stop, status; noted +0 s, None, counts None, unsettled, base None
- stop: copy | status no data | stop no answer
  15.0 s; status, stop, status; noted +0 s, None, counts None, unsettled, base None
- stop: copy | status no data | stop 502
  0.0 s; status, stop, status; noted +0 s, None, counts None, unsettled, base None
- stop: copy | status running | stop no answer | then no data
  15.0 s; status, stop, status; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: copy | status running | stop no answer | then 500
  15.0 s; status, stop, status; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: copy | status running | stop no answer | then 502
  15.0 s; status, stop, status; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: copy | status running | stop no answer | then 403
  15.0 s; status, stop, status; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: copy | status running | stop no answer | then 414
  15.0 s; status, stop, status; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: copy | status running | stop no answer | then a page
  15.0 s; status, stop, status; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: copy | status running | stop no answer | then expired, login 502
  15.0 s; status, stop, status, login; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: copy | status running | stop 504 | then no data
  0.0 s; status, stop, status; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: copy | status running | stop 504 | then 500
  0.0 s; status, stop, status; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: copy | status running | stop 504 | then 502
  0.0 s; status, stop, status; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: copy | status running | stop 504 | then 403
  0.0 s; status, stop, status; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: copy | status running | stop 504 | then 414
  0.0 s; status, stop, status; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: copy | status running | stop 504 | then a page
  0.0 s; status, stop, status; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: copy | status running | stop 504 | then expired, login 502
  0.0 s; status, stop, status, login; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None

```text
A stop was sent for the copy of `copy:FileStation_17918443788CE649B9`, but the status check before it couldn't reach DSM (ConnectError: refused), so whether it stopped (or had already ended) isn't known. Call file_task with this handle to see whether it's still running before sending another stop.
```

- stop: no record | status no connection | stop ok
  0.0 s; status, stop; no record
- stop: no record | status no connection | stop ok, slowly
  14.0 s; status, stop; no record
- stop: no record | status no connection | stop expired, logged in
  0.0 s; status, stop, login, stop; no record

```text
ERROR unavailable, retryable: Stop task failed: DSM couldn't be reached for the status request for `copy:FileStation_17918443788CE649B9` (ConnectError: refused). The stop wasn't accepted.
-> Call file_task with this handle to see whether the task is still running, or list the path to see what's left.
```

- stop: no record | status no connection | stop 401
  0.0 s; status, stop, status; no record
- stop: no record | status no connection | stop 599
  0.0 s; status, stop, status; no record
- stop: copy | status no connection | stop 401
  0.0 s; status, stop, status; no note
- stop: copy | status no connection | stop 599
  0.0 s; status, stop, status; no note
- stop: no record | status running | stop 599 | then no connection
  0.0 s; status, stop, status; no record
- stop: copy | status running | stop 599 | then no connection
  0.0 s; status, stop, status; no note
- stop: no record | status gone | stop 599 | then no connection
  1.0 s; status, status, status, stop, status; no record
- stop: copy | status gone | stop 599 | then no connection
  1.0 s; status, status, status, stop, status; no note
- stop: no record | status no answer | stop 599 | then no connection
  15.0 s; status, stop, status; no record
- stop: copy | status no answer | stop 599 | then no connection
  15.0 s; status, stop, status; no note
- stop: no record | status 502 | stop 599 | then no connection
  0.0 s; status, stop, status; no record
- stop: copy | status 502 | stop 599 | then no connection
  0.0 s; status, stop, status; no note

```text
A stop was sent for the copy of /s/a, but the status check before it couldn't reach DSM (ConnectError: refused), so whether it stopped (or had already ended) isn't known. Don't send another stop before 2026-10-12 22:47:58 UTC: if it still shows as running after that, the stop can be sent again. Check when the user asks, or before doing anything that depends on the result.
```

- stop: copy | status no connection | stop ok
  0.0 s; status, stop; noted +0 s, None, counts None, unsettled, base None
- stop: copy | status no connection | stop ok, slowly
  14.0 s; status, stop; noted +0 s, None, counts None, unsettled, base None
- stop: copy | status no connection | stop expired, logged in
  0.0 s; status, stop, login, stop; noted +0 s, None, counts None, unsettled, base None

```text
A stop was sent for the copy of /s/a, but DSM was slow to answer it and DSM didn't answer a status check either, so whether it stopped isn't known. Don't send another stop before 2026-10-12 22:47:58 UTC: if it still shows as running after that, the stop can be sent again. Check when the user asks, or before doing anything that depends on the result.
```

- stop: copy | status no connection | stop 504
  0.0 s; status, stop, status; noted +0 s, None, counts None, unsettled, base None
- stop: copy | status no connection | stop no answer
  15.0 s; status, stop, status; noted +0 s, None, counts None, unsettled, base None
- stop: copy | status no connection | stop 502
  0.0 s; status, stop, status; noted +0 s, None, counts None, unsettled, base None
- stop: copy | status dropped | stop 504
  0.0 s; status, status, stop, status, status; noted +0 s, None, counts None, unsettled, base None
- stop: copy | status dropped | stop no answer
  15.0 s; status, status, stop, status, status; noted +0 s, None, counts None, unsettled, base None
- stop: copy | status dropped | stop 502
  0.0 s; status, status, stop, status, status; noted +0 s, None, counts None, unsettled, base None
- stop: copy | status running | stop no answer | then finished, at the last moment
  30.0 s; status, stop, status; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: copy | status running | stop no answer | then no answer
  30.0 s; status, stop, status; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: copy | status running | stop no answer | then no connection
  15.0 s; status, stop, status; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: copy | status running | stop no answer | then dropped
  15.0 s; status, stop, status, status; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: copy | status running | stop no answer | then expired, login silent
  30.5 s; status, stop, status, login; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: copy | status running | stop 504 | then finished, at the last moment
  15.0 s; status, stop, status; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: copy | status running | stop 504 | then no answer
  15.0 s; status, stop, status; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: copy | status running | stop 504 | then no connection
  0.0 s; status, stop, status; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: copy | status running | stop 504 | then dropped
  0.0 s; status, stop, status, status; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: copy | status running | stop 504 | then expired, login silent
  15.5 s; status, stop, status, login; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None

```text
A stop was sent for the copy of `copy:FileStation_17918443788CE649B9`, but the status check before it got no answer (ReadError), so whether it stopped (or had already ended) isn't known. Call file_task with this handle to see whether it's still running before sending another stop.
```

- stop: no record | status dropped | stop ok
  0.0 s; status, status, stop; no record
- stop: no record | status dropped | stop ok, slowly
  14.0 s; status, status, stop; no record
- stop: no record | status dropped | stop expired, logged in
  0.0 s; status, status, stop, login, stop; no record

```text
ERROR unavailable, retryable: Stop task failed: DSM lost the connection during the status request for `copy:FileStation_17918443788CE649B9` (ReadError). The stop wasn't accepted.
-> Call file_task with this handle to see whether the task is still running, or list the path to see what's left.
```

- stop: no record | status dropped | stop 401
  0.0 s; status, status, stop, status, status; no record
- stop: no record | status dropped | stop 599
  0.0 s; status, status, stop, status, status; no record
- stop: copy | status dropped | stop 401
  0.0 s; status, status, stop, status, status; no note
- stop: copy | status dropped | stop 599
  0.0 s; status, status, stop, status, status; no note
- stop: no record | status running | stop 599 | then dropped
  0.0 s; status, stop, status, status; no record
- stop: copy | status running | stop 599 | then dropped
  0.0 s; status, stop, status, status; no note
- stop: no record | status gone | stop 599 | then dropped
  1.0 s; status, status, status, stop, status, status; no record
- stop: copy | status gone | stop 599 | then dropped
  1.0 s; status, status, status, stop, status, status; no note
- stop: no record | status no answer | stop 599 | then dropped
  15.0 s; status, stop, status, status; no record
- stop: copy | status no answer | stop 599 | then dropped
  15.0 s; status, stop, status, status; no note
- stop: no record | status 502 | stop 599 | then dropped
  0.0 s; status, stop, status, status; no record
- stop: copy | status 502 | stop 599 | then dropped
  0.0 s; status, stop, status, status; no note

```text
A stop was sent for the copy of /s/a, but the status check before it got no answer (ReadError), so whether it stopped (or had already ended) isn't known. Don't send another stop before 2026-10-12 22:47:58 UTC: if it still shows as running after that, the stop can be sent again. Check when the user asks, or before doing anything that depends on the result.
```

- stop: copy | status dropped | stop ok
  0.0 s; status, status, stop; noted +0 s, None, counts None, unsettled, base None
- stop: copy | status dropped | stop ok, slowly
  14.0 s; status, status, stop; noted +0 s, None, counts None, unsettled, base None
- stop: copy | status dropped | stop expired, logged in
  0.0 s; status, status, stop, login, stop; noted +0 s, None, counts None, unsettled, base None

```text
A stop was sent for the copy of `copy:FileStation_17918443788CE649B9`, but the status check before it got HTTP 500, so whether it stopped (or had already ended) isn't known. Call file_task with this handle to see whether it's still running before sending another stop.
```

- stop: no record | status 500 | stop ok
  0.0 s; status, stop; no record
- stop: no record | status 500 | stop ok, slowly
  14.0 s; status, stop; no record
- stop: no record | status 500 | stop expired, logged in
  0.0 s; status, stop, login, stop; no record

```text
ERROR unavailable, retryable: Stop task failed for `copy:FileStation_17918443788CE649B9`: SYNO.FileStation.CopyMove/status: DSM answered HTTP 500. The stop wasn't accepted.
-> DSM, or a proxy in front of it, had a server error. Try again shortly; if it keeps happening, run 'mcp-synology check --config <your config file>' (with no config file, set SYNOLOGY_HOST and SYNOLOGY_HTTPS, and SYNOLOGY_PORT if it isn't DSM's default, to what the server has, and leave out --config). Call file_task with this handle to see whether the task is still running, or list the path to see what's left.
```

- stop: no record | status 500 | stop 401
  0.0 s; status, stop, status; no record
- stop: no record | status 500 | stop 599
  0.0 s; status, stop, status; no record
- stop: copy | status 500 | stop 401
  0.0 s; status, stop, status; no note
- stop: copy | status 500 | stop 599
  0.0 s; status, stop, status; no note
- stop: no record | status running | stop 599 | then 500
  0.0 s; status, stop, status; no record
- stop: copy | status running | stop 599 | then 500
  0.0 s; status, stop, status; no note
- stop: no record | status gone | stop 599 | then 500
  1.0 s; status, status, status, stop, status; no record
- stop: copy | status gone | stop 599 | then 500
  1.0 s; status, status, status, stop, status; no note
- stop: no record | status no answer | stop 599 | then 500
  15.0 s; status, stop, status; no record
- stop: copy | status no answer | stop 599 | then 500
  15.0 s; status, stop, status; no note
- stop: no record | status 502 | stop 599 | then 500
  0.0 s; status, stop, status; no record
- stop: copy | status 502 | stop 599 | then 500
  0.0 s; status, stop, status; no note

```text
ERROR unavailable, not retryable: Stop task failed for `copy:FileStation_17918443788CE649B9`: SYNO.FileStation.CopyMove/stop: DSM answered HTTP 504. The stop may or may not have taken effect.
-> DSM, or a proxy in front of it, had a server error. Check the task before sending another stop; if it keeps happening, run 'mcp-synology check --config <your config file>' (with no config file, set SYNOLOGY_HOST and SYNOLOGY_HTTPS, and SYNOLOGY_PORT if it isn't DSM's default, to what the server has, and leave out --config). Call file_task with this handle to see whether the task is still running, or list the path to see what's left.
```

- stop: no record | status 500 | stop 504
  0.0 s; status, stop; no record
- stop: copy | status 500 | stop 504
  0.0 s; status, stop; no note
- stop: no record | status 502 | stop 504
  0.0 s; status, stop; no record
- stop: copy | status 502 | stop 504
  0.0 s; status, stop; no note
- stop: no record | status 502 | stop 504 | then running
  0.0 s; status, stop; no record
- stop: no record | status 502 | stop 504 | then running, nothing done yet
  0.0 s; status, stop; no record
- stop: no record | status 502 | stop 504 | then moved
  0.0 s; status, stop; no record
- stop: no record | status 502 | stop 504 | then finished
  0.0 s; status, stop; no record
- stop: no record | status 502 | stop 504 | then failed
  0.0 s; status, stop; no record
- stop: no record | status 502 | stop 504 | then delete failed
  0.0 s; status, stop; no record
- stop: no record | status 502 | stop 504 | then gone
  0.0 s; status, stop; no record
- stop: no record | status 502 | stop 504 | then gone, slowly
  0.0 s; status, stop; no record
- stop: no record | status 502 | stop 504 | then gone in 9 s
  0.0 s; status, stop; no record
- stop: no record | status 502 | stop 504 | then gone once, then slowly running
  0.0 s; status, stop; no record
- stop: no record | status 502 | stop 504 | then running, slowly
  0.0 s; status, stop; no record
- stop: no record | status 502 | stop 504 | then finished, at the last moment
  0.0 s; status, stop; no record
- stop: no record | status 502 | stop 504 | then finished, slowly
  0.0 s; status, stop; no record
- stop: no record | status 502 | stop 504 | then no data
  0.0 s; status, stop; no record
- stop: no record | status 502 | stop 504 | then no answer
  0.0 s; status, stop; no record
- stop: no record | status 502 | stop 504 | then no connection
  0.0 s; status, stop; no record
- stop: no record | status 502 | stop 504 | then dropped
  0.0 s; status, stop; no record
- stop: no record | status 502 | stop 504 | then 500
  0.0 s; status, stop; no record
- stop: no record | status 502 | stop 504 | then 502
  0.0 s; status, stop; no record
- stop: no record | status 502 | stop 504 | then 403
  0.0 s; status, stop; no record
- stop: no record | status 502 | stop 504 | then 414
  0.0 s; status, stop; no record
- stop: no record | status 502 | stop 504 | then a page
  0.0 s; status, stop; no record
- stop: no record | status 502 | stop 504 | then 105
  0.0 s; status, stop; no record
- stop: no record | status 502 | stop 504 | then expired, login 502
  0.0 s; status, stop; no record
- stop: no record | status 502 | stop 504 | then expired, login refused
  0.0 s; status, stop; no record
- stop: no record | status 502 | stop 504 | then expired, login silent
  0.0 s; status, stop; no record
- stop: no record | status 502 | stop 504 | then expired, logged in
  0.0 s; status, stop; no record
- stop: copy | status 502 | stop 504 | then running
  0.0 s; status, stop; no note
- stop: copy | status 502 | stop 504 | then running, nothing done yet
  0.0 s; status, stop; no note
- stop: copy | status 502 | stop 504 | then moved
  0.0 s; status, stop; no note
- stop: copy | status 502 | stop 504 | then finished
  0.0 s; status, stop; no note
- stop: copy | status 502 | stop 504 | then failed
  0.0 s; status, stop; no note
- stop: copy | status 502 | stop 504 | then delete failed
  0.0 s; status, stop; no note
- stop: copy | status 502 | stop 504 | then gone
  0.0 s; status, stop; no note
- stop: copy | status 502 | stop 504 | then gone, slowly
  0.0 s; status, stop; no note
- stop: copy | status 502 | stop 504 | then gone in 9 s
  0.0 s; status, stop; no note
- stop: copy | status 502 | stop 504 | then gone once, then slowly running
  0.0 s; status, stop; no note
- stop: copy | status 502 | stop 504 | then running, slowly
  0.0 s; status, stop; no note
- stop: copy | status 502 | stop 504 | then finished, at the last moment
  0.0 s; status, stop; no note
- stop: copy | status 502 | stop 504 | then finished, slowly
  0.0 s; status, stop; no note
- stop: copy | status 502 | stop 504 | then no data
  0.0 s; status, stop; no note
- stop: copy | status 502 | stop 504 | then no answer
  0.0 s; status, stop; no note
- stop: copy | status 502 | stop 504 | then no connection
  0.0 s; status, stop; no note
- stop: copy | status 502 | stop 504 | then dropped
  0.0 s; status, stop; no note
- stop: copy | status 502 | stop 504 | then 500
  0.0 s; status, stop; no note
- stop: copy | status 502 | stop 504 | then 502
  0.0 s; status, stop; no note
- stop: copy | status 502 | stop 504 | then 403
  0.0 s; status, stop; no note
- stop: copy | status 502 | stop 504 | then 414
  0.0 s; status, stop; no note
- stop: copy | status 502 | stop 504 | then a page
  0.0 s; status, stop; no note
- stop: copy | status 502 | stop 504 | then 105
  0.0 s; status, stop; no note
- stop: copy | status 502 | stop 504 | then expired, login 502
  0.0 s; status, stop; no note
- stop: copy | status 502 | stop 504 | then expired, login refused
  0.0 s; status, stop; no note
- stop: copy | status 502 | stop 504 | then expired, login silent
  0.0 s; status, stop; no note
- stop: copy | status 502 | stop 504 | then expired, logged in
  0.0 s; status, stop; no note

```text
ERROR timeout, not retryable: Stop task failed: DSM didn't answer the stop request for `copy:FileStation_17918443788CE649B9` (ReadTimeout). The stop may or may not have taken effect.
-> Call file_task with this handle to see whether the task is still running, or list the path to see what's left.
```

- stop: no record | status 500 | stop no answer
  15.0 s; status, stop; no record
- stop: copy | status 500 | stop no answer
  15.0 s; status, stop; no note
- stop: no record | status 502 | stop no answer
  15.0 s; status, stop; no record
- stop: copy | status 502 | stop no answer
  15.0 s; status, stop; no note
- stop: no record | status 502 | stop no answer | then running
  15.0 s; status, stop; no record
- stop: no record | status 502 | stop no answer | then running, nothing done yet
  15.0 s; status, stop; no record
- stop: no record | status 502 | stop no answer | then moved
  15.0 s; status, stop; no record
- stop: no record | status 502 | stop no answer | then finished
  15.0 s; status, stop; no record
- stop: no record | status 502 | stop no answer | then failed
  15.0 s; status, stop; no record
- stop: no record | status 502 | stop no answer | then delete failed
  15.0 s; status, stop; no record
- stop: no record | status 502 | stop no answer | then gone
  15.0 s; status, stop; no record
- stop: no record | status 502 | stop no answer | then gone, slowly
  15.0 s; status, stop; no record
- stop: no record | status 502 | stop no answer | then gone in 9 s
  15.0 s; status, stop; no record
- stop: no record | status 502 | stop no answer | then gone once, then slowly running
  15.0 s; status, stop; no record
- stop: no record | status 502 | stop no answer | then running, slowly
  15.0 s; status, stop; no record
- stop: no record | status 502 | stop no answer | then finished, at the last moment
  15.0 s; status, stop; no record
- stop: no record | status 502 | stop no answer | then finished, slowly
  15.0 s; status, stop; no record
- stop: no record | status 502 | stop no answer | then no data
  15.0 s; status, stop; no record
- stop: no record | status 502 | stop no answer | then no answer
  15.0 s; status, stop; no record
- stop: no record | status 502 | stop no answer | then no connection
  15.0 s; status, stop; no record
- stop: no record | status 502 | stop no answer | then dropped
  15.0 s; status, stop; no record
- stop: no record | status 502 | stop no answer | then 500
  15.0 s; status, stop; no record
- stop: no record | status 502 | stop no answer | then 502
  15.0 s; status, stop; no record
- stop: no record | status 502 | stop no answer | then 403
  15.0 s; status, stop; no record
- stop: no record | status 502 | stop no answer | then 414
  15.0 s; status, stop; no record
- stop: no record | status 502 | stop no answer | then a page
  15.0 s; status, stop; no record
- stop: no record | status 502 | stop no answer | then 105
  15.0 s; status, stop; no record
- stop: no record | status 502 | stop no answer | then expired, login 502
  15.0 s; status, stop; no record
- stop: no record | status 502 | stop no answer | then expired, login refused
  15.0 s; status, stop; no record
- stop: no record | status 502 | stop no answer | then expired, login silent
  15.0 s; status, stop; no record
- stop: no record | status 502 | stop no answer | then expired, logged in
  15.0 s; status, stop; no record
- stop: copy | status 502 | stop no answer | then running
  15.0 s; status, stop; no note
- stop: copy | status 502 | stop no answer | then running, nothing done yet
  15.0 s; status, stop; no note
- stop: copy | status 502 | stop no answer | then moved
  15.0 s; status, stop; no note
- stop: copy | status 502 | stop no answer | then finished
  15.0 s; status, stop; no note
- stop: copy | status 502 | stop no answer | then failed
  15.0 s; status, stop; no note
- stop: copy | status 502 | stop no answer | then delete failed
  15.0 s; status, stop; no note
- stop: copy | status 502 | stop no answer | then gone
  15.0 s; status, stop; no note
- stop: copy | status 502 | stop no answer | then gone, slowly
  15.0 s; status, stop; no note
- stop: copy | status 502 | stop no answer | then gone in 9 s
  15.0 s; status, stop; no note
- stop: copy | status 502 | stop no answer | then gone once, then slowly running
  15.0 s; status, stop; no note
- stop: copy | status 502 | stop no answer | then running, slowly
  15.0 s; status, stop; no note
- stop: copy | status 502 | stop no answer | then finished, at the last moment
  15.0 s; status, stop; no note
- stop: copy | status 502 | stop no answer | then finished, slowly
  15.0 s; status, stop; no note
- stop: copy | status 502 | stop no answer | then no data
  15.0 s; status, stop; no note
- stop: copy | status 502 | stop no answer | then no answer
  15.0 s; status, stop; no note
- stop: copy | status 502 | stop no answer | then no connection
  15.0 s; status, stop; no note
- stop: copy | status 502 | stop no answer | then dropped
  15.0 s; status, stop; no note
- stop: copy | status 502 | stop no answer | then 500
  15.0 s; status, stop; no note
- stop: copy | status 502 | stop no answer | then 502
  15.0 s; status, stop; no note
- stop: copy | status 502 | stop no answer | then 403
  15.0 s; status, stop; no note
- stop: copy | status 502 | stop no answer | then 414
  15.0 s; status, stop; no note
- stop: copy | status 502 | stop no answer | then a page
  15.0 s; status, stop; no note
- stop: copy | status 502 | stop no answer | then 105
  15.0 s; status, stop; no note
- stop: copy | status 502 | stop no answer | then expired, login 502
  15.0 s; status, stop; no note
- stop: copy | status 502 | stop no answer | then expired, login refused
  15.0 s; status, stop; no note
- stop: copy | status 502 | stop no answer | then expired, login silent
  15.0 s; status, stop; no note
- stop: copy | status 502 | stop no answer | then expired, logged in
  15.0 s; status, stop; no note

```text
ERROR unavailable, not retryable: Stop task failed for `copy:FileStation_17918443788CE649B9`: SYNO.FileStation.CopyMove/stop: DSM answered HTTP 502. The stop may or may not have taken effect.
-> DSM, or a proxy in front of it, had a server error. Check the task before sending another stop; if it keeps happening, run 'mcp-synology check --config <your config file>' (with no config file, set SYNOLOGY_HOST and SYNOLOGY_HTTPS, and SYNOLOGY_PORT if it isn't DSM's default, to what the server has, and leave out --config). Call file_task with this handle to see whether the task is still running, or list the path to see what's left.
```

- stop: no record | status 500 | stop 502
  0.0 s; status, stop; no record
- stop: copy | status 500 | stop 502
  0.0 s; status, stop; no note
- stop: no record | status 502 | stop 502
  0.0 s; status, stop; no record
- stop: copy | status 502 | stop 502
  0.0 s; status, stop; no note

```text
A stop was sent for the copy of /s/a, but the status check before it got HTTP 500, so whether it stopped (or had already ended) isn't known. Don't send another stop before 2026-10-12 22:47:58 UTC: if it still shows as running after that, the stop can be sent again. Check when the user asks, or before doing anything that depends on the result.
```

- stop: copy | status 500 | stop ok
  0.0 s; status, stop; noted +0 s, None, counts None, unsettled, base None
- stop: copy | status 500 | stop ok, slowly
  14.0 s; status, stop; noted +0 s, None, counts None, unsettled, base None
- stop: copy | status 500 | stop expired, logged in
  0.0 s; status, stop, login, stop; noted +0 s, None, counts None, unsettled, base None

```text
A stop was sent for the copy of `copy:FileStation_17918443788CE649B9`, but the status check before it got HTTP 502, so whether it stopped (or had already ended) isn't known. Call file_task with this handle to see whether it's still running before sending another stop.
```

- stop: no record | status 502 | stop ok
  0.0 s; status, stop; no record
- stop: no record | status 502 | stop ok, slowly
  14.0 s; status, stop; no record
- stop: no record | status 502 | stop expired, logged in
  0.0 s; status, stop, login, stop; no record

```text
ERROR unavailable, retryable: Stop task failed for `copy:FileStation_17918443788CE649B9`: SYNO.FileStation.CopyMove/status: DSM answered HTTP 502. The stop wasn't accepted.
-> DSM, or a proxy in front of it, had a server error. Try again shortly; if it keeps happening, run 'mcp-synology check --config <your config file>' (with no config file, set SYNOLOGY_HOST and SYNOLOGY_HTTPS, and SYNOLOGY_PORT if it isn't DSM's default, to what the server has, and leave out --config). Call file_task with this handle to see whether the task is still running, or list the path to see what's left.
```

- stop: no record | status 502 | stop 401
  0.0 s; status, stop, status; no record
- stop: no record | status 502 | stop 599
  0.0 s; status, stop, status; no record
- stop: copy | status 502 | stop 401
  0.0 s; status, stop, status; no note
- stop: copy | status 502 | stop 599
  0.0 s; status, stop, status; no note
- stop: no record | status running | stop 599 | then 502
  0.0 s; status, stop, status; no record
- stop: copy | status running | stop 599 | then 502
  0.0 s; status, stop, status; no note
- stop: no record | status gone | stop 599 | then 502
  1.0 s; status, status, status, stop, status; no record
- stop: copy | status gone | stop 599 | then 502
  1.0 s; status, status, status, stop, status; no note
- stop: no record | status no answer | stop 599 | then 502
  15.0 s; status, stop, status; no record
- stop: copy | status no answer | stop 599 | then 502
  15.0 s; status, stop, status; no note
- stop: no record | status 502 | stop 599 | then 502
  0.0 s; status, stop, status; no record
- stop: copy | status 502 | stop 599 | then 502
  0.0 s; status, stop, status; no note

```text
A stop was sent for the copy of /s/a, but the status check before it got HTTP 502, so whether it stopped (or had already ended) isn't known. Don't send another stop before 2026-10-12 22:47:58 UTC: if it still shows as running after that, the stop can be sent again. Check when the user asks, or before doing anything that depends on the result.
```

- stop: copy | status 502 | stop ok
  0.0 s; status, stop; noted +0 s, None, counts None, unsettled, base None
- stop: copy | status 502 | stop ok, slowly
  14.0 s; status, stop; noted +0 s, None, counts None, unsettled, base None
- stop: copy | status 502 | stop expired, logged in
  0.0 s; status, stop, login, stop; noted +0 s, None, counts None, unsettled, base None

```text
A stop was sent and DSM was slow to answer it; the task ended meanwhile, so it may have stopped partway: check what's left.
Copy finished: 8 KiB processed.
List the path to see the details.
```

- stop: no record | status running | stop no answer | then finished
  15.0 s; status, stop, status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- stop: no record | status running | stop no answer | then finished, slowly
  29.5 s; status, stop, status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- stop: no record | status running | stop 504 | then finished
  0.0 s; status, stop, status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- stop: no record | status running | stop 504 | then finished, slowly
  14.5 s; status, stop, status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- stop: no record | status gone | stop no answer | then finished
  16.0 s; status, status, status, stop, status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- stop: no record | status gone | stop no answer | then finished, slowly
  30.5 s; status, status, status, stop, status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- stop: no record | status gone | stop 504 | then finished
  1.0 s; status, status, status, stop, status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- stop: no record | status gone | stop 504 | then finished, slowly
  15.5 s; status, status, status, stop, status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- stop: no record | status no answer | stop no answer | then finished
  30.0 s; status, stop, status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- stop: no record | status no answer | stop no answer | then finished, slowly
  44.5 s; status, stop, status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- stop: no record | status no answer | stop 504 | then finished
  15.0 s; status, stop, status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- stop: no record | status no answer | stop 504 | then finished, slowly
  29.5 s; status, stop, status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- stop: no record | status running, slowly | stop no answer | then finished
  29.5 s; status, stop, status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- stop: no record | status running, slowly | stop no answer | then finished, slowly
  44.0 s; status, stop, status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}

```text
A stop was sent and DSM was slow to answer it; the task ended meanwhile, so it may have stopped partway: check what's left.
Copy finished: 8 KiB processed.
DSM reported errors: task (DSM error 1002: Destination error during copy/move).
List the path to see the details.
```

- stop: no record | status running | stop no answer | then failed
  15.0 s; status, stop, status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "error": {"code": 1002, "errors": [{"code": 414, "path": "/s/a"}]}}
- stop: no record | status running | stop 504 | then failed
  0.0 s; status, stop, status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "error": {"code": 1002, "errors": [{"code": 414, "path": "/s/a"}]}}
- stop: no record | status gone | stop no answer | then failed
  16.0 s; status, status, status, stop, status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "error": {"code": 1002, "errors": [{"code": 414, "path": "/s/a"}]}}
- stop: no record | status gone | stop 504 | then failed
  1.0 s; status, status, status, stop, status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "error": {"code": 1002, "errors": [{"code": 414, "path": "/s/a"}]}}
- stop: no record | status no answer | stop no answer | then failed
  30.0 s; status, stop, status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "error": {"code": 1002, "errors": [{"code": 414, "path": "/s/a"}]}}
- stop: no record | status no answer | stop 504 | then failed
  15.0 s; status, stop, status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "error": {"code": 1002, "errors": [{"code": 414, "path": "/s/a"}]}}
- stop: no record | status running, slowly | stop no answer | then failed
  29.5 s; status, stop, status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "error": {"code": 1002, "errors": [{"code": 414, "path": "/s/a"}]}}

```text
A stop was sent and DSM was slow to answer it; the task ended meanwhile, so it may have stopped partway: check what's left.
Copy finished: 8 KiB processed.
DSM reported errors: /s/a (DSM error 900: Failed to delete).
List the path to see the details.
```

- stop: no record | status running | stop no answer | then delete failed
  15.0 s; status, stop, status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "errors": [{"code": 900, "path": "/s/a"}]}
- stop: no record | status running | stop 504 | then delete failed
  0.0 s; status, stop, status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "errors": [{"code": 900, "path": "/s/a"}]}
- stop: no record | status gone | stop no answer | then delete failed
  16.0 s; status, status, status, stop, status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "errors": [{"code": 900, "path": "/s/a"}]}
- stop: no record | status gone | stop 504 | then delete failed
  1.0 s; status, status, status, stop, status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "errors": [{"code": 900, "path": "/s/a"}]}
- stop: no record | status no answer | stop no answer | then delete failed
  30.0 s; status, stop, status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "errors": [{"code": 900, "path": "/s/a"}]}
- stop: no record | status no answer | stop 504 | then delete failed
  15.0 s; status, stop, status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "errors": [{"code": 900, "path": "/s/a"}]}
- stop: no record | status running, slowly | stop no answer | then delete failed
  29.5 s; status, stop, status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1, "errors": [{"code": 900, "path": "/s/a"}]}

```text
Stopped copy of `copy:FileStation_17918443788CE649B9`; it may be partly done. DSM was slow to answer the stop, but the task is gone. List the path to see what's left.
```

- stop: no record | status running | stop no answer | then gone
  16.0 s; status, stop, status, status, status; no record
- stop: no record | status running | stop no answer | then gone, slowly
  29.5 s; status, stop, status; no record
- stop: no record | status running | stop no answer | then gone in 9 s
  33.9 s; status, stop, status, status; no record
- stop: no record | status running | stop 504 | then gone
  1.0 s; status, stop, status, status, status; no record
- stop: no record | status running | stop 504 | then gone, slowly
  14.5 s; status, stop, status; no record
- stop: no record | status running | stop 504 | then gone in 9 s
  18.9 s; status, stop, status, status; no record
- stop: no record | status running, slowly | stop no answer | then gone
  30.5 s; status, stop, status, status, status; no record
- stop: no record | status running, slowly | stop no answer | then gone, slowly
  44.0 s; status, stop, status; no record

```text
A stop was sent for the copy of `copy:FileStation_17918443788CE649B9`, but DSM was slow to answer it and DSM didn't answer a status check either, so whether it stopped isn't known. Don't send another stop before 2026-10-12 22:47:58 UTC: if it still shows as running after that, the stop can be sent again. Check when the user asks, or before doing anything that depends on the result.
```

- stop: no record | status running | stop no answer | then finished, at the last moment
  30.0 s; status, stop, status; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: no record | status running | stop no answer | then no answer
  30.0 s; status, stop, status; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: no record | status running | stop no answer | then no connection
  15.0 s; status, stop, status; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: no record | status running | stop no answer | then dropped
  15.0 s; status, stop, status, status; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: no record | status running | stop no answer | then expired, login silent
  30.5 s; status, stop, status, login; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: no record | status running | stop 504 | then finished, at the last moment
  15.0 s; status, stop, status; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: no record | status running | stop 504 | then no answer
  15.0 s; status, stop, status; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: no record | status running | stop 504 | then no connection
  0.0 s; status, stop, status; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: no record | status running | stop 504 | then dropped
  0.0 s; status, stop, status, status; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: no record | status running | stop 504 | then expired, login silent
  15.5 s; status, stop, status, login; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None

```text
A stop was sent for the copy of `copy:FileStation_17918443788CE649B9`, but DSM was slow to answer it and DSM's answer to a status check couldn't be read, so whether it stopped isn't known. Don't send another stop before 2026-10-12 22:47:58 UTC: if it still shows as running after that, the stop can be sent again. Check when the user asks, or before doing anything that depends on the result.
```

- stop: no record | status running | stop no answer | then no data
  15.0 s; status, stop, status; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: no record | status running | stop no answer | then 500
  15.0 s; status, stop, status; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: no record | status running | stop no answer | then 502
  15.0 s; status, stop, status; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: no record | status running | stop no answer | then 403
  15.0 s; status, stop, status; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: no record | status running | stop no answer | then 414
  15.0 s; status, stop, status; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: no record | status running | stop no answer | then a page
  15.0 s; status, stop, status; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: no record | status running | stop no answer | then expired, login 502
  15.0 s; status, stop, status, login; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: no record | status running | stop 504 | then no data
  0.0 s; status, stop, status; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: no record | status running | stop 504 | then 500
  0.0 s; status, stop, status; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: no record | status running | stop 504 | then 502
  0.0 s; status, stop, status; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: no record | status running | stop 504 | then 403
  0.0 s; status, stop, status; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: no record | status running | stop 504 | then 414
  0.0 s; status, stop, status; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: no record | status running | stop 504 | then a page
  0.0 s; status, stop, status; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: no record | status running | stop 504 | then expired, login 502
  0.0 s; status, stop, status, login; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None

```text
A stop was sent for the copy of `copy:FileStation_17918443788CE649B9`, but DSM was slow to answer it and a status check got DSM error 105, so whether it stopped isn't known. Don't send another stop before 2026-10-12 22:47:58 UTC: if it still shows as running after that, the stop can be sent again. Check when the user asks, or before doing anything that depends on the result.
```

- stop: no record | status running | stop no answer | then 105
  15.0 s; status, stop, status; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: no record | status running | stop 504 | then 105
  0.0 s; status, stop, status; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None

```text
A stop was sent for the copy of `copy:FileStation_17918443788CE649B9`, but DSM was slow to answer it and a status check got DSM error 400, so whether it stopped isn't known. Don't send another stop before 2026-10-12 22:47:58 UTC: if it still shows as running after that, the stop can be sent again. Check when the user asks, or before doing anything that depends on the result.
```

- stop: no record | status running | stop no answer | then expired, login refused
  15.0 s; status, stop, status, login; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: no record | status running | stop 504 | then expired, login refused
  0.0 s; status, stop, status, login; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None

```text
A stop was sent and DSM was slow to answer it; the task ended meanwhile, so it may have stopped partway: check what's left.
[+] Copied 1 item(s) to /s/to/:
  a

Total size: 8 KiB
```

- stop: copy | status running | stop no answer | then finished
  15.0 s; status, stop, status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- stop: copy | status running | stop no answer | then finished, slowly
  29.5 s; status, stop, status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- stop: copy | status running | stop 504 | then finished
  0.0 s; status, stop, status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- stop: copy | status running | stop 504 | then finished, slowly
  14.5 s; status, stop, status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- stop: copy | status gone | stop no answer | then finished
  16.0 s; status, status, status, stop, status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- stop: copy | status gone | stop no answer | then finished, slowly
  30.5 s; status, status, status, stop, status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- stop: copy | status gone | stop 504 | then finished
  1.0 s; status, status, status, stop, status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- stop: copy | status gone | stop 504 | then finished, slowly
  15.5 s; status, status, status, stop, status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- stop: copy | status no answer | stop no answer | then finished
  30.0 s; status, stop, status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- stop: copy | status no answer | stop no answer | then finished, slowly
  44.5 s; status, stop, status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- stop: copy | status no answer | stop 504 | then finished
  15.0 s; status, stop, status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- stop: copy | status no answer | stop 504 | then finished, slowly
  29.5 s; status, stop, status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- stop: copy | status running, slowly | stop no answer | then finished
  29.5 s; status, stop, status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- stop: copy | status running, slowly | stop no answer | then finished, slowly
  44.0 s; status, stop, status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}

```text
Stopped copy of /s/a; it may be partly done. DSM was slow to answer the stop, but the task is gone. List the path to see what's left.
```

- stop: copy | status running | stop no answer | then gone
  16.0 s; status, stop, status, status, status; no note
- stop: copy | status running | stop no answer | then gone, slowly
  29.5 s; status, stop, status; no note
- stop: copy | status running | stop no answer | then gone in 9 s
  33.9 s; status, stop, status, status; no note
- stop: copy | status running | stop 504 | then gone
  1.0 s; status, stop, status, status, status; no note
- stop: copy | status running | stop 504 | then gone, slowly
  14.5 s; status, stop, status; no note
- stop: copy | status running | stop 504 | then gone in 9 s
  18.9 s; status, stop, status, status; no note
- stop: copy | status running, slowly | stop no answer | then gone
  30.5 s; status, stop, status, status, status; no note
- stop: copy | status running, slowly | stop no answer | then gone, slowly
  44.0 s; status, stop, status; no note
- stop: ended | status running | stop no answer | then gone
  16.0 s; status, stop, status, status, status; no note, ended {"finished": true, "processed_num": 2, "processed_size": 8192, "progress": 1}
- stop: stop noted | status running | stop no answer | then gone
  16.0 s; status, stop, status, status, status; no note
- stop: stop noted, unsettled | status running | stop no answer | then gone
  16.0 s; status, stop, status, status, status; no note
- stop: stop noted, no progress | status running | stop no answer | then gone
  16.0 s; status, stop, status, status, status; no note
- stop: stop noted, nothing done then | status running | stop no answer | then gone
  16.0 s; status, stop, status, status, status; no note
- stop: stop noted, baseline later | status running | stop no answer | then gone
  16.0 s; status, stop, status, status, status; no note
- stop: an ID without a time | status running | stop no answer | then gone
  16.0 s; status, stop, status, status, status; no note
- stop: stop noted, 6 min ago | status running | stop no answer | then gone
  16.0 s; status, stop, status, status, status; no note

```text
A stop was sent for the copy of /s/a, but DSM was slow to answer it and a status check got DSM error 105, so whether it stopped isn't known. Don't send another stop before 2026-10-12 22:47:58 UTC: if it still shows as running after that, the stop can be sent again. Check when the user asks, or before doing anything that depends on the result.
```

- stop: copy | status running | stop no answer | then 105
  15.0 s; status, stop, status; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: copy | status running | stop 504 | then 105
  0.0 s; status, stop, status; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None

```text
A stop was sent for the copy of /s/a, but DSM was slow to answer it and a status check got DSM error 400, so whether it stopped isn't known. Don't send another stop before 2026-10-12 22:47:58 UTC: if it still shows as running after that, the stop can be sent again. Check when the user asks, or before doing anything that depends on the result.
```

- stop: copy | status running | stop no answer | then expired, login refused
  15.0 s; status, stop, status, login; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: copy | status running | stop 504 | then expired, login refused
  0.0 s; status, stop, status, login; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None

```text
ERROR unavailable, not retryable: Stop task failed for `copy:FileStation_17918443788CE649B9`: SYNO.FileStation.CopyMove/status: DSM answered HTTP 403. The stop wasn't accepted.
-> Run 'mcp-synology check --config <your config file>' (with no config file, set SYNOLOGY_HOST and SYNOLOGY_HTTPS, and SYNOLOGY_PORT if it isn't DSM's default, to what the server has, and leave out --config) to verify the host, port and https settings. Call file_task with this handle to see whether the task is still running, or list the path to see what's left.
```

- stop: no record | status running | stop 599 | then 403
  0.0 s; status, stop, status; no record
- stop: copy | status running | stop 599 | then 403
  0.0 s; status, stop, status; no note
- stop: no record | status gone | stop 599 | then 403
  1.0 s; status, status, status, stop, status; no record
- stop: copy | status gone | stop 599 | then 403
  1.0 s; status, status, status, stop, status; no note
- stop: no record | status no answer | stop 599 | then 403
  15.0 s; status, stop, status; no record
- stop: copy | status no answer | stop 599 | then 403
  15.0 s; status, stop, status; no note
- stop: no record | status 502 | stop 599 | then 403
  0.0 s; status, stop, status; no record
- stop: copy | status 502 | stop 599 | then 403
  0.0 s; status, stop, status; no note

```text
ERROR unavailable, not retryable: Stop task failed for `copy:FileStation_17918443788CE649B9`: SYNO.FileStation.CopyMove/status: DSM rejected the request with HTTP 414 (Request-URI Too Large). The stop wasn't accepted.
-> Something in front of the NAS (a reverse proxy) refused this short request: check its URL length limit. Call file_task with this handle to see whether the task is still running, or list the path to see what's left.
```

- stop: no record | status running | stop 599 | then 414
  0.0 s; status, stop, status; no record
- stop: copy | status running | stop 599 | then 414
  0.0 s; status, stop, status; no note
- stop: no record | status gone | stop 599 | then 414
  1.0 s; status, status, status, stop, status; no record
- stop: copy | status gone | stop 599 | then 414
  1.0 s; status, status, status, stop, status; no note
- stop: no record | status no answer | stop 599 | then 414
  15.0 s; status, stop, status; no record
- stop: copy | status no answer | stop 599 | then 414
  15.0 s; status, stop, status; no note
- stop: no record | status 502 | stop 599 | then 414
  0.0 s; status, stop, status; no record
- stop: copy | status 502 | stop 599 | then 414
  0.0 s; status, stop, status; no note

```text
ERROR unavailable, retryable: Stop task failed for `copy:FileStation_17918443788CE649B9`: SYNO.FileStation.CopyMove/status: the answer wasn't a DSM reply (Content-Type text/html). The stop wasn't accepted.
-> A reverse proxy or captive portal in front of the NAS may be answering instead of DSM (a login page, say). Try again shortly; if it keeps happening, check what's in front of the NAS, and run 'mcp-synology check --config <your config file>' (with no config file, set SYNOLOGY_HOST and SYNOLOGY_HTTPS, and SYNOLOGY_PORT if it isn't DSM's default, to what the server has, and leave out --config). Call file_task with this handle to see whether the task is still running, or list the path to see what's left.
```

- stop: no record | status running | stop 599 | then a page
  0.0 s; status, stop, status; no record
- stop: copy | status running | stop 599 | then a page
  0.0 s; status, stop, status; no note
- stop: no record | status gone | stop 599 | then a page
  1.0 s; status, status, status, stop, status; no record
- stop: copy | status gone | stop 599 | then a page
  1.0 s; status, status, status, stop, status; no note
- stop: no record | status no answer | stop 599 | then a page
  15.0 s; status, stop, status; no record
- stop: copy | status no answer | stop 599 | then a page
  15.0 s; status, stop, status; no note
- stop: no record | status 502 | stop 599 | then a page
  0.0 s; status, stop, status; no record
- stop: copy | status 502 | stop 599 | then a page
  0.0 s; status, stop, status; no note

```text
ERROR unavailable, retryable: Stop task failed for `copy:FileStation_17918443788CE649B9`: SYNO.API.Auth/login: DSM answered HTTP 502. The stop wasn't accepted.
-> Call file_task with this handle to see whether the task is still running, or list the path to see what's left.
```

- stop: no record | status running | stop 599 | then expired, login 502
  0.0 s; status, stop, status, login; no record
- stop: copy | status running | stop 599 | then expired, login 502
  0.0 s; status, stop, status, login; no note
- stop: no record | status gone | stop 599 | then expired, login 502
  1.0 s; status, status, status, stop, status, login; no record
- stop: copy | status gone | stop 599 | then expired, login 502
  1.0 s; status, status, status, stop, status, login; no note
- stop: no record | status no answer | stop 599 | then expired, login 502
  15.0 s; status, stop, status, login; no record
- stop: copy | status no answer | stop 599 | then expired, login 502
  15.0 s; status, stop, status, login; no note
- stop: no record | status 502 | stop 599 | then expired, login 502
  0.0 s; status, stop, status, login; no record
- stop: copy | status 502 | stop 599 | then expired, login 502
  0.0 s; status, stop, status, login; no note

```text
ERROR timeout, retryable: Stop task failed: DSM couldn't be reached for the status request for `copy:FileStation_17918443788CE649B9` (ConnectTimeout: logging in again took over 15.5 s). The stop wasn't accepted.
-> Call file_task with this handle to see whether the task is still running, or list the path to see what's left.
```

- stop: no record | status running | stop 599 | then expired, login silent
  15.5 s; status, stop, status, login; no record
- stop: copy | status running | stop 599 | then expired, login silent
  15.5 s; status, stop, status, login; no note
- stop: no record | status gone | stop 599 | then expired, login silent
  16.5 s; status, status, status, stop, status, login; no record
- stop: copy | status gone | stop 599 | then expired, login silent
  16.5 s; status, status, status, stop, status, login; no note
- stop: no record | status no answer | stop 599 | then expired, login silent
  30.5 s; status, stop, status, login; no record
- stop: copy | status no answer | stop 599 | then expired, login silent
  30.5 s; status, stop, status, login; no note
- stop: no record | status 502 | stop 599 | then expired, login silent
  15.5 s; status, stop, status, login; no record
- stop: copy | status 502 | stop 599 | then expired, login silent
  15.5 s; status, stop, status, login; no note

```text
A stop was sent for the copy of `copy:FileStation_17918443788CE649B9`, but DSM hasn't confirmed it yet: the task still shows as running (1 of 8,192 items, 50%). DSM can be slow to confirm a stop that already took effect. Don't send another stop before 2026-10-12 22:47:59 UTC: if it still shows as running after that, the stop can be sent again. Check when the user asks, or before doing anything that depends on the result.
```

- stop: no record | status gone | stop no answer | then running
  16.0 s; status, status, status, stop, status; noted +1 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- stop: no record | status gone | stop no answer | then gone once, then slowly running
  35.5 s; status, status, status, stop, status, status; noted +1 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- stop: no record | status gone | stop no answer | then running, slowly
  30.5 s; status, status, status, stop, status; noted +1 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- stop: no record | status gone | stop no answer | then expired, logged in
  16.0 s; status, status, status, stop, status, login, status; noted +1 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- stop: no record | status gone | stop 504 | then running
  1.0 s; status, status, status, stop, status; noted +1 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- stop: no record | status gone | stop 504 | then gone once, then slowly running
  20.5 s; status, status, status, stop, status, status; noted +1 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- stop: no record | status gone | stop 504 | then running, slowly
  15.5 s; status, status, status, stop, status; noted +1 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- stop: no record | status gone | stop 504 | then expired, logged in
  1.0 s; status, status, status, stop, status, login, status; noted +1 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None

```text
A stop was sent for the copy of `copy:FileStation_17918443788CE649B9`, but DSM hasn't confirmed it yet: the task still shows as running (0 of 8,192 items, 0%). DSM can be slow to confirm a stop that already took effect. Don't send another stop before 2026-10-12 22:47:59 UTC: if it still shows as running after that, the stop can be sent again. Check when the user asks, or before doing anything that depends on the result.
```

- stop: no record | status gone | stop no answer | then running, nothing done yet
  16.0 s; status, status, status, stop, status; noted +1 s, 0 of 8,192 items, 0%, counts (0, 0), settled, base None
- stop: no record | status gone | stop 504 | then running, nothing done yet
  1.0 s; status, status, status, stop, status; noted +1 s, 0 of 8,192 items, 0%, counts (0, 0), settled, base None

```text
A stop was sent for the copy of `copy:FileStation_17918443788CE649B9`, but DSM hasn't confirmed it yet: the task still shows as running (1 of 8,192 items, 75%). DSM can be slow to confirm a stop that already took effect. Don't send another stop before 2026-10-12 22:47:59 UTC: if it still shows as running after that, the stop can be sent again. Check when the user asks, or before doing anything that depends on the result.
```

- stop: no record | status gone | stop no answer | then moved
  16.0 s; status, status, status, stop, status; noted +1 s, 1 of 8,192 items, 75%, counts (1, 6144), settled, base None
- stop: no record | status gone | stop 504 | then moved
  1.0 s; status, status, status, stop, status; noted +1 s, 1 of 8,192 items, 75%, counts (1, 6144), settled, base None

```text
A stop was sent for the copy of `copy:FileStation_17918443788CE649B9`, but DSM was slow to answer it and a status check got DSM error 105, so whether it stopped isn't known. Call file_task with this handle to see whether it's still running before sending another stop.
```

- stop: no record | status gone | stop no answer | then 105
  16.0 s; status, status, status, stop, status; no record
- stop: no record | status gone | stop 504 | then 105
  1.0 s; status, status, status, stop, status; no record
- stop: no record | status no answer | stop no answer | then 105
  30.0 s; status, stop, status; no record
- stop: no record | status no answer | stop 504 | then 105
  15.0 s; status, stop, status; no record

```text
A stop was sent for the copy of `copy:FileStation_17918443788CE649B9`, but DSM was slow to answer it and a status check got DSM error 400, so whether it stopped isn't known. Call file_task with this handle to see whether it's still running before sending another stop.
```

- stop: no record | status gone | stop no answer | then expired, login refused
  16.0 s; status, status, status, stop, status, login; no record
- stop: no record | status gone | stop 504 | then expired, login refused
  1.0 s; status, status, status, stop, status, login; no record
- stop: no record | status no answer | stop no answer | then expired, login refused
  30.0 s; status, stop, status, login; no record
- stop: no record | status no answer | stop 504 | then expired, login refused
  15.0 s; status, stop, status, login; no record

```text
A stop was sent for the copy of /s/a, but DSM hasn't confirmed it yet: the task still shows as running (1 of 8,192 items, 50%). DSM can be slow to confirm a stop that already took effect. Don't send another stop before 2026-10-12 22:47:59 UTC: if it still shows as running after that, the stop can be sent again. Check when the user asks, or before doing anything that depends on the result.
```

- stop: copy | status gone | stop no answer | then running
  16.0 s; status, status, status, stop, status; noted +1 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- stop: copy | status gone | stop no answer | then gone once, then slowly running
  35.5 s; status, status, status, stop, status, status; noted +1 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- stop: copy | status gone | stop no answer | then running, slowly
  30.5 s; status, status, status, stop, status; noted +1 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- stop: copy | status gone | stop no answer | then expired, logged in
  16.0 s; status, status, status, stop, status, login, status; noted +1 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- stop: copy | status gone | stop 504 | then running
  1.0 s; status, status, status, stop, status; noted +1 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- stop: copy | status gone | stop 504 | then gone once, then slowly running
  20.5 s; status, status, status, stop, status, status; noted +1 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- stop: copy | status gone | stop 504 | then running, slowly
  15.5 s; status, status, status, stop, status; noted +1 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- stop: copy | status gone | stop 504 | then expired, logged in
  1.0 s; status, status, status, stop, status, login, status; noted +1 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None

```text
A stop was sent for the copy of /s/a, but DSM hasn't confirmed it yet: the task still shows as running (0 of 8,192 items, 0%). DSM can be slow to confirm a stop that already took effect. Don't send another stop before 2026-10-12 22:47:59 UTC: if it still shows as running after that, the stop can be sent again. Check when the user asks, or before doing anything that depends on the result.
```

- stop: copy | status gone | stop no answer | then running, nothing done yet
  16.0 s; status, status, status, stop, status; noted +1 s, 0 of 8,192 items, 0%, counts (0, 0), settled, base None
- stop: copy | status gone | stop 504 | then running, nothing done yet
  1.0 s; status, status, status, stop, status; noted +1 s, 0 of 8,192 items, 0%, counts (0, 0), settled, base None

```text
A stop was sent for the copy of /s/a, but DSM hasn't confirmed it yet: the task still shows as running (1 of 8,192 items, 75%). DSM can be slow to confirm a stop that already took effect. Don't send another stop before 2026-10-12 22:47:59 UTC: if it still shows as running after that, the stop can be sent again. Check when the user asks, or before doing anything that depends on the result.
```

- stop: copy | status gone | stop no answer | then moved
  16.0 s; status, status, status, stop, status; noted +1 s, 1 of 8,192 items, 75%, counts (1, 6144), settled, base None
- stop: copy | status gone | stop 504 | then moved
  1.0 s; status, status, status, stop, status; noted +1 s, 1 of 8,192 items, 75%, counts (1, 6144), settled, base None

```text
A stop was sent for the copy of /s/a, but DSM was slow to answer it and DSM didn't answer a status check either, so whether it stopped isn't known. Don't send another stop before 2026-10-12 22:47:59 UTC: if it still shows as running after that, the stop can be sent again. Check when the user asks, or before doing anything that depends on the result.
```

- stop: copy | status gone | stop no answer | then finished, at the last moment
  31.0 s; status, status, status, stop, status; noted +1 s, None, counts None, unsettled, base None
- stop: copy | status gone | stop no answer | then no answer
  31.0 s; status, status, status, stop, status; noted +1 s, None, counts None, unsettled, base None
- stop: copy | status gone | stop no answer | then no connection
  16.0 s; status, status, status, stop, status; noted +1 s, None, counts None, unsettled, base None
- stop: copy | status gone | stop no answer | then dropped
  16.0 s; status, status, status, stop, status, status; noted +1 s, None, counts None, unsettled, base None
- stop: copy | status gone | stop no answer | then expired, login silent
  31.5 s; status, status, status, stop, status, login; noted +1 s, None, counts None, unsettled, base None
- stop: copy | status gone | stop 504 | then finished, at the last moment
  16.0 s; status, status, status, stop, status; noted +1 s, None, counts None, unsettled, base None
- stop: copy | status gone | stop 504 | then no answer
  16.0 s; status, status, status, stop, status; noted +1 s, None, counts None, unsettled, base None
- stop: copy | status gone | stop 504 | then no connection
  1.0 s; status, status, status, stop, status; noted +1 s, None, counts None, unsettled, base None
- stop: copy | status gone | stop 504 | then dropped
  1.0 s; status, status, status, stop, status, status; noted +1 s, None, counts None, unsettled, base None
- stop: copy | status gone | stop 504 | then expired, login silent
  16.5 s; status, status, status, stop, status, login; noted +1 s, None, counts None, unsettled, base None

```text
A stop was sent for the copy of /s/a, but DSM was slow to answer it and DSM's answer to a status check couldn't be read, so whether it stopped isn't known. Don't send another stop before 2026-10-12 22:47:59 UTC: if it still shows as running after that, the stop can be sent again. Check when the user asks, or before doing anything that depends on the result.
```

- stop: copy | status gone | stop no answer | then no data
  16.0 s; status, status, status, stop, status; noted +1 s, None, counts None, unsettled, base None
- stop: copy | status gone | stop no answer | then 500
  16.0 s; status, status, status, stop, status; noted +1 s, None, counts None, unsettled, base None
- stop: copy | status gone | stop no answer | then 502
  16.0 s; status, status, status, stop, status; noted +1 s, None, counts None, unsettled, base None
- stop: copy | status gone | stop no answer | then 403
  16.0 s; status, status, status, stop, status; noted +1 s, None, counts None, unsettled, base None
- stop: copy | status gone | stop no answer | then 414
  16.0 s; status, status, status, stop, status; noted +1 s, None, counts None, unsettled, base None
- stop: copy | status gone | stop no answer | then a page
  16.0 s; status, status, status, stop, status; noted +1 s, None, counts None, unsettled, base None
- stop: copy | status gone | stop no answer | then expired, login 502
  16.0 s; status, status, status, stop, status, login; noted +1 s, None, counts None, unsettled, base None
- stop: copy | status gone | stop 504 | then no data
  1.0 s; status, status, status, stop, status; noted +1 s, None, counts None, unsettled, base None
- stop: copy | status gone | stop 504 | then 500
  1.0 s; status, status, status, stop, status; noted +1 s, None, counts None, unsettled, base None
- stop: copy | status gone | stop 504 | then 502
  1.0 s; status, status, status, stop, status; noted +1 s, None, counts None, unsettled, base None
- stop: copy | status gone | stop 504 | then 403
  1.0 s; status, status, status, stop, status; noted +1 s, None, counts None, unsettled, base None
- stop: copy | status gone | stop 504 | then 414
  1.0 s; status, status, status, stop, status; noted +1 s, None, counts None, unsettled, base None
- stop: copy | status gone | stop 504 | then a page
  1.0 s; status, status, status, stop, status; noted +1 s, None, counts None, unsettled, base None
- stop: copy | status gone | stop 504 | then expired, login 502
  1.0 s; status, status, status, stop, status, login; noted +1 s, None, counts None, unsettled, base None

```text
A stop was sent for the copy of /s/a, but DSM was slow to answer it and a status check got DSM error 105, so whether it stopped isn't known. Don't send another stop before 2026-10-12 22:47:59 UTC: if it still shows as running after that, the stop can be sent again. Check when the user asks, or before doing anything that depends on the result.
```

- stop: copy | status gone | stop no answer | then 105
  16.0 s; status, status, status, stop, status; noted +1 s, None, counts None, unsettled, base None
- stop: copy | status gone | stop 504 | then 105
  1.0 s; status, status, status, stop, status; noted +1 s, None, counts None, unsettled, base None

```text
A stop was sent for the copy of /s/a, but DSM was slow to answer it and a status check got DSM error 400, so whether it stopped isn't known. Don't send another stop before 2026-10-12 22:47:59 UTC: if it still shows as running after that, the stop can be sent again. Check when the user asks, or before doing anything that depends on the result.
```

- stop: copy | status gone | stop no answer | then expired, login refused
  16.0 s; status, status, status, stop, status, login; noted +1 s, None, counts None, unsettled, base None
- stop: copy | status gone | stop 504 | then expired, login refused
  1.0 s; status, status, status, stop, status, login; noted +1 s, None, counts None, unsettled, base None

```text
A stop was sent for the copy of `copy:FileStation_17918443788CE649B9`, but DSM hasn't confirmed it yet: the task still shows as running (1 of 8,192 items, 50%). DSM can be slow to confirm a stop that already took effect. Don't send another stop before 2026-10-12 22:48:13 UTC: if it still shows as running after that, the stop can be sent again. Check when the user asks, or before doing anything that depends on the result.
```

- stop: no record | status no answer | stop no answer | then running
  30.0 s; status, stop, status; noted +15 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- stop: no record | status no answer | stop no answer | then running, slowly
  44.5 s; status, stop, status; noted +15 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- stop: no record | status no answer | stop no answer | then expired, logged in
  30.0 s; status, stop, status, login, status; noted +15 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- stop: no record | status no answer | stop 504 | then running
  15.0 s; status, stop, status; noted +15 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- stop: no record | status no answer | stop 504 | then gone once, then slowly running
  34.5 s; status, stop, status, status; noted +15 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- stop: no record | status no answer | stop 504 | then running, slowly
  29.5 s; status, stop, status; noted +15 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- stop: no record | status no answer | stop 504 | then expired, logged in
  15.0 s; status, stop, status, login, status; noted +15 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None

```text
A stop was sent for the copy of `copy:FileStation_17918443788CE649B9`, but DSM hasn't confirmed it yet: the task still shows as running (0 of 8,192 items, 0%). DSM can be slow to confirm a stop that already took effect. Don't send another stop before 2026-10-12 22:48:13 UTC: if it still shows as running after that, the stop can be sent again. Check when the user asks, or before doing anything that depends on the result.
```

- stop: no record | status no answer | stop no answer | then running, nothing done yet
  30.0 s; status, stop, status; noted +15 s, 0 of 8,192 items, 0%, counts (0, 0), settled, base None
- stop: no record | status no answer | stop 504 | then running, nothing done yet
  15.0 s; status, stop, status; noted +15 s, 0 of 8,192 items, 0%, counts (0, 0), settled, base None

```text
A stop was sent for the copy of `copy:FileStation_17918443788CE649B9`, but DSM hasn't confirmed it yet: the task still shows as running (1 of 8,192 items, 75%). DSM can be slow to confirm a stop that already took effect. Don't send another stop before 2026-10-12 22:48:13 UTC: if it still shows as running after that, the stop can be sent again. Check when the user asks, or before doing anything that depends on the result.
```

- stop: no record | status no answer | stop no answer | then moved
  30.0 s; status, stop, status; noted +15 s, 1 of 8,192 items, 75%, counts (1, 6144), settled, base None
- stop: no record | status no answer | stop 504 | then moved
  15.0 s; status, stop, status; noted +15 s, 1 of 8,192 items, 75%, counts (1, 6144), settled, base None

```text
A stop was sent for the copy of /s/a, but DSM hasn't confirmed it yet: the task still shows as running (1 of 8,192 items, 50%). DSM can be slow to confirm a stop that already took effect. Don't send another stop before 2026-10-12 22:48:13 UTC: if it still shows as running after that, the stop can be sent again. Check when the user asks, or before doing anything that depends on the result.
```

- stop: copy | status no answer | stop no answer | then running
  30.0 s; status, stop, status; noted +15 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- stop: copy | status no answer | stop no answer | then running, slowly
  44.5 s; status, stop, status; noted +15 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- stop: copy | status no answer | stop no answer | then expired, logged in
  30.0 s; status, stop, status, login, status; noted +15 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- stop: copy | status no answer | stop 504 | then running
  15.0 s; status, stop, status; noted +15 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- stop: copy | status no answer | stop 504 | then gone once, then slowly running
  34.5 s; status, stop, status, status; noted +15 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- stop: copy | status no answer | stop 504 | then running, slowly
  29.5 s; status, stop, status; noted +15 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- stop: copy | status no answer | stop 504 | then expired, logged in
  15.0 s; status, stop, status, login, status; noted +15 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None

```text
A stop was sent for the copy of /s/a, but DSM hasn't confirmed it yet: the task still shows as running (0 of 8,192 items, 0%). DSM can be slow to confirm a stop that already took effect. Don't send another stop before 2026-10-12 22:48:13 UTC: if it still shows as running after that, the stop can be sent again. Check when the user asks, or before doing anything that depends on the result.
```

- stop: copy | status no answer | stop no answer | then running, nothing done yet
  30.0 s; status, stop, status; noted +15 s, 0 of 8,192 items, 0%, counts (0, 0), settled, base None
- stop: copy | status no answer | stop 504 | then running, nothing done yet
  15.0 s; status, stop, status; noted +15 s, 0 of 8,192 items, 0%, counts (0, 0), settled, base None

```text
A stop was sent for the copy of /s/a, but DSM hasn't confirmed it yet: the task still shows as running (1 of 8,192 items, 75%). DSM can be slow to confirm a stop that already took effect. Don't send another stop before 2026-10-12 22:48:13 UTC: if it still shows as running after that, the stop can be sent again. Check when the user asks, or before doing anything that depends on the result.
```

- stop: copy | status no answer | stop no answer | then moved
  30.0 s; status, stop, status; noted +15 s, 1 of 8,192 items, 75%, counts (1, 6144), settled, base None
- stop: copy | status no answer | stop 504 | then moved
  15.0 s; status, stop, status; noted +15 s, 1 of 8,192 items, 75%, counts (1, 6144), settled, base None

```text
A stop was sent for the copy of /s/a, but DSM was slow to answer it and DSM's answer to a status check couldn't be read, so whether it stopped isn't known. Don't send another stop before 2026-10-12 22:48:13 UTC: if it still shows as running after that, the stop can be sent again. Check when the user asks, or before doing anything that depends on the result.
```

- stop: copy | status no answer | stop no answer | then no data
  30.0 s; status, stop, status; noted +15 s, None, counts None, unsettled, base None
- stop: copy | status no answer | stop no answer | then 500
  30.0 s; status, stop, status; noted +15 s, None, counts None, unsettled, base None
- stop: copy | status no answer | stop no answer | then 502
  30.0 s; status, stop, status; noted +15 s, None, counts None, unsettled, base None
- stop: copy | status no answer | stop no answer | then 403
  30.0 s; status, stop, status; noted +15 s, None, counts None, unsettled, base None
- stop: copy | status no answer | stop no answer | then 414
  30.0 s; status, stop, status; noted +15 s, None, counts None, unsettled, base None
- stop: copy | status no answer | stop no answer | then a page
  30.0 s; status, stop, status; noted +15 s, None, counts None, unsettled, base None
- stop: copy | status no answer | stop no answer | then expired, login 502
  30.0 s; status, stop, status, login; noted +15 s, None, counts None, unsettled, base None
- stop: copy | status no answer | stop 504 | then no data
  15.0 s; status, stop, status; noted +15 s, None, counts None, unsettled, base None
- stop: copy | status no answer | stop 504 | then 500
  15.0 s; status, stop, status; noted +15 s, None, counts None, unsettled, base None
- stop: copy | status no answer | stop 504 | then 502
  15.0 s; status, stop, status; noted +15 s, None, counts None, unsettled, base None
- stop: copy | status no answer | stop 504 | then 403
  15.0 s; status, stop, status; noted +15 s, None, counts None, unsettled, base None
- stop: copy | status no answer | stop 504 | then 414
  15.0 s; status, stop, status; noted +15 s, None, counts None, unsettled, base None
- stop: copy | status no answer | stop 504 | then a page
  15.0 s; status, stop, status; noted +15 s, None, counts None, unsettled, base None
- stop: copy | status no answer | stop 504 | then expired, login 502
  15.0 s; status, stop, status, login; noted +15 s, None, counts None, unsettled, base None

```text
A stop was sent for the copy of /s/a, but DSM was slow to answer it and a status check got DSM error 105, so whether it stopped isn't known. Don't send another stop before 2026-10-12 22:48:13 UTC: if it still shows as running after that, the stop can be sent again. Check when the user asks, or before doing anything that depends on the result.
```

- stop: copy | status no answer | stop no answer | then 105
  30.0 s; status, stop, status; noted +15 s, None, counts None, unsettled, base None
- stop: copy | status no answer | stop 504 | then 105
  15.0 s; status, stop, status; noted +15 s, None, counts None, unsettled, base None

```text
A stop was sent for the copy of /s/a, but DSM was slow to answer it and a status check got DSM error 400, so whether it stopped isn't known. Don't send another stop before 2026-10-12 22:48:13 UTC: if it still shows as running after that, the stop can be sent again. Check when the user asks, or before doing anything that depends on the result.
```

- stop: copy | status no answer | stop no answer | then expired, login refused
  30.0 s; status, stop, status, login; noted +15 s, None, counts None, unsettled, base None
- stop: copy | status no answer | stop 504 | then expired, login refused
  15.0 s; status, stop, status, login; noted +15 s, None, counts None, unsettled, base None

```text
A stop was sent for the copy of `copy:FileStation_17918443788CE649B9`, but DSM hasn't confirmed it yet: the task still shows as running (0 of 8,192 items, 0%). DSM can be slow to confirm a stop that already took effect. Don't send another stop before 2026-10-12 22:48:12 UTC: if it still shows as running after that, the stop can be sent again. Check when the user asks, or before doing anything that depends on the result.
```

- stop: no record | status running, slowly | stop no answer | then running, nothing done yet
  29.5 s; status, stop, status; noted +14 s, 0 of 8,192 items, 0%, counts (0, 0), settled, base None

```text
A stop was sent for the copy of `copy:FileStation_17918443788CE649B9`, but DSM hasn't confirmed it yet: the task still shows as running (1 of 8,192 items, 75%). DSM can be slow to confirm a stop that already took effect. Don't send another stop before 2026-10-12 22:48:12 UTC: if it still shows as running after that, the stop can be sent again. Check when the user asks, or before doing anything that depends on the result.
```

- stop: no record | status running, slowly | stop no answer | then moved
  29.5 s; status, stop, status; noted +14 s, 1 of 8,192 items, 75%, counts (1, 6144), settled, base None

```text
A stop was sent for the copy of `copy:FileStation_17918443788CE649B9`, but DSM was slow to answer it and DSM didn't answer a status check either, so whether it stopped isn't known. Don't send another stop before 2026-10-12 22:48:12 UTC: if it still shows as running after that, the stop can be sent again. Check when the user asks, or before doing anything that depends on the result.
```

- stop: no record | status running, slowly | stop no answer | then gone in 9 s
  45.0 s; status, stop, status, status; noted +14 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: no record | status running, slowly | stop no answer | then gone once, then slowly running
  45.0 s; status, stop, status, status; noted +14 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: no record | status running, slowly | stop no answer | then finished, at the last moment
  44.5 s; status, stop, status; noted +14 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: no record | status running, slowly | stop no answer | then no answer
  44.5 s; status, stop, status; noted +14 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: no record | status running, slowly | stop no answer | then no connection
  29.5 s; status, stop, status; noted +14 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: no record | status running, slowly | stop no answer | then dropped
  29.5 s; status, stop, status, status; noted +14 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: no record | status running, slowly | stop no answer | then expired, login silent
  45.0 s; status, stop, status, login; noted +14 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None

```text
A stop was sent for the copy of `copy:FileStation_17918443788CE649B9`, but DSM was slow to answer it and DSM's answer to a status check couldn't be read, so whether it stopped isn't known. Don't send another stop before 2026-10-12 22:48:12 UTC: if it still shows as running after that, the stop can be sent again. Check when the user asks, or before doing anything that depends on the result.
```

- stop: no record | status running, slowly | stop no answer | then no data
  29.5 s; status, stop, status; noted +14 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: no record | status running, slowly | stop no answer | then 500
  29.5 s; status, stop, status; noted +14 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: no record | status running, slowly | stop no answer | then 502
  29.5 s; status, stop, status; noted +14 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: no record | status running, slowly | stop no answer | then 403
  29.5 s; status, stop, status; noted +14 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: no record | status running, slowly | stop no answer | then 414
  29.5 s; status, stop, status; noted +14 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: no record | status running, slowly | stop no answer | then a page
  29.5 s; status, stop, status; noted +14 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: no record | status running, slowly | stop no answer | then expired, login 502
  29.5 s; status, stop, status, login; noted +14 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None

```text
A stop was sent for the copy of `copy:FileStation_17918443788CE649B9`, but DSM was slow to answer it and a status check got DSM error 105, so whether it stopped isn't known. Don't send another stop before 2026-10-12 22:48:12 UTC: if it still shows as running after that, the stop can be sent again. Check when the user asks, or before doing anything that depends on the result.
```

- stop: no record | status running, slowly | stop no answer | then 105
  29.5 s; status, stop, status; noted +14 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None

```text
A stop was sent for the copy of `copy:FileStation_17918443788CE649B9`, but DSM was slow to answer it and a status check got DSM error 400, so whether it stopped isn't known. Don't send another stop before 2026-10-12 22:48:12 UTC: if it still shows as running after that, the stop can be sent again. Check when the user asks, or before doing anything that depends on the result.
```

- stop: no record | status running, slowly | stop no answer | then expired, login refused
  29.5 s; status, stop, status, login; noted +14 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None

```text
A stop was sent for the copy of `copy:FileStation_17918443788CE649B9`, but DSM was slow to answer it; a status check then got DSM's answer that it has no such task, which can pass, and there was no time to check again, so whether it stopped isn't known. Don't send another stop before 2026-10-12 22:48:17 UTC: if it still shows as running after that, the stop can be sent again. Check when the user asks, or before doing anything that depends on the result.
```

- stop: no record | status gone once, then slowly running | stop no answer | then gone in 9 s
  43.7 s; status, status, stop, status; noted +20 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None

```text
A stop was sent for the copy of /s/a, but DSM hasn't confirmed it yet: the task still shows as running (0 of 8,192 items, 0%). DSM can be slow to confirm a stop that already took effect. Don't send another stop before 2026-10-12 22:48:12 UTC: if it still shows as running after that, the stop can be sent again. Check when the user asks, or before doing anything that depends on the result.
```

- stop: copy | status running, slowly | stop no answer | then running, nothing done yet
  29.5 s; status, stop, status; noted +14 s, 0 of 8,192 items, 0%, counts (0, 0), settled, base None

```text
A stop was sent for the copy of /s/a, but DSM hasn't confirmed it yet: the task still shows as running (1 of 8,192 items, 75%). DSM can be slow to confirm a stop that already took effect. Don't send another stop before 2026-10-12 22:48:12 UTC: if it still shows as running after that, the stop can be sent again. Check when the user asks, or before doing anything that depends on the result.
```

- stop: copy | status running, slowly | stop no answer | then moved
  29.5 s; status, stop, status; noted +14 s, 1 of 8,192 items, 75%, counts (1, 6144), settled, base None

```text
A stop was sent for the copy of /s/a, but DSM was slow to answer it and DSM didn't answer a status check either, so whether it stopped isn't known. Don't send another stop before 2026-10-12 22:48:12 UTC: if it still shows as running after that, the stop can be sent again. Check when the user asks, or before doing anything that depends on the result.
```

- stop: copy | status running, slowly | stop no answer | then gone in 9 s
  45.0 s; status, stop, status, status; noted +14 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: copy | status running, slowly | stop no answer | then gone once, then slowly running
  45.0 s; status, stop, status, status; noted +14 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: copy | status running, slowly | stop no answer | then finished, at the last moment
  44.5 s; status, stop, status; noted +14 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: copy | status running, slowly | stop no answer | then no answer
  44.5 s; status, stop, status; noted +14 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: copy | status running, slowly | stop no answer | then no connection
  29.5 s; status, stop, status; noted +14 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: copy | status running, slowly | stop no answer | then dropped
  29.5 s; status, stop, status, status; noted +14 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: copy | status running, slowly | stop no answer | then expired, login silent
  45.0 s; status, stop, status, login; noted +14 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None

```text
A stop was sent for the copy of /s/a, but DSM was slow to answer it and DSM's answer to a status check couldn't be read, so whether it stopped isn't known. Don't send another stop before 2026-10-12 22:48:12 UTC: if it still shows as running after that, the stop can be sent again. Check when the user asks, or before doing anything that depends on the result.
```

- stop: copy | status running, slowly | stop no answer | then no data
  29.5 s; status, stop, status; noted +14 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: copy | status running, slowly | stop no answer | then 500
  29.5 s; status, stop, status; noted +14 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: copy | status running, slowly | stop no answer | then 502
  29.5 s; status, stop, status; noted +14 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: copy | status running, slowly | stop no answer | then 403
  29.5 s; status, stop, status; noted +14 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: copy | status running, slowly | stop no answer | then 414
  29.5 s; status, stop, status; noted +14 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: copy | status running, slowly | stop no answer | then a page
  29.5 s; status, stop, status; noted +14 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None
- stop: copy | status running, slowly | stop no answer | then expired, login 502
  29.5 s; status, stop, status, login; noted +14 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None

```text
A stop was sent for the copy of /s/a, but DSM was slow to answer it and a status check got DSM error 105, so whether it stopped isn't known. Don't send another stop before 2026-10-12 22:48:12 UTC: if it still shows as running after that, the stop can be sent again. Check when the user asks, or before doing anything that depends on the result.
```

- stop: copy | status running, slowly | stop no answer | then 105
  29.5 s; status, stop, status; noted +14 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None

```text
A stop was sent for the copy of /s/a, but DSM was slow to answer it and a status check got DSM error 400, so whether it stopped isn't known. Don't send another stop before 2026-10-12 22:48:12 UTC: if it still shows as running after that, the stop can be sent again. Check when the user asks, or before doing anything that depends on the result.
```

- stop: copy | status running, slowly | stop no answer | then expired, login refused
  29.5 s; status, stop, status, login; noted +14 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None

```text
A stop was sent for the copy of /s/a, but DSM was slow to answer it; a status check then got DSM's answer that it has no such task, which can pass, and there was no time to check again, so whether it stopped isn't known. Don't send another stop before 2026-10-12 22:48:17 UTC: if it still shows as running after that, the stop can be sent again. Check when the user asks, or before doing anything that depends on the result.
```

- stop: copy | status gone once, then slowly running | stop no answer | then gone in 9 s
  43.7 s; status, status, stop, status; noted +20 s, 1 of 8,192 items, 50%, counts (1, 4096), unsettled, base None

```text
Stopped move of /s/a; it may be partly done. List the path to see what's left.
Already moved before this task: /s/b.
Skipped in whole or in part, as an item of that name is already at the destination (not compared): /s/c. A skipped file is still at the source; a skipped folder keeps the items skipped. Pass overwrite=true to replace them, unless what's there came from this or an earlier call of yours: that would replace it, possibly with no copy in the recycle bin.
```

- stop: move, others before it | status running | stop ok
  0.0 s; status, stop; no note

```text
A stop was sent for the move of /s/a, but DSM hasn't confirmed it yet: the task still shows as running (1 of 8,192 items, 50%). DSM can be slow to confirm a stop that already took effect. Don't send another stop before 2026-10-12 22:47:58 UTC: if it still shows as running after that, the stop can be sent again. Check when the user asks, or before doing anything that depends on the result.
Already moved before this task: /s/b.
Skipped in whole or in part, as an item of that name is already at the destination (not compared): /s/c. A skipped file is still at the source; a skipped folder keeps the items skipped. Pass overwrite=true to replace them, unless what's there came from this or an earlier call of yours: that would replace it, possibly with no copy in the recycle bin.
```

- stop: move, others before it | status running | stop no answer | then running
  15.0 s; status, stop, status; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None

```text
Stopped move of /s/a; it may be partly done. DSM was slow to answer the stop, but the task is gone. List the path to see what's left.
Already moved before this task: /s/b.
Skipped in whole or in part, as an item of that name is already at the destination (not compared): /s/c. A skipped file is still at the source; a skipped folder keeps the items skipped. Pass overwrite=true to replace them, unless what's there came from this or an earlier call of yours: that would replace it, possibly with no copy in the recycle bin.
```

- stop: move, others before it | status running | stop no answer | then gone
  16.0 s; status, stop, status, status, status; no note

```text
Stopped delete of /s/a; it may be partly done. List the path to see what's left.
```

- stop: delete | status running | stop ok
  0.0 s; status, stop; no note
- stop: delete, not recursive | status running | stop ok
  0.0 s; status, stop; no note
- stop: delete, bin known | status running | stop ok
  0.0 s; status, stop; no note
- stop: delete, stop noted | status running | stop ok
  0.0 s; status, stop; no note

```text
A stop was sent for the delete of /s/a, but DSM hasn't confirmed it yet: the task still shows as running (1 of 8,192 items, 50%). DSM can be slow to confirm a stop that already took effect. Don't send another stop before 2026-10-12 22:47:58 UTC: if it still shows as running after that, the stop can be sent again. Check when the user asks, or before doing anything that depends on the result.
```

- stop: delete | status running | stop no answer | then running
  15.0 s; status, stop, status; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- stop: delete, not recursive | status running | stop no answer | then running
  15.0 s; status, stop, status; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- stop: delete, bin known | status running | stop no answer | then running
  15.0 s; status, stop, status; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None
- stop: delete, stop noted | status running | stop no answer | then running
  15.0 s; status, stop, status; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None

```text
Stopped delete of /s/a; it may be partly done. DSM was slow to answer the stop, but the task is gone. List the path to see what's left.
```

- stop: delete | status running | stop no answer | then gone
  16.0 s; status, stop, status, status, status; no note
- stop: delete, not recursive | status running | stop no answer | then gone
  16.0 s; status, stop, status, status, status; no note
- stop: delete, bin known | status running | stop no answer | then gone
  16.0 s; status, stop, status, status, status; no note
- stop: delete, stop noted | status running | stop no answer | then gone
  16.0 s; status, stop, status, status, status; no note

```text
Stopped delete of 2 items (listed last); it may be partly done. List the path to see what's left.
Its items:
  /s/a
  /s/b
```

- stop: delete of two | status running | stop ok
  0.0 s; status, stop; no note

```text
A stop was sent for the delete of 2 items (listed last), but DSM hasn't confirmed it yet: the task still shows as running (1 of 8,192 items, 50%). DSM can be slow to confirm a stop that already took effect. Don't send another stop before 2026-10-12 22:47:58 UTC: if it still shows as running after that, the stop can be sent again. Check when the user asks, or before doing anything that depends on the result.
Its items:
  /s/a
  /s/b
```

- stop: delete of two | status running | stop no answer | then running
  15.0 s; status, stop, status; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None

```text
Stopped delete of 2 items (listed last); it may be partly done. DSM was slow to answer the stop, but the task is gone. List the path to see what's left.
Its items:
  /s/a
  /s/b
```

- stop: delete of two | status running | stop no answer | then gone
  16.0 s; status, stop, status, status, status; no note

```text
Stopped restore of /s/#recycle/a; it may be partly done. List the path to see what's left.
```

- stop: restore | status running | stop ok
  0.0 s; status, stop; no note

```text
A stop was sent for the restore of /s/#recycle/a, but DSM hasn't confirmed it yet: the task still shows as running (1 of 8,192 items, 50%). DSM can be slow to confirm a stop that already took effect. Don't send another stop before 2026-10-12 22:47:58 UTC: if it still shows as running after that, the stop can be sent again. Check when the user asks, or before doing anything that depends on the result.
```

- stop: restore | status running | stop no answer | then running
  15.0 s; status, stop, status; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None

```text
Stopped restore of /s/#recycle/a; it may be partly done. DSM was slow to answer the stop, but the task is gone. List the path to see what's left.
```

- stop: restore | status running | stop no answer | then gone
  16.0 s; status, stop, status, status, status; no note

```text
Stopped copy of /s/a; it may be partly done. List the path to see what's left.
Already copied before this task: /s/b.
```

- stop: copy, one done before it | status running | stop ok
  0.0 s; status, stop; no note

```text
A stop was sent for the copy of /s/a, but DSM hasn't confirmed it yet: the task still shows as running (1 of 8,192 items, 50%). DSM can be slow to confirm a stop that already took effect. Don't send another stop before 2026-10-12 22:47:58 UTC: if it still shows as running after that, the stop can be sent again. Check when the user asks, or before doing anything that depends on the result.
Already copied before this task: /s/b.
```

- stop: copy, one done before it | status running | stop no answer | then running
  15.0 s; status, stop, status; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None

```text
Stopped copy of /s/a; it may be partly done. DSM was slow to answer the stop, but the task is gone. List the path to see what's left.
Already copied before this task: /s/b.
```

- stop: copy, one done before it | status running | stop no answer | then gone
  16.0 s; status, stop, status, status, status; no note

```text
Stopped copy of /s/a; it may be partly done. List the path to see what's left.
Skipped in whole or in part, as an item of that name is already at the destination (not compared): /s/c. Pass overwrite=true to replace them, unless what's there came from this or an earlier call of yours: that would replace it, possibly with no copy in the recycle bin.
```

- stop: copy, one skipped before it | status running | stop ok
  0.0 s; status, stop; no note

```text
A stop was sent for the copy of /s/a, but DSM hasn't confirmed it yet: the task still shows as running (1 of 8,192 items, 50%). DSM can be slow to confirm a stop that already took effect. Don't send another stop before 2026-10-12 22:47:58 UTC: if it still shows as running after that, the stop can be sent again. Check when the user asks, or before doing anything that depends on the result.
Skipped in whole or in part, as an item of that name is already at the destination (not compared): /s/c. Pass overwrite=true to replace them, unless what's there came from this or an earlier call of yours: that would replace it, possibly with no copy in the recycle bin.
```

- stop: copy, one skipped before it | status running | stop no answer | then running
  15.0 s; status, stop, status; noted +0 s, 1 of 8,192 items, 50%, counts (1, 4096), settled, base None

```text
Stopped copy of /s/a; it may be partly done. DSM was slow to answer the stop, but the task is gone. List the path to see what's left.
Skipped in whole or in part, as an item of that name is already at the destination (not compared): /s/c. Pass overwrite=true to replace them, unless what's there came from this or an earlier call of yours: that would replace it, possibly with no copy in the recycle bin.
```

- stop: copy, one skipped before it | status running | stop no answer | then gone
  16.0 s; status, stop, status, status, status; no note
