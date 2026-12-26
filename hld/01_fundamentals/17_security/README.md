# Security for System Design

## In one minute
Ask three questions of every request: **who is this** (authentication), **may they do this to this object** (authorization), and **what is the damage if we are wrong** (limiting the blast radius). Check on the server every time; never trust what the client sends.

## How it works
**Sessions or tokens?**
| | Server session | Signed token (JWT) |
|---|---|---|
| Holds | A random id; data stays on the server | The claims themselves, signed |
| Log out now | Delete the session | Hard: valid until it expires |
| Each request | One lookup | Only a signature check |

The usual JWT is **signed, not hidden**: anyone holding it can read it. An encrypted form (JWE) exists but is less common. Common setup: access token for *5 to 15 minutes*, plus a refresh token stored on the server that can be cancelled.

**OAuth 2.0** lets an app act for a user without knowing the password. **OpenID Connect** adds login on top. For web and mobile apps use the *authorization code flow with PKCE*.

**Passwords**: store a slow, salted hash such as Argon2id or bcrypt. Never encrypt them, and never use plain SHA-256: it is fast, which helps attackers guess.

**Encryption**: TLS while moving, encryption at rest for storage. Keep keys in a key management service, apart from the data.

**Models of permission**: *RBAC* by role ("editor"); *ABAC* by attributes ("same department, office hours"); *relationship-based* ("shared this folder with you").

| Attack | How it works | Main defence |
|---|---|---|
| Broken object access (IDOR) | Change the id in a URL | Check ownership on every object |
| SQL injection | Input becomes part of a query | Parameterized queries |
| XSS | Input runs as script in a page | Escape output, content security policy |
| CSRF | Another site uses your cookie | `SameSite` cookies, CSRF tokens |
| SSRF | Your server is tricked into calling inside addresses | Allow-list targets, block internal ranges |
| Credential stuffing | Passwords leaked elsewhere are tried | Rate limits, MFA, leaked-password checks |

## Use cases
| Case | Design | Why |
|---|---|---|
| Service to service | Mutual TLS or short-lived workload tokens | No shared password to leak |
| Private file download | Signed URL that expires in minutes | Storage serves it directly |
| Card payments | Provider's hosted fields and tokens | Card numbers never reach you |
| Many customers in one database | Tenant id from the login, never from the request | Prevents reading other customers' data |

## When not to use it
- **Your own cryptography or login protocol**: use well-tested ones.
- **JWT for a simple website** that needs instant logout: a session is simpler.
- **An internal network as the only protection**: one broken machine would open everything.

## Trade-offs
| Choice | Gain | Cost |
|---|---|---|
| Short token life | A stolen token is soon useless | More refresh calls |
| Encrypting single fields | Protects against database leaks | Hard to search or sort |
| Strict rate limits | Slows attackers | May block shared offices |

## What goes wrong
- **Secrets in Git**: they stay in history. Fix: revoke them at once, then use a secret manager.
- **Checks only in the user interface**: attackers call the API directly.
- **Too much permission**: a report service that can delete users. Fix: least privilege.
- **No record of who did what**. Fix: an append-only audit log of sensitive actions.

## Interview questions
1. **How do you log out a user who has a JWT?** Keep access tokens short, cancel the refresh token, and for urgent cases check a small list of blocked tokens.
2. **401 or 403?** 401: we do not know who you are. 403: we know, and you may not. Return 404 if even the existence should stay private.
3. **Why a slow hash for passwords?** An attacker with the database must pay that cost for every guess. A salt makes equal passwords look different.
4. **Where do you check permission in microservices?** The gateway checks the login. Each service checks access to its own objects, because only it knows them.
5. **How do you rotate a signing key?** Publish the new public key, start signing with it, and accept both until old tokens expire.
6. **How do you secure file uploads?** Limit size and type, check the content rather than the name, scan it, store it outside the web server, and serve it from a separate domain.
