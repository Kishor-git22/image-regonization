# Cryptography and post-quantum status

Where ArtLens uses cryptography, and how each place stands against a future quantum computer (#233). Measured 15 Dec 2026.

The risk that matters today is "harvest now, decrypt later": traffic recorded now and decrypted once a quantum computer exists. Only key exchange is exposed to that. Signatures and hashes only matter once such a computer exists, and hashes keep enough strength anyway.

## Inventory

| Where | What | Post-quantum status |
|---|---|---|
| Phone app → API (InstaBox) | TLS key exchange | ❌ **Not post-quantum.** InstaBox's edge accepts only P-256 / P-384 |
| Phone app → API | Certificate signature (Amazon RSA 2048) | Classic. No post-quantum certificates exist from public CAs yet |
| Browser → website and web scanner (Vercel) | TLS key exchange | ✅ X25519MLKEM768, with X25519 fallback |
| Browser → website | Certificate signature (Google Trust Services) | Classic, as above |
| API keys | `secrets.token_urlsafe(32)`: 256-bit random ([api_keys.py](../ai/artlens_ai/api_keys.py)) | ✅ Fine |
| Rate limiting | SHA-256 of the API key ([ratelimit.py](../backend/artlens_api/ratelimit.py)) | ✅ Fine: ~128-bit strength against Grover |
| Container images | SHA-256 digests | ✅ Fine |
| Passwords and service keys | `openssl rand -hex 32`: 256-bit ([instabox.md](instabox.md)) | ✅ Fine |
| CI tooling (Node 26 LTS) | OpenSSL 3.5: X25519MLKEM768, ML-KEM, ML-DSA | ✅ Checked on every run (#257) |

## The API connection

InstaBox's public proxy terminates TLS for the API, on its own AWS edge (it holds the `*.instabox.tech` certificate). Caddy and the API on the box only get plain HTTP from it, so nothing on our side can add post-quantum key exchange.

| Client offers | API (InstaBox) | Website (Vercel) |
|---|---|---|
| X25519MLKEM768 only | refused | X25519MLKEM768 |
| X25519 only | refused | X25519 |
| P-256 or P-384 | accepted | accepted |
| TLS 1.2 | accepted | accepted |
| TLS 1.1 and older | refused | refused |

### How to measure it again

Needs OpenSSL 3.5 or newer (`brew install openssl`, then use `/opt/homebrew/bin/openssl`):

```bash
HOST=8000-agrfki4gs3wyyzb6juwfh42isa.instabox.tech
echo | openssl s_client -connect $HOST:443 -servername $HOST -groups X25519MLKEM768 2>&1 | grep -E "Negotiated TLS1.3 group|^New,"
```

Post-quantum works when it prints `Negotiated TLS1.3 group: X25519MLKEM768`. `Cipher is (NONE)` means it was refused.

## Plan

1. **24/7 host (#255):** terminate TLS ourselves with Caddy. Recent Caddy versions offer X25519MLKEM768 by default, with X25519 as the fallback. Turn TLS 1.2 off there unless a client needs it.
2. **While on InstaBox:** ask InstaBox to turn on post-quantum TLS at their edge (AWS load balancers have post-quantum TLS policies).
3. **Not done:** routing the app through Vercel. Only the phone → Vercel hop would be post-quantum, it adds a hop to every scan, and the rate limits would see Vercel's addresses instead of the phone's.
4. **Later:** post-quantum certificate signatures (ML-DSA), once public CAs and phones support them.

## Tested: Caddy with post-quantum TLS

Caddy 2.10.2 on a Mac with `tls internal` and no TLS settings, 15 Dec 2026. Caddy offers X25519MLKEM768 by default; clients without it fall back to X25519 or P-256.

| Client | Default (TLS 1.2 + 1.3) | `protocols tls1.3` |
|---|---|---|
| Chromium (web scanner, website) | ✅ shares X25519MLKEM768 | ✅ |
| Node 26 | ✅ X25519MLKEM768 | ✅ |
| Node 22, macOS curl (LibreSSL) | ✅ classic fallback | ✅ |
| Python httpx, OpenSSL 3.5.9 (KPI and timing scripts) | ✅ | ✅ |
| X25519 only or P-256 only | ✅ | ✅ |
| TLS 1.2 only | ✅ | ❌ no shared version |
| P-384 only | ❌ not in Caddy's default groups | ❌ |

**Not yet measured on phones.** The table covers the browser, CI and script clients only. The ArtLens app was not tested on a real iPhone or Android device, or an emulator. The two points below are expectations from the platforms' documented TLS support, not test results.

- **Keep TLS 1.2 on (expected, not measured).** The app supports Android 7 and up (`minSdk` 24), and Android turns on TLS 1.3 only from Android 10. Turning TLS 1.2 off needs a minimum of Android 10 first. The TLS 1.2 criterion in #233 stays open until the app is tested on one iPhone and one Android 7–9 device (or emulator) against this setup.
- **P-384 (expected, not measured on phones):** none of the clients in the table offers P-384 alone, and the iOS and Android TLS stacks also offer X25519 or P-256. If a client ever offers only P-384, add it with `tls { curves x25519mlkem768 x25519 secp256r1 secp384r1 }`.
- **Rate limits:** once Caddy terminates TLS itself, it sees each phone's own address. Update the trusted-proxy setting from [instabox.md](instabox.md) step 7 on that host.
- **Our own server (#531)** uses a Cloudflare Tunnel, so Cloudflare terminates TLS there, not Caddy: [own-server.md](own-server.md). Measure its key exchange with the command above once it has its address.

## Phones

Post-quantum key exchange also needs the phone's TLS stack to offer it. Recent iOS versions offer X25519MLKEM768 by default in URLSession. Android support depends on the OS version and the networking library. Record the minimum versions once the API side can negotiate it: until then there's nothing to measure.
