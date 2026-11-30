# Security policy

## Reporting a vulnerability

Please report vulnerabilities privately through
[GitHub's private vulnerability reporting](https://github.com/eseifert/altero/security/advisories/new).
Do not open a public issue, discussion or pull request for one.

Include what you can of:

- the altero version, and whether it runs from the container image or a
  source installation;
- the configuration involved, such as the database, a reverse proxy, single
  sign-on, SMTP or OAuth applications;
- the steps or requests that show the problem, and what an attacker gains.

Leave real credentials, tokens and library contents out of the report.

You will get an answer, and the report stays private until a fixed release is
published. A confirmed vulnerability is fixed in a new release and announced
in a [GitHub security advisory](https://github.com/eseifert/altero/security/advisories)
that credits you, unless you prefer otherwise.

## Supported versions

Security fixes go into the next release only. Until 1.0.0 is released, that is
the next 1.0.0 release candidate; earlier pre-releases do not receive fixes.
Upgrade to the latest release to receive them; see the
[upgrade instructions](docs/deployment.md).

## Scope

In scope: the altero server, its browser interface, the container image and
the documented deployment configurations.

Out of scope:

- vulnerabilities in Zotero clients, zotero.org or the Zotero dataserver,
  which belong with the Zotero project;
- findings that need an operator's own access, such as the command line or the
  database;
- missing hardening that a documented reverse proxy setting provides, unless
  altero's documentation says otherwise.
