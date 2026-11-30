# JARVIS Phase 5: Mobile Approval Architecture (P5-03)

**Status: DESIGN ONLY. Production phone approval is BLOCKED.**
It stays blocked until the owner explicitly authorizes it in writing AND an independent security review of an implementation has passed. Nothing in this document is implemented. The HUD on the Mac is still the only approver: `core/confirm.HUMAN_APPROVERS == {"hud"}`, pinned by `tests/unit/test_mobile_approval_blocked.py`.

## 1. Why the HUD-only rule exists
Phase 0 (C3/C4) made an approval a *physical act on the Mac*, so a confirmation is:
- tied to one on-screen request token;
- rejected when the click is synthetic or JARVIS itself just produced input;
- rejected while the emergency stop is active.

A phone is a second device on a network. A phone approval therefore introduces new risks:
- a stolen or unlocked phone;
- a hijacked dashboard session;
- replay of an approval message;
- an approval that does not match what actually runs;
- prompt-injected content that pushes notifications to wear the owner down until they tap "yes".

The design below answers each of these. Until it is built and reviewed, the phone may only *see* that an approval is waiting ("Approve on the Mac HUD").

## 2. Threat model
| Threat | Mitigation in this design |
|---|---|
| Stolen dashboard bearer token | The token alone can never approve. An approval also needs a device key that never leaves the phone's secure hardware, plus biometric user presence |
| Phone stolen while unlocked | Each approval needs biometric or passcode presence (Android BiometricPrompt, `setUserAuthenticationRequired(true)` on the key). Revocation from the Mac HUD |
| Replay of an approval | Single-use nonce per request; short expiry; server keeps the set of used nonces |
| "Approve A, run B" | The signature covers a canonical hash of the exact tool, action and arguments AND the tool's content fingerprint; the server re-checks both immediately before running |
| Approval fatigue / injected spam | Rate limit on phone approval requests; categories that are never phone-approvable; while tainted, outbound and write actions are HUD-only |
| Network attacker | TLS only (already enforced for remote dashboard access); certificate pinning in the app; no tokens in URLs |
| Compromised Mac process forging a "phone said yes" | Signature verified against a public key enrolled in person at the HUD; the verifier lives in `core/confirm`, not in the dashboard |
| Lost device | HUD "revoke device" deletes the public key; all its pending phone approvals are cancelled |

## 3. Device registration (enrollment)
1. The owner starts enrollment **on the Mac HUD** (LVL3, HUD-only). The HUD shows a QR code containing:
   - a one-time enrollment code (128-bit, expires in 120 s, single use);
   - the dashboard's TLS certificate fingerprint.
2. The app generates a P-256 key pair in the Android Keystore (StrongBox if available). The key is non-exportable and requires user authentication.
   - **Key attestation is REQUIRED** (review M4). The attestation chain must verify against Google's attestation roots, show a hardware-backed key (TEE or StrongBox), and carry the user-authentication-required property.
   - A device that cannot attest cannot enroll. There is no "weaker mode", because §4's user-presence guarantee rests on attestation.
3. The app sends `{enroll_code, public_key, device_name, attestation_chain}` over TLS (cert pinned to the fingerprint from the QR code).
4. The Mac verifies the code and the key attestation (mandatory). It then shows on the HUD "Enroll device <name>, key fingerprint <8 words>?" and the owner confirms on the HUD. Only then is the key stored.
5. Storage: `memory/devices.sqlite`, with columns `(device_id, name, public_key, enrolled_at, last_used, revoked_at, categories_json)`. Public keys only; no secrets.

## 4. Authentication requirements per approval
An approval from a phone is accepted only if **all** of these hold:
- a valid dashboard session (existing `_TokenStore`, expiry plus revocation) bound to the same `device_id`;
- an ECDSA P-256 signature by the enrolled device key over the canonical approval payload (§5);
- the key was used with user authentication. This is enforced by the Keystore key policy, and the attestation recorded at enrollment proves it;
- the nonce is unused and the request is still pending and unexpired (≤ 120 s from creation);
- the action's category is in the owner's phone-approvable policy for that device (§7);
- the emergency stop is not active;
- the device is not revoked.

