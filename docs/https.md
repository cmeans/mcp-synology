# Using HTTPS

With plain HTTP, mcp-synology's login (your DSM password) and every request after it, the
session included, cross the network unencrypted. Anyone who can watch that network can
read them. DSM already serves HTTPS on port 5001, so turning it on costs nothing but a decision about the certificate (below).
`mcp-synology setup` picks HTTPS unless you say otherwise, and the server logs a warning
while HTTPS is off.

```yaml
connection:
  host: 192.168.1.100
  https: true        # port defaults to 5001
  tls_fingerprint: "AB:12:...:9F"  # see below; setup writes it
```

Run `mcp-synology check --config <file>` afterwards, then restart your MCP client.

## The certificate

DSM ships with **its own certificate**, which names only `synology`, not your NAS's
address, and is signed by a CA the NAS makes for itself (the Synology CA), which no machine
trusts and the NAS doesn't send. A client reports it as "unable to get local issuer
certificate". There are three ways to deal with it.

**Trust exactly that certificate (`tls_fingerprint`, what `setup` does by default).**
`mcp-synology setup` connects, finds that the certificate doesn't verify, and shows its
SHA-256 fingerprint. To be sure it's your NAS's and not a machine pretending to be it,
compare it with what the NAS gives over SSH:

```
openssl s_client -connect localhost:5001 </dev/null 2>/dev/null | openssl x509 -noout -fingerprint -sha256
```

(5001 is DSM's default HTTPS port: use yours if you changed it in DSM.) Answer yes to
"Trust this certificate?" and the config gets `tls_fingerprint`. For a config you already
have (one with `verify_ssl: false`, say), remove `verify_ssl: false` and run
`mcp-synology check --config <file>`: it fails on the certificate and shows the same
fingerprint, to compare and put in `tls_fingerprint` yourself. From then
on the connection is refused, before anything is sent, if the NAS presents any other
certificate.

DSM replaces its own certificate every year, about two weeks before it expires (a weekly
DSM job makes a new certificate with a new key). After that, `check` and the tools stop
with both fingerprints, the trusted one and the new one. Compare the new one with the
command above and, if they match, put it in `tls_fingerprint` and restart your MCP
client (a running server keeps the config it started with). If
you didn't expect a change, don't: something may be pretending to be the NAS. Installing
another certificate in DSM changes it too.

**Turn verification off (`verify_ssl: false`).** The connection is still encrypted, so
nobody watching the network can read the password or the session. What's lost is the
check that you're talking to *your* NAS: a machine that can intercept traffic and pretend
to be the NAS gets the password, and the 2FA device token too when one is stored (every
login sends it, and it skips the 2FA code until you revoke it in DSM). The server logs a
warning while verification is off.

**Use a certificate your machines trust (`verify_ssl: true`, the default).** No yearly
fingerprint change to check. For example:

1. Set up a hostname for the NAS, such as Synology's own DDNS (**Control Panel →
   External Access → DDNS**, a `*.synology.me` name).
2. Get a Let's Encrypt certificate for that name in DSM (**Control Panel → Security →
   Certificate → Add**) and make it the default.
3. Point `host` at that name, not the IP address, so the certificate matches.
4. Make the name resolve to the NAS's **local** address on your network, so traffic stays
   local: a local DNS record (a router or Pi-hole entry), or a hosts-file line on the
   machine running mcp-synology. If you use Tailscale with its "Override local DNS"
   setting on, its resolver replaces your local DNS; add split DNS for that domain, or a
   hosts-file line.

Check Synology's current documentation for how DSM validates the certificate request; the
details depend on your DSM version and setup. If validation needs the NAS reachable from
the internet, that's DSM's Let's Encrypt process, separate from mcp-synology, which never
needs it.

**Never port-forward 5001 (or 5000) from the internet to the NAS** to make any of this
work. mcp-synology runs on your machine and only needs to reach the NAS on your own network
(or over a VPN such as Tailscale).

A certificate from your own CA works too: set `tls_ca_file` to a PEM file of that CA
(its root, or the intermediate that issued the NAS's certificate), and keep `host` to a
name the certificate holds. DSM's own Synology CA won't do: DSM replaces it along
with its certificate every year, and that certificate names only `synology`.

## Checking it

`mcp-synology check` connects with the settings in the file, so a certificate that doesn't
verify fails there, with the reason. Without HTTPS, the server prints this on stderr at any log
level, `SYNOLOGY_LOG_LEVEL=error` included. If `logging.file` is set, it goes there too, once the
whole config has passed (and not under `check -v` or `setup -v`, which keep stderr logging only):

```
HTTPS is disabled. Credentials will be sent in cleartext. Acceptable on a trusted LAN; to turn it on, see https://github.com/cmeans/mcp-synology/blob/main/docs/https.md
```
