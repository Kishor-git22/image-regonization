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

## Phones

Post-quantum key exchange also needs the phone's TLS stack to offer it. Recent iOS versions offer X25519MLKEM768 by default in URLSession. Android support depends on the OS version and the networking library. Record the minimum versions once the API side can negotiate it: until then there's nothing to measure.