Any failure is a rejected approval. The request stays pending on the HUD; it is not cancelled.

## 5. Action binding
The server creates the approval request and sends the phone a canonical payload:

```
{ "v": 1, "approval_id": 812, "nonce": "<32 random bytes, b64url>",
  "tool": "gmail", "action": "send",
  "args_sha256": "<sha256 of canonical JSON of the exact args>",
  "content_sha256": "<the tool's content fingerprint, e.g. gmail raw-message sha256>",
  "content": "<the FULL content the HUD would show: every header, whole body>",
  "category": "email_send", "level": 3,
  "created": 1796000000, "expires": 1796000120 }
```

- The phone shows `content` **in full**: the same text the HUD would show, not a summary (review M4). A request whose content is too large for the phone to show in full is not phone-approvable. The phone signs the canonical JSON bytes (sorted keys, no whitespace).
- `content_sha256` puts the tool's content binding inside the signature. For example, the Gmail raw-message fingerprint is re-checked immediately before the send, so "approve the shown draft, send an edited one" fails.
- On receipt, the server:
  - checks the signature over the bytes it stored (not over bytes the phone sends back);
  - recomputes `args_sha256` from the parked call;
  - consumes the nonce;
  - runs exactly the parked call. This is the same single-use, argument-bound grant that `core/approval_queue` already uses for HUD approvals.
- Content-bound tools keep their own binding. For example, `gmail.send` re-checks the draft fingerprint before sending.

## 6. Session revocation
- **HUD:** "Revoke device" (per device) and "Revoke all phones". These do three things:
  - set `revoked_at`;
  - revoke that device's dashboard tokens (`/api/revoke-devices` already exists for tokens);
  - cancel its pending phone approvals.
- **Automatic:**
  - 30 days without use → the device needs re-enrollment;
  - 3 failed signature checks in 10 minutes → the device is suspended until the owner reviews it on the HUD;
  - emergency stop → no phone approvals are accepted (HUD approvals are also refused, as today).
- **Phone:** "Unlink this phone" deletes the Keystore key and calls revoke for its own device.

## 7. Owner policy: what may be approved remotely
These are new keys in `config/approval_policy.json`, set only through the HUD:

```
"phone_approval": {
  "enabled": false,
  "categories": ["calendar_write", "email_send"],
  "never": ["payment", "shell", "python_exec", "dev_agent", "credential",
            "file_delete", "role", "mode", "phone_approval_policy"],
  "max_per_hour": 10
}
```

- `enabled: false` is the default. Categories in `never` cannot be enabled, whatever the file says; that list is hard-coded.
- Changing this policy is HUD-only and never phone-approvable.
- **While the context is tainted** (untrusted content was read), outbound and write categories (`email_send`, `calendar_write`, and anything that sends or publishes) are **not phone-approvable at all**; they go to the HUD. The earlier "type 4 characters" idea was dropped (review M4): the attacker chooses those characters.

## 8. Audit logging
Each phone approval event is appended to `logs/approval_audit.jsonl`. This is the existing file and uses the existing no-argument-values rule. Each event records:
- `event` (`phone_request_sent`, `phone_approved`, `phone_denied`, `phone_rejected`, `device_enrolled`, `device_revoked`);
- `approval_id`, `device_id`, `key_fingerprint`, `tool`, `action`, `args_sha256`, `reason` and timestamp.

Signatures are kept for 90 days so an approval can be proven after the fact. The HUD shows a "phone approvals" history.

## 9. What exists today (Phase 5)
- The Android companion (`mobile/jarvis_companion`) has **no approve or deny control**. Where approvals are visible it only shows "Approve on the Mac HUD".
- `core/confirm.resolve()` accepts only approver `"hud"` with the on-screen token.
- No dashboard route can resolve an approval.

## 10. Before this can be unblocked
1. The owner authorizes it in writing (which categories, and which device).
2. The implementation follows §3–§8, with tests for every threat row in §2.
3. An independent security review of that implementation finds no critical or high issues.
4. The real phone checks pass: enrollment, approval, revocation, the lost-phone drill.
5. `tests/unit/test_mobile_approval_blocked.py` is replaced, in the same reviewed change, by the tests of the new path.
