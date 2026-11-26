# Stewardship — custodians, activation, backups

This guide is for the subject while living, and for the custodians who
will look after the legacy afterwards.

## Roles

| Role | Who designates | Can |
|---|---|---|
| Subject (owner) | — | Everything while living. Locked after activation. |
| Custodian | The living subject only | Request/confirm activation; after activation: manage family accounts, release event capsules, privacy deletions, evidence-backed factual corrections, backups, transfer, retirement |
| Backup custodian | The living subject only | Same as custodian; usually the second confirmer |
| Family member | Subject or custodian | Talk, view what they are permitted, open their own capsules, contribute to the posthumous layer, pause/stop/erase their own use |
| Guardian | Set on a minor's account | Controls the minor's modalities, can pause them, approves capsule opening |

Custodians cannot read `private` or `never_disclose` content through the
application. They can see capsule logistics but not capsule content.

## While living: preparing the estate

1. Add custodian accounts and designate them:
   `ido principal add Maya` → `ido estate designate Maya`, and
   `ido estate designate Dan --backup`.
2. Set the activation waiting period (minimum 7 days, default 30):
   `ido estate waiting-period 30`.
3. Write directives. `kind` is one of: `retention`, `deletion`,
   `shutdown_condition`, `never_disclose`, `recipient_specific`,
   `preservation_policy`, `likeness_policy`,
   `purge_never_disclose_on_activation`, `note`.
   Example: `ido estate directive shutdown_condition "End conversations 30 years after my death."`
4. Make an encrypted backup with recovery shares:
   `ido backup /media/usb/ido.idobak --shares 3 --threshold 2`.
   Give **one share to each custodian on paper**. Any two of them can
   restore the backup without your passphrase. One share alone reveals nothing.

## Activating Legacy Mode (custodians)

Legacy Mode is **never** activated by inactivity or by any automated
inference. Only this process activates it:

1. **Request.** A designated custodian files the request with the official
   death record. Only its SHA-256 is stored; the document stays with you:
   `ido --as Maya estate request --death-date 2070-01-01 --evidence-file certificate.pdf --evidence-desc "Death certificate no. ..., issued by ..."`
2. **Confirm.** If more than one custodian exists, a *different* custodian
   confirms using the same document:
   `ido --as Dan estate confirm <request-id> --evidence-file certificate.pdf`
3. **Wait.** The waiting period must pass. During it, the subject can cancel
   by authenticating (proof of life), and any custodian can cancel:
   `ido estate cancel <request-id> --reason "..."`.
4. **Activate.** `ido --as Maya estate activate <request-id>`

Activation records the death date and freezes the final identity snapshot.
It switches the vault to legacy mode, locks the subject's account, refuses
all pending professional actions, and applies directives.

## After activation

- Release event capsules when the event has happened:
  `ido --as Maya capsule release <id> --note "Noa graduated"`.
  Date capsules release automatically when `ido capsule release-due` runs.
  Release only makes a message *available*. The recipient decides whether
  and when to open it.
- Privacy deletion: `ido --as Maya memory delete <id> --reason "..."`.
  The text is erased from disk.
- Factual snapshot corrections need evidence and may only touch `facts.*`
  or people details, never values, beliefs or personality.
- Hand over stewardship (another custodian must co-sign):
  `ido --as Maya estate transfer --to Noa --co-signer Dan`.
- Retire the conversation (per a shutdown condition, or two custodians):
  `ido --as Maya estate retire --reason "..." --directive <id>`.
  The archive remains.

## Backup strategy (3-2-1, tested)

- **3 copies**: the live vault plus two encrypted backups.
- **2 media types**: for example an external drive and an M-DISC or another drive.
- **1 off-site**: a backup kept at a custodian's home. Cloud storage is
  optional and safe to use, because backups are encrypted before they leave.
- **Refresh** media every 5–7 years. Check integrity yearly:
  `ido media verify`, `ido snapshot verify`, `ido audit`.
- **Restore drill** every year, on a clean machine:
  `ido restore ido.idobak /tmp/drill --share <A> --share <B>`.
  Restore verifies every file hash, the snapshot chain and the audit chain.

## If the software no longer runs

Every backup contains an `ido-archive/1` directory with a README for future
readers. It holds the life story in Markdown, all data in JSON Lines and
SQLite, original media, the persona spec, and the full source code.
`docs/BACKUP_FORMAT.md` shows how to decrypt with any AES-GCM library.
