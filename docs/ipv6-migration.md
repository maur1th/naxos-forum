# Moving production to an IPv6-only host behind Cloudflare

Runbook for issue #236, done together with the move to Amazon Linux 2023
(#186). The new host is built next to the current one, which stays as the
rollback until the last step.

Two inventories exist meanwhile: `deployment/hosts` (current host, unchanged
behaviour) and `deployment/hosts-ipv6` (new host). `ipv6_only` in each one
switches the Docker IPv6 setup, the logs endpoint and the certbot role.

Below, `OLD` is the Elastic IP, `NEW` the new host's IPv6 address, and `SSH`
is `ssh -i ~/.ssh/tmaurin-change -o IdentitiesOnly=yes`. The machine that runs
these commands needs working IPv6.

## 1. Move the DNS zone to Cloudflare

OVH stays the registrar.

1. Add the zone on Cloudflare's free plan and copy **every** record from OVH.
   Compare them one by one, mail records (MX, SPF, DKIM) included. Set all of
   them to "DNS only" for now.
2. **DNSSEC is active.** Turn it off at OVH (this removes the DS record), then
   wait until `dig DS geekattitude.org` is empty everywhere and the old DS TTL
   has passed. Changing name servers earlier makes the domain unresolvable.
3. Check how long the current certificate is still valid:
   `echo | openssl s_client -connect OLD:443 -servername geekattitude.org 2>/dev/null | openssl x509 -noout -enddate`.
   Once the name servers change, `certbot-ovh` can no longer renew it on the
   current host. Finish the migration before that date.
4. Change the name servers at OVH. Wait until `dig NS geekattitude.org` shows
   Cloudflare's everywhere, and check that the site still works.
5. Create an API token with *Zone / DNS / Edit* on this zone only, and add it
   to `deployment/group_vars/app.yml`:
   `ansible-vault encrypt_string --name dns_cloudflare_api_token`.
6. Set SSL/TLS mode to **Full (strict)**. Turn DNSSEC back on from Cloudflare
   if wanted, by adding its DS record at OVH.

## 2. Create the host

The Postgres data stays on the root disk, without an EBS volume of its own: the
database is small, and a dump and restore is enough for the rare host change.
`prevent_destroy` stops Terraform from deleting the instance, but the AWS
console still can, and the data would go with it.

```bash
cd terraform/server && terraform plan   # 6 to add, nothing to destroy, aws_instance.this unchanged
terraform apply
terraform output ipv6_host_address
```

The new host shares the default VPC, which gets an IPv6 range. It has its own
subnet and route table, so the current host's network does not change.

In Cloudflare, add an `origin` AAAA record with that address, **DNS only**: it
is the name Ansible uses for SSH.

From here until step 6 both hosts are billed, and the reservation probably
covers only one.

## 3. Rehearse the restore

Dump the live database straight to the new host. The Postgres role restores
any dump found at this path into an empty cluster (`upgrade_restore.yml`).

```bash
SSH ec2-user@origin.geekattitude.org 'sudo mkdir -p /root/db_scripts'
SSH ec2-user@OLD 'sudo docker exec postgres pg_dumpall -U postgres' \
  | SSH ec2-user@origin.geekattitude.org 'sudo tee /root/db_scripts/pg-upgrade-pending.sql >/dev/null'
SSH ec2-user@origin.geekattitude.org 'sudo tail -n 3 /root/db_scripts/pg-upgrade-pending.sql'
# must say: PostgreSQL database cluster dump complete

NAXOS_INVENTORY=hosts-ipv6 deployment/run-playbook.sh playbook.yml -e "app_version=<sha>"
```

Use the version that is live on the current host. The certificate is requested
from scratch through Cloudflare, so `/etc/letsencrypt` is not copied.

## 4. Test the new host

The security group only lets Cloudflare reach ports 80 and 443, so use a
tunnel: `SSH -L 8443:localhost:443 ec2-user@origin.geekattitude.org`, then
`curl --resolve geekattitude.org:8443:127.0.0.1 https://geekattitude.org:8443/user/login/`.

On the host:

- [ ] Row counts match the current host (`forum_post`, `user_forumuser`).
- [ ] Image pulls and `collectstatic` worked (the playbook would have failed).
- [ ] Logs show up in the `geekattitude` CloudWatch log group.
- [ ] Mail: `sudo docker exec forum python3 manage.py sendtestemail --admins`.
- [ ] Backup: run the `postgres backup` command from `sudo crontab -l`, and
      find the new file under `db-backup/` in S3.
- [ ] Certificate: run the `certbot renew` command from `sudo crontab -l` with
      `--dry-run` added.
- [ ] Reboot, wait an hour, and check that `ip -6 route show default` still
      has a route, that `systemctl is-active docker-reject-ipv4` says `active`,
      and that the containers are up.

## 5. Cut over

1. Deploy the current `main` to the current host, so that its nginx trusts
   Cloudflare too. Then switch the `@` and `www` A records (still `OLD`) to
   **Proxied**. Once the old TTL has passed, changing the origin takes effect
   within seconds, in both directions. SSH to the current host now needs `OLD`
   instead of its name (`-e ansible_host=OLD` for the playbook).
2. Stop writes: `SSH ec2-user@OLD 'sudo docker stop forum'`. The site is down
   from here.
3. Repeat step 3 (dump, check the last lines, playbook). The rehearsal data is
   replaced. Compare the row counts again.
4. Replace the `@` and `www` A records with proxied AAAA records to `NEW`.
   Remove any other record that shows `OLD`.
5. Check, from an IPv4-only and an IPv6 client: login, posting, an avatar
   upload. nginx's log must show visitors' addresses, not Cloudflare's.

**Rollback:** point the records back to `OLD` and start `forum` there. Anything
posted on the new host since the cutover would have to be carried over by hand.

Keep the old host's `forum` container stopped, and remove its backup cron job
(`sudo crontab -e`), so that it does not upload stale dumps.

## 6. Release the IPv4 address

After a few stable days. This cannot be undone: the same address may not be
available again.

1. In `terraform/server/server-ipv6.tf`, replace
   `aws_instance.this.availability_zone` with the zone's literal name.
2. Remove `aws_eip.this`, `aws_instance.this`, `random_shuffle.subnet_ids`,
   `aws_security_group.this` and the data sources only they use. Check that the
   plan does not touch any `ipv6` resource, then apply.
3. Replace `deployment/hosts` with `hosts-ipv6`, and drop `ipv6_only`, the
   `certbot-ovh` role, the OVH credentials and the Python 2 cases. Revoke the
   OVH API key.
4. Use `origin.geekattitude.org` for SSH in `.claude/skills/deploy/SKILL.md`.
5. The next day, check that Cost Explorer shows no `PublicIPv4` cost.
