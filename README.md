# Naxos-Forum

## Purpose

Bulletin board project created to replace a [CoolForum](https://github.com/dsoriano/coolforum) solution. (Including DB migration script.) Comes with a light community blog.

Made in Python 3. Backend mostly based on Django, PostgreSQL and memcached. Frontend in BootStrap + JQuery. Online presence uses a small heartbeat endpoint (`/user/ping/`). Deploys with Docker & Ansible.

## Getting started

### Prerequisite

Install [Docker](https://www.docker.com/community-edition)

### Starting a development environment

The development environment uses `docker-compose`, more information on the CLI usage [here](https://docs.docker.com/compose/reference/).

```bash
docker-compose up -d          # Start environment
docker-compose logs -f        # Read all components logs
docker-compose logs -f forum  # Read forum component logs
docker-compose exec forum sh  # Execute an interactive shell on the forum container
```

The development server is accessible at: <http://localhost:8081>.

### Stopping a development environment

```bash
docker-compose down              # Stop environment (add -v to delete the volumes)
docker volume ls                 # List volumes
docker volume rm naxos_forum-db  # Delete the db
```

### Fixtures

Initial data (fixtures) is provided and installed automatically by `docker-entrypoint.sh`.

Out of the box, you will be able to log in using those credentials:

- Username: "admin"
- Password: "crimson"

#### Create new fixtures

```sh
python3 manage.py dumpdata --natural-foreign \
   --exclude auth.permission --exclude contenttypes \
   --indent 4 > data.json
```

## Building

### Update dependencies

```bash
pipenv run pip install setuptools==57.5.0
pipenv install
pipenv update
pipenv requirements > requirements.txt
```

### Docker image

Images are built by CI: once the `test` workflow passes on main,
`.github/workflows/images.yml` builds `maur1th/naxos-forum` for
`linux/arm64` (the production host is a Graviton instance) and pushes it to Docker Hub, tagged with the commit SHA and
`latest`. To build an older commit, run the workflow by hand:
`gh workflow run images.yml -f ref=<sha>`.

## Anonymizing a member

When a member asks for their data to be removed, start with a dry run on the
production host:

```bash
sudo docker exec forum python manage.py anonymize_user USERNAME
```

It lists what would change. Look at the `CHECK BY HAND` ids first: quotes have
no link to the original post, so they are found by name, or by text within the
same thread or conversation. If the member's name is distinctive, add `--names`
to also replace it where others wrote it as plain text and in thread titles.
This changes the addresses of those threads. Then:

```bash
sudo docker exec forum python manage.py anonymize_user USERNAME --apply
```

This disables and clears the account, blanks the member's posts and private
messages, and removes their quotes and @mentions from other members' posts and
from the messages they received. Polls are kept.

The images they added to messages stay on S3, at addresses that can't be
guessed: the command lists the `UploadedImage` ids, to delete by hand if needed.

Everything removed is first saved to S3, in `member-backup/`
(`app/forum/backups/` in development). If that fails, nothing changes. The
backup holds personal data, avatar and password hash included. A lifecycle rule
on the bucket, set by hand and not in Terraform, deletes it after 30 days. Until
then, you can revert with the name the command printed (texts edited in the
meantime are left alone and listed):

```bash
sudo docker exec forum python manage.py restore_user member-ID-DATE.json.xz
```

## Deployment

### Application

The production host runs Amazon Linux 2 (Python 2.7 and 3.7 only), which
ansible-core 2.17+ can't manage, so the playbook runs from a pinned container
(`deployment/runner/Dockerfile`, ansible-core 2.16). It needs Docker, the SSH
key at `~/.ssh/tmaurin-change` and the vault password at `~/.vault_pass`
(override with `NAXOS_SSH_KEY` and `NAXOS_VAULT_PASS`).

```bash
# Deploy a specific commit (its images must have been pushed by CI)
$ deployment/run-playbook.sh playbook.yml -e "app_version=<sha>"
# Only the forum and its cache (add ",nginx" if the nginx role has changed)
$ deployment/run-playbook.sh playbook.yml -e "app_version=<sha>" --tags forum
# Dry run
$ deployment/run-playbook.sh playbook.yml --check -e "app_version=<sha>"
```

The move to an IPv6-only host behind Cloudflare is described in
[docs/ipv6-migration.md](docs/ipv6-migration.md). `NAXOS_INVENTORY=hosts-ipv6`
targets that host instead of the current one.

With Claude Code, `/deploy [PR number or SHA]` does this end to end.

### Images in messages

Images pasted, dropped or picked in a message are resized to 1920 pixels at most, converted to
WebP and stored in the media storage: `media/upload/` in the S3 bucket. The
limits, chosen to keep the S3 bill low, are in `forum/images.py` and
`DAILY_IMAGES` (`forum/views.py`).

A bucket policy, set by hand and not in Terraform, stops other sites from
showing these images. It refuses requests whose `Referer` is another site; those
without one pass, which includes the forum's own (`Referrer-Policy:
same-origin`). To restore it:

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "NoHotlinkingOfMessageImages",
      "Effect": "Deny",
      "Principal": "*",
      "Action": "s3:GetObject",
      "Resource": "arn:aws:s3:::geekattitude/media/upload/*",
      "Condition": {
        "StringNotLike": {"aws:Referer": "https://geekattitude.org/*"},
        "Null": {"aws:Referer": "false"}
      }
    }
  ]
}
```

### Static files

Production serves static files from S3. The playbook publishes them itself
(`collectstatic` runs inside the `forum` container right after it starts, using
the host's instance role), so there is nothing to do by hand.
