# E-mail deliverability

**No code can guarantee the Primary inbox.** The recipient's provider decides. These steps make it likely.

## Why a new Gmail sender lands in Spam
A brand-new free mailbox that sends automated messages with a `localhost` link looks like phishing.
Gmail already signs Gmail mail with SPF and DKIM, so there are no DNS records for you to add.

## For a demo using Gmail
1. Turn on 2-step verification for the sending account and create an App Password.
2. Set `SMTP_HOST=smtp.gmail.com`, `SMTP_PORT=587`, `SMTP_USER` and `MAIL_FROM` to that address.
3. On the receiving account, open the message in Spam, choose "Report not spam", and add the sender to contacts.
4. Set `APP_BASE_URL` to a public HTTPS address if you have one.

## For real use
Use a domain you own with a transactional mail service, send as for example `no-reply@mail.yourdomain.com`,
and publish the records **your provider gives you**. Typical shapes (replace the placeholders):

| Type | Host | Value |
|---|---|---|
| TXT (SPF) | `mail.yourdomain.com` | `v=spf1 include:<provider-spf-host> -all` |
| TXT or CNAME (DKIM) | `<selector>._domainkey.mail.yourdomain.com` | from the provider |
| TXT (DMARC) | `_dmarc.mail.yourdomain.com` | `v=DMARC1; p=none; rua=mailto:dmarc@yourdomain.com` |

Start DMARC at `p=none`, read the reports, then move to `quarantine`. Only one SPF record per host.
Set `DKIM_SELECTOR` so that Admin > Users & SMTP can check the records.

## Checking a delivered message
In Gmail choose "Show original" and confirm SPF, DKIM and DMARC show PASS. Google Postmaster Tools shows
domain reputation for larger volumes.
