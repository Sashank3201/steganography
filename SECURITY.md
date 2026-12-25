# Security

## Reporting a vulnerability

Please do not open a public issue. Use **Security > Report a vulnerability** on the GitHub page of this project,
so that only the maintainer can see it. Describe what an attacker could do, and how to reproduce it. A small
script or image that shows the problem helps the most.

You can expect a first answer within a week.

## What counts

Anything that breaks a promise made in [THREAT_MODEL.md](THREAT_MODEL.md), for example:

- reading or changing what belongs to another account,
- getting a password, a message or a campaign's key out of the database, the queue or the logs,
- an image that crashes the program, uses up its memory, or runs code,
- a trace that names somebody whose copy was not leaked.

The threat model also lists what is **not** protected. Those limits are known.

## Supported versions

Only the latest version gets fixes.
